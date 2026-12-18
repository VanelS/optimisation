"""Lecture d'un classeur Excel : plage, en-têtes multi-niveaux, fin de bloc.

Le contrat de nommage des colonnes est écrit ici parce que « Filiale » dans Excel
ne donne pas « Filiale » par défaut : la colonne de libellé d'un tableau financier
a presque toujours une cellule vide au niveau supérieur, ce qui produit
« nan / Filiale » si on concatène naïvement.
"""
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
import pandas as pd
from openpyxl.utils import column_index_from_string
from app.main_pipeline_control.step1_data_ingestion.observation import ReadDisposition, ReadObserver, observe_read
RANGE_PATTERN = re.compile(r"^([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)$")
# A cell holding an Excel error (#N/A, #DIV/0!…) in the worksheet XML. The attribute exists only on cells.
_ERROR_CELL_MARKERS = (b't="e"', b"t='e'")
_SCAN_CHUNK = 1 << 20


def _has_error_cells(path: Path) -> bool:
    """True when a worksheet of the workbook holds an error cell (a byte search, no XML parsing)."""
    with zipfile.ZipFile(path) as book:
        for name in book.namelist():
            if not (name.startswith("xl/worksheets/") and name.endswith(".xml")):
                continue
            with book.open(name) as sheet:
                tail = b""
                while chunk := sheet.read(_SCAN_CHUNK):
                    window = tail + chunk
                    if any(marker in window for marker in _ERROR_CELL_MARKERS):
                        return True
                    tail = chunk[-8:]
    return False


def excel_engine(path: Path) -> Literal["calamine"] | None:
    """Reader of an Excel source: calamine (about 3 times faster) or None, pandas' default reader as before.

    calamine gives the same values as openpyxl for every cell type but Excel error cells: openpyxl reads them as
    missing, calamine as an empty string. A workbook holding one keeps the old reader, so values never change.
    Other formats (.xlsb, .xls) and unreadable files also keep the old reader, which reports errors as before.
    """
    if Path(path).suffix.lower() not in (".xlsx", ".xlsm"):
        return None
    try:
        return None if _has_error_cells(Path(path)) else "calamine"
    except (OSError, zipfile.BadZipFile, KeyError):
        return None


def read_sheet(path: Path, *, sheet_name: str | int, **options: Any) -> pd.DataFrame:
    """`pd.read_excel` of one sheet with the reader chosen by `excel_engine`."""
    return pd.read_excel(path, sheet_name=sheet_name, engine=excel_engine(path), **options)


def sheet_names(path: Path) -> list[str]:
    """Sheet names of a workbook, the file closed afterwards."""
    with pd.ExcelFile(path, engine=excel_engine(path)) as book:
        return [str(name) for name in book.sheet_names]
class DuplicateColumnsError(ValueError):
    """Deux colonnes portent le même nom après concaténation des en-têtes.

    Erreur explicite, jamais un suffixe « _1 » automatique : un suffixe silencieux
    fait pointer une règle sur la mauvaise colonne, et pandas renvoie alors un
    DataFrame là où le DSL attend une Series.
    """
class InvalidRangeError(ValueError):
    """La plage demandée n'est pas exploitable."""
class DataBeyondRangeError(ValueError):
    """Il reste de la donnée sous la dernière ligne lue.

    C'est LE silence que §5.2e existe pour fermer : une borne de fin figée sur le
    fichier de juillet tronque celui d'août sans rien dire, et le rapport annonce
    « 0 anomalie » sur un périmètre amputé.
    """
def decompose_range(range_str: str) -> tuple[int, int, int, int]:
    """« B4:H128 » → (col_debut, ligne_debut, col_fin, ligne_fin), en base 1."""
    match = RANGE_PATTERN.match(range_str.upper())
    if not match:
        raise InvalidRangeError(f"plage invalide : {range_str!r}. Attendu « B4:H128 ».")
    col_start, row_start, col_end, row_end = match.groups()
    start, end = column_index_from_string(col_start), column_index_from_string(col_end)
    if start > end or int(row_start) > int(row_end):
        raise InvalidRangeError(f"plage aux bornes inversées : {range_str!r}")
    return start, int(row_start), end, int(row_end)
def compose_column_name(levels: list[Any], separator: str) -> str:
    """Concatène les niveaux d'un en-tête multi-lignes.

    Trois règles, chacune fermant un cas fréquent :
    1. les niveaux vides ou NaN sont IGNORÉS — `["", "Filiale"]` donne « Filiale » ;
    2. les espaces de début et de fin sont supprimés à chaque niveau ;
    3. un niveau « Unnamed: N » produit par pandas est traité comme vide.
    """
    fragments: list[str] = []
    for level in levels:
        if level is None or (isinstance(level, float) and pd.isna(level)):
            continue
        text = str(level).strip()
        if not text or text.lower() == "nan" or text.startswith("Unnamed:"):
            continue
        fragments.append(text)
    return separator.join(fragments)
def _flatten_headers(raw: pd.DataFrame, header_row_count: int, separator: str) -> list[str]:
    """Construit les noms de colonnes depuis les `header_row_count` premières lignes.

    Les cellules fusionnées sont propagées vers la droite (`ffill` sur l'axe des
    colonnes) avant concaténation : c'est le cas normal d'un en-tête Excel à deux
    niveaux, où « Revenus » ne figure que dans la première cellule du groupe.
    """
    headers = raw.iloc[:header_row_count].copy()
    headers = headers.ffill(axis=1) if header_row_count > 1 else headers
    names = [compose_column_name(headers.iloc[:, position].tolist(), separator) for position in range(headers.shape[1])]
    names = [name or f"colonne_{position + 1}" for position, name in enumerate(names)]
    duplicates = {name for name in names if names.count(name) > 1}
    if duplicates:
        positions = {name: [i + 1 for i, n in enumerate(names) if n == name] for name in sorted(duplicates)}
        raise DuplicateColumnsError(
            f"colonnes en double après concaténation des en-têtes : {positions}. "
            "Un suffixe automatique ferait pointer une règle sur la mauvaise colonne."
        )
    return names
def read_range(
    path: Path,
    *,
    sheet: str,
    range_str: str,
    header_rows: int,
    separator: str,
    observer: ReadObserver | None = None,
) -> pd.DataFrame:
    """Lit une plage explicite. Mode dégradé : aucune vérification de structure."""
    col_start, row_start, col_end, row_end = decompose_range(range_str)
    raw = pd.read_excel(
        path,
        sheet_name=sheet,
        header=None,
        usecols=range(col_start - 1, col_end),
        skiprows=row_start - 1,
        nrows=row_end - row_start + 1,
        engine=excel_engine(path) or "openpyxl",
    )
    if raw.empty:
        raise InvalidRangeError(
            f"la plage {range_str} de la feuille {sheet!r} ne contient aucune ligne. "
            "Un résultat vide produirait un contrôle « tout ok » silencieux."
        )
    names = _flatten_headers(raw, header_rows, separator)
    data = raw.iloc[header_rows:].reset_index(drop=True)
    data.columns = pd.Index(names)
    if observer is not None:
        observe_read(
            observer,
            data,
            actual_sheet=sheet,
            coordinate_type="excel",
            physical_rows=range(row_start + header_rows, row_start + header_rows + len(data)),
        )
    return data
@dataclass(frozen=True)
class BlockEnd:
    """Où s'arrête la donnée. Miroir du bloc `end_rule` du JSON.

    `kind` est LU, pas décoratif : avec « until_blank », `last_row` est refusé, et
    avec « fixed_row » on vérifie qu'il ne reste rien d'exploitable en dessous.
    """
    kind: str = "until_blank"
    exclude_pattern: str | None = None
    last_row: int | None = None
    def __post_init__(self) -> None:
        if self.kind == "fixed_row" and self.last_row is None:
            raise InvalidRangeError("end_rule.kind='fixed_row' exige last_row")
        if self.kind == "until_blank" and self.last_row is not None:
            raise InvalidRangeError(
                "end_rule.kind='until_blank' n'accepte pas last_row : deux règles de fin concurrentes, dont une seule s'appliquerait."
            )
@dataclass(frozen=True)
class AnchoredReading:
    """Où commence la donnée, et comment lire son en-tête. Miroir de `anchor`.

    Regroupé en objets plutôt qu'égrené en neuf paramètres : neuf arguments
    d'affilée finissent par être passés dans le désordre, et le seul signal serait
    des colonnes lues de travers — sans exception levée. Le découpage suit celui du
    JSON (anchor / end_rule) pour qu'il n'y ait qu'une structure à comprendre.
    """
    sheet: str
    first_data_row: int
    first_col: str
    last_col: str
    header_rows: int = 1
    separator: str = " / "
    end: BlockEnd = field(default_factory=BlockEnd)
def read_anchored(path: Path, reading: AnchoredReading, *, observer: ReadObserver | None = None) -> tuple[pd.DataFrame, list[int]]:
    """Lit depuis une ancre jusqu'à la fin de bloc, et rend les numéros de ligne Excel.

    Le début est fixe, la fin est une RÈGLE. Une plage à bornes fixes est fausse dès
    que le fichier change de hauteur — et c'est le cas normal d'un fichier mensuel.
    """
    col_start = column_index_from_string(reading.first_col.upper())
    col_end = column_index_from_string(reading.last_col.upper())
    header_row = reading.first_data_row - reading.header_rows
    raw = pd.read_excel(
        path,
        sheet_name=reading.sheet,
        header=None,
        usecols=range(col_start - 1, col_end),
        skiprows=header_row - 1,
        engine=excel_engine(path) or "openpyxl",
    )
    names = _flatten_headers(raw, reading.header_rows, reading.separator)
    data = raw.iloc[reading.header_rows :].copy()
    excel_rows = [reading.first_data_row + position for position in range(len(data))]
    data.columns = pd.Index(names)
    data = data.reset_index(drop=True)
    if reading.end.kind == "fixed_row":
        keep_rows = [i for i, row in enumerate(excel_rows) if row <= (reading.end.last_row or 0)]
        try:
            _check_nothing_beyond(data, keep_rows, reading)
        except DataBeyondRangeError:
            if observer is not None:
                unresolved: list[ReadDisposition] = ["non_resolue"] * len(data)
                observe_read(
                    observer,
                    data,
                    actual_sheet=reading.sheet,
                    coordinate_type="excel",
                    physical_rows=excel_rows,
                    dispositions=unresolved,
                )
            raise
    else:
        keep_rows = _until_first_blank_row(data)
    observed_data = data if observer is not None else None
    observed_rows = excel_rows if observer is not None else None
    data = data.iloc[keep_rows].reset_index(drop=True)
    excel_rows = [excel_rows[i] for i in keep_rows]
    excluded: list[bool] = [False] * len(data)
    if reading.end.exclude_pattern:
        mask = _exclusion_mask(data, reading.end.exclude_pattern)
        excluded = mask.tolist()
        data = data.loc[~mask].reset_index(drop=True)
        excel_rows = [row for row, excluded in zip(excel_rows, mask, strict=True) if not excluded]
    if observer is not None and observed_data is not None:
        dispositions: list[ReadDisposition] = ["hors_perimetre"] * len(observed_data)
        for position, is_excluded in zip(keep_rows, excluded, strict=True):
            dispositions[position] = "exclue" if is_excluded else "retenue"
        observe_read(
            observer,
            observed_data,
            actual_sheet=reading.sheet,
            coordinate_type="excel",
            physical_rows=observed_rows,
            dispositions=dispositions,
            exclusion_reason="exclude_rows_matching" if any(excluded) else None,
            filter_ref="resolution.end_rule.exclude_rows_matching" if any(excluded) else None,
        )
    if data.empty:
        raise InvalidRangeError(
            f"l'ancre {reading.first_col}{reading.first_data_row} de la feuille "
            f"{reading.sheet!r} ne donne aucune "
            "ligne exploitable. Un résultat vide produirait un contrôle « tout ok » silencieux."
        )
    return data, excel_rows
def _check_nothing_beyond(data: pd.DataFrame, keep_rows: list[int], reading: "AnchoredReading") -> None:
    """Troisième vérification de §5.2e : rien d'exploitable sous la dernière ligne.

    Une borne de fin figée est fausse dès que le fichier grandit. Sans ce contrôle,
    « expected_row_count » est satisfait PAR LA TRONCATURE ELLE-MÊME : on lit
    toujours 124 lignes, donc le volume est toujours conforme, et les nouvelles
    filiales n'existent tout simplement pas pour le contrôle.
    """
    remainder = data.iloc[len(keep_rows) :]
    if remainder.empty:
        return
    non_empty = remainder.loc[~remainder.isna().all(axis=1)]
    if reading.end.exclude_pattern is not None and not non_empty.empty:
        non_empty = non_empty.loc[~_exclusion_mask(non_empty, reading.end.exclude_pattern)]
    if not non_empty.empty:
        raise DataBeyondRangeError(
            f"{len(non_empty)} ligne(s) exploitable(s) sous la ligne "
            f"{reading.end.last_row} de la feuille {reading.sheet!r} : elles ne seraient "
            "jamais contrôlées.\n"
            "→ Passer end_rule.kind à « until_blank », ou relancer la résolution."
        )
def _until_first_blank_row(data: pd.DataFrame) -> list[int]:
    """Index des lignes jusqu'à la première entièrement vide (exclue)."""
    fully_empty = data.isna().all(axis=1)
    first_empty_indices = fully_empty[fully_empty].index.tolist()
    limit = int(first_empty_indices[0]) if first_empty_indices else len(data)
    return list(range(limit))
def _exclusion_mask(data: pd.DataFrame, pattern: str) -> pd.Series:
    """Lignes dont une cellule texte correspond au motif d'exclusion (TOTAL…)."""
    compiled_pattern = re.compile(pattern, re.IGNORECASE)
    return data.apply(
        lambda row: any(isinstance(v, str) and compiled_pattern.search(v) for v in row.to_numpy()),
        axis=1,
    )
