"""Les sources du nœud 1 et leurs garde-fous.

Trois vérifications à chaque exécution en mode « frozen », chacune bloquante :
signature d'en-tête, fin de bloc, volume. La révision 1 ne vérifiait que la
première — l'en-tête est pourtant la partie du fichier qui bouge le moins

"""
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol
import pandas as pd
from app import config_control as cc
from app.core.utils_hash import compute_header_signature
from app.main_pipeline_control.models.control_params import SourceParams
from app.main_pipeline_control.step1_data_ingestion.excel import (
    AnchoredReading,
    BlockEnd,
    decompose_range,
    read_anchored,
    read_range,
    read_sheet,
    sheet_names,
)
from app.main_pipeline_control.step1_data_ingestion.observation import ReadObserver, observe_read
class SourceUnavailableError(NotImplementedError):
    """Le mode de source demandé n'est pas implémenté en v1."""
class StructureChangedError(RuntimeError):
    """Le fichier ne correspond plus à ce qui a été résolu.

    Échec bruyant plutôt que lecture silencieusement décalée d'une colonne ou
    tronquée de trois lignes.
    """
def source_signature(data: pd.DataFrame) -> str:
    """Signature d'en-tête d'une source, INSENSIBLE aux colonnes réservées.

    Cette valeur est calculée à deux moments par deux acteurs différents : l'agent
    de résolution l'écrit dans le JSON (sur la donnée brute), le nœud la vérifie à
    chaque exécution (sur la donnée qui porte déjà, ou pas encore, l'identité
    technique). Si les deux ne voyaient pas les mêmes colonnes, chaque contrôle
    échouerait au premier run et on « corrigerait » en désactivant la vérification.

    Ignorer les colonnes réservées rend la fonction indépendante du moment où on
    l'appelle : il n'y a plus d'ordre à respecter, donc plus d'ordre à se tromper.
    """
    business_columns = [
        c
        for c in data.columns
        if c not in cc.RESERVED_COLUMNS and not re.fullmatch(r"_input_source_(?:name|sheet|row)(?:_(?:[2-9]|[1-9][0-9]+))?", str(c))
    ]
    return compute_header_signature(business_columns)
class DataSource(Protocol):
    """Contrat commun à toutes les sources du nœud 1."""
    def read(self, params: SourceParams, path: Path, *, observer: ReadObserver | None = None) -> tuple[pd.DataFrame, list[int]]:
        """Lit la source et rend (donnees, numeros de ligne dans le fichier)."""
class ExcelDataSource:
    """Lecture d'un classeur. Renvoie le DataFrame et les numéros de ligne Excel."""
    def read(self, params: SourceParams, path: Path, *, observer: ReadObserver | None = None) -> tuple[pd.DataFrame, list[int]]:
        """Lit selon l'ancre si une résolution existe, sinon selon la plage figée.

        Après chaque lecture, les colonnes et feuilles en français sont normalisées
        vers leurs équivalents anglais canoniques via column_aliases.
        """
        from app.main_pipeline_control.step1_data_ingestion.column_aliases import (
            normalize_columns,
            normalize_sheet_name,
        )
        separator = params.header.concat_separator
        resolution = params.resolution
        source_hint = params.sheet or str(path.name)
        if resolution is not None and resolution.anchor is not None:
            anchor = resolution.anchor
            observation_options = {"observer": observer} if observer is not None else {}
            data, rows = read_anchored(
                path,
                AnchoredReading(
                    sheet=anchor.sheet,
                    first_data_row=anchor.first_data_row,
                    first_col=anchor.first_col,
                    last_col=anchor.last_col,
                    header_rows=params.header.rows,
                    separator=separator,
                    end=BlockEnd(
                        kind=resolution.end_rule.kind,
                        exclude_pattern=resolution.end_rule.exclude_rows_matching,
                        last_row=resolution.end_rule.last_row,
                    ),
                ),
                **observation_options,
            )
            return normalize_columns(data, source_hint), rows
        if params.cell_range is None and params.sheet is not None:
            # Pas de plage ni d'ancre, mais un onglet est spécifié :
            # lire la feuille entière avec pandas (mode "full sheet").
            sheet = params.sheet
            available = sheet_names(path)
            if sheet not in available:
                candidate = sheet  # valeur par défaut si rien ne matche
                # 1. Fallbacks de renommage métier connus (ex: BU_Eligible ↔ DefaultService)
                _SHEET_FALLBACKS = {
                    "DefaultService_BU_Section": "BU_Eligible",
                    "BU_Eligible": "DefaultService_BU_Section",
                }
                if _SHEET_FALLBACKS.get(sheet, sheet) in available:
                    candidate = _SHEET_FALLBACKS[sheet]
                # 2. Résolution inverse FR↔EN : normaliser les feuilles disponibles vers EN
                #    et chercher le nom EN demandé parmi les normalisés.
                #    Couvre : params.sheet="List_of_perimeters", fichier="Liste_des_perimetres"
                #    ainsi que : params.sheet="Liste_des_perimetres", fichier="List_of_perimeters"
                elif sheet not in available:
                    en_to_actual = {normalize_sheet_name(s): s for s in available}
                    # Aussi normaliser le nom demandé lui-même (si c'est du FR)
                    sheet_normalized = normalize_sheet_name(sheet)
                    if sheet_normalized in en_to_actual:
                        # Le fichier a une feuille FR qui normalise vers l'EN du sheet demandé
                        candidate = en_to_actual[sheet_normalized]
                    elif sheet_normalized in available:
                        # Le sheet demandé était FR, et sa forme EN est directement disponible
                        candidate = sheet_normalized
                    else:
                        # 3. Fuzzy match direct sur les noms bruts du classeur (dernier recours)
                        from rapidfuzz import process as fuzz_process
                        from app.main_pipeline_control.step1_data_ingestion.column_aliases import (
                            FUZZY_SCORE_CUTOFF,
                        )
                        fuzzy = fuzz_process.extractOne(sheet, available, score_cutoff=FUZZY_SCORE_CUTOFF)
                        if fuzzy:
                            candidate = fuzzy[0]
                sheet = candidate
            data = read_sheet(
                path,
                sheet_name=sheet,
                header=0 if params.header.rows >= 1 else None,
                dtype=str,
                keep_default_na=False,
            )
            if observer is not None:
                actual_first_row = 2 if params.header.rows >= 1 else 1
                observe_read(
                    observer,
                    data,
                    actual_sheet=sheet,
                    coordinate_type="excel",
                    physical_rows=range(actual_first_row, actual_first_row + len(data)),
                )
            if data.empty:
                raise StructureChangedError(f"L'onglet {sheet!r} est vide (0 ligne de données).")
            first_row = 1 + params.header.rows
            return normalize_columns(data, source_hint), [first_row + i for i in range(len(data))]
        if params.cell_range is None or params.sheet is None:
            raise StructureChangedError("source sans plage ni ancre exploitable : impossible de lire quoi que ce soit.")
        observation_options = {"observer": observer} if observer is not None else {}
        data = read_range(
            path,
            sheet=params.sheet,
            range_str=params.cell_range,
            header_rows=params.header.rows,
            separator=separator,
            **observation_options,
        )
        _, start_row, _, _ = decompose_range(params.cell_range)
        first_row = start_row + params.header.rows
        return normalize_columns(data, source_hint), [first_row + i for i in range(len(data))]
class CsvDataSource:
    """Lit un fichier CSV avec pandas.

    Le CSV ne porte pas de notion de feuille ni de plage : on lit tout le fichier.
    Le numéro de ligne Excel est simulé à partir de 2 (header = ligne 1).
    """
    def read(self, params: SourceParams, path: Path, *, observer: ReadObserver | None = None) -> tuple[pd.DataFrame, list[int]]:
        from app.main_pipeline_control.step1_data_ingestion.column_aliases import normalize_columns
        data = pd.read_csv(
            path,
            sep=params.separator,
            encoding=params.encoding,
            decimal=params.decimal_separator,
            header=0 if params.header.rows >= 1 else None,
            dtype=str,
            keep_default_na=False,
        )
        if observer is not None:
            observe_read(observer, data, actual_sheet=None, coordinate_type="enregistrement_csv")
        if data.empty:
            raise SourceUnavailableError(f"Le fichier CSV {path.name!r} est vide (0 ligne de données).")
        first_row = 1 + params.header.rows  # header.rows lignes d'en-tête + 1
        return normalize_columns(data, path.name), [first_row + i for i in range(len(data))]
class DsetDataSource:
    """Lit un fichier .dset EasyMorph et le convertit en DataFrame.

    Délègue à `easymorph.read_dset` — module interne au backend qui encapsule
    proprement le parser binaire sans recourir à `sys.path.insert`.
    """
    def read(self, params: SourceParams, path: Path, *, observer: ReadObserver | None = None) -> tuple[pd.DataFrame, list[int]]:
        from app.main_pipeline_control.step1_data_ingestion.easymorph import (
            DsetParseError,
            read_dset,
        )
        try:
            data = read_dset(path)
        except DsetParseError as exc:
            raise SourceUnavailableError(str(exc)) from exc
        if observer is not None:
            observe_read(observer, data, actual_sheet=None, coordinate_type="enregistrement_dset")
        first_row = 2  # simulé : header = ligne 1, données à partir de la ligne 2
        return data, [first_row + i for i in range(len(data))]
class DatabaseDataSource:
    """Stub : la connexion n'existe pas encore.

    Lève au lieu de renvoyer du vide — une source muette qui renverrait un
    DataFrame vide produirait un contrôle « tout ok » parfaitement silencieux.
    Zéro ligne contrôlée, zéro « ko », rapport vert silencieux.
    """
    def read(self, params: SourceParams, path: Path, *, observer: ReadObserver | None = None) -> tuple[pd.DataFrame, list[int]]:
        """Lève systématiquement : aucune connexion n'est configurée en v1."""
        del params, path, observer  # signature imposée par le Protocol DataSource
        raise SourceUnavailableError("Mode 'bdd' non disponible : aucune connexion configurée. Utiliser mode='xlsx'.")
def _factory(mode: str) -> DataSource:
    if mode == "xlsx":
        return ExcelDataSource()
    if mode in ("csv", "xlsb"):
        # Les .xlsb sont convertis en .csv à l'upload (inputs.py) ;
        # le fichier sur disque est donc un CSV même si le mode déclare "xlsb".
        return CsvDataSource()
    if mode == "dset":
        return DsetDataSource()
    return DatabaseDataSource()
def check_structure(data: pd.DataFrame, params: SourceParams, *, source_name: str) -> None:
    """Applique les vérifications de structure d'un mode « frozen »."""
    resolution = params.resolution
    if resolution is None or resolution.mode != "frozen":
        return
    if resolution.header_signature:
        expected_sig = resolution.header_signature.removeprefix("sha256:")
        found_sig = source_signature(data)
        if found_sig != expected_sig:
            raise StructureChangedError(
                f"La structure de la source {source_name!r} a changé depuis la résolution "
                f"du {resolution.resolved_at}.\n"
                f"En-têtes attendus : sha256:{expected_sig[:8]}…\n"
                f"En-têtes trouvés  : {', '.join(map(str, data.columns))} "
                f"(sha256:{found_sig[:8]}…)\n"
                "→ Relancer la résolution : POST /api/controls/{id}/resolve"
            )
    expected = resolution.expected_row_count
    if expected:
        tolerance = resolution.row_count_tolerance
        lower_bound = expected * (1 - tolerance)
        upper_bound = expected * (1 + tolerance)
        if not lower_bound <= len(data) <= upper_bound:
            raise StructureChangedError(
                f"Le volume lu sur la source {source_name!r} s'écarte de la résolution : "
                f"{expected} lignes attendues (±{tolerance:.0%}), {len(data)} lues.\n"
                "→ Vérifier le fichier, puis relancer la résolution si le changement "
                "est légitime."
            )
def read_source(source_name: str, params: SourceParams, path: Path, *, observer: ReadObserver | None = None) -> pd.DataFrame:
    """Lit une source, pose l'identité technique, et vérifie la structure.

    L'identité technique est posée ICI et pas plus loin : c'est le seul endroit où
    le numéro de ligne du classeur est encore connu. `_source_row` porte le numéro
    de ligne ABSOLU dans la feuille, pas l'index pandas — ce dernier part de 0 sur
    la première ligne lue, donc il ne désigne rien pour quelqu'un qui ouvre le
    classeur.
    """
    if not path.is_file():
        raise FileNotFoundError(f"source {source_name!r} : fichier introuvable ({path})")
    reader = _factory(params.mode)
    data, excel_rows = reader.read(params, path, observer=observer) if observer is not None else reader.read(params, path)
    check_structure(data, params, source_name=source_name)
    sheet = params.sheet or (params.resolution.anchor.sheet if params.resolution and params.resolution.anchor else "")
    imported_identity = [column for column in cc.TECHNICAL_IDENTITY_COLUMNS if column in data.columns]
    if imported_identity:
        # Keep exported provenance as history; the active identity addresses this read.
        generation = 1
        suffix = ""
        while any(f"_input{column}{suffix}" in data.columns for column in cc.TECHNICAL_IDENTITY_COLUMNS):
            generation += 1
            suffix = f"_{generation}"
        data = data.rename(columns={column: f"_input{column}{suffix}" for column in imported_identity})
    data.insert(0, cc.COL_SOURCE_ROW, excel_rows)
    data.insert(0, cc.COL_SOURCE_SHEET, sheet)
    data.insert(0, cc.COL_SOURCE_NAME, source_name)
    return data
def read_mapping_observed(params: SourceParams, path: Path, *, observer: ReadObserver) -> pd.DataFrame:
    """Observe the pilot's whole mapping read without aliases or a second read.

    Same parsing contract as execution_manifest.read_mapping_source: preserve
    duplicate headers/formulas for compiler validation and close workbook handles.
    Legacy (no observer) still calls that original helper from the node.
    """
    import csv
    import openpyxl
    if path.suffix.lower() == ".parquet":
        data = pd.read_parquet(path)
        observe_read(observer, data, actual_sheet=None, coordinate_type="enregistrement_parquet")
        return data
    if params.mode in ("xlsx", "xlsb") and path.suffix.lower() != ".csv":
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=False)
        try:
            sheet_name = params.sheet or (params.resolution.anchor.sheet if params.resolution and params.resolution.anchor else None)
            sheet = workbook[sheet_name] if sheet_name else workbook.worksheets[0]
            rows: Iterator[Any] = iter(sheet.iter_rows(values_only=True))
            headers = next(rows, ())
            data = pd.DataFrame(list(rows), columns=headers)
            observe_read(observer, data, actual_sheet=sheet.title, coordinate_type="excel", physical_rows=range(2, len(data) + 2))
            return data
        finally:
            workbook.close()
    if params.mode in ("csv", "xlsb") or path.suffix.lower() == ".csv":
        with path.open("r", encoding=params.encoding, newline="") as reader:
            rows = csv.reader(reader, delimiter=params.separator)
            headers = next(rows, ())
            data = pd.DataFrame(list(rows), columns=headers)
        observe_read(observer, data, actual_sheet=None, coordinate_type="enregistrement_csv")
        return data
    return read_source("mapping_categorization", params, path, observer=observer)
