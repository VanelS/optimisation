"""Sorties par périmètre (APAC / HO / Controls) et distribution CC&C par opérateur.

Port des modules EasyMorph `OD_With_Categorization_*` et `CCC_*` du projet
`od-categorization`, appliqué au DataFrame jugé de `manual_entries_categorization`.

Un livrable, écrit à côté du classeur principal dans le répertoire du run
(donc listé et téléchargeable par `/api/executions/{run_id}/artifacts`) :

- `<control>_perimeters_<ts>.xlsx` : feuille `Global` (toutes les lignes du résultat ; elle remplace
  l'ancien classeur `<control>_processed_<ts>.xlsx`), feuilles `APAC_PNL`, `HO_PNL`, `APAC_CRS`, `HO_CRS`
  (résultat d'une part, bilan et hors bilan d'autre part, comme les fichiers métier OD PNL et OD CRS),
  trois feuilles de repli pour les écritures que l'on ne sait pas ranger (`Account_Typology_Missing`,
  `Other_Entities`, `PCI_Classification_Missing`) et `Controls` ;
- l'archive `<control>_cc_c_distribution_<ts>.zip` (un classeur
  `TO_CATEGORIZE_<PCI>_<Opérateur>_<Localisation>.xlsx` par triplet) n'est plus écrite depuis le
  2026-12-18 ; son découpage et son écriture restent dans ce module, sans appel.

Les catégories lues sont celles du RÉSULTAT (`macro_category`, `submacro_category`),
pas les colonnes source `Macro_Category` / `Submacro_Category`. Les fonctions de
découpage sont pures : seul `write_perimeter_outputs` fait de l'I/O.
"""
import os
import zipfile
from dataclasses import dataclass
from io import BytesIO
from numbers import Number
from pathlib import Path
from typing import Any, Final
import numpy as np
import pandas as pd
import xlsxwriter
from loguru import logger
from xlsxwriter.exceptions import XlsxWriterException
from app.core.utils_io import clean_filename, output_name
from app.main_pipeline_control.step4_action.postprocess.excel_labels import excel_labels
from app.main_pipeline_control.step4_action.postprocess.xlsx_fast_rows import write_data_rows
ENTITY: Final = "Entity"
LOCATION: Final = "Location"
CLASSIFICATION_PCI: Final = "Classification_PCI"
PCI_CLASSIFICATION: Final = "PCI_Classification"
ACCOUNT_TYPOLOGY: Final = "Account_Typology"
OPERATOR_NAME: Final = "Operator_Name"
RESULT_MACRO: Final = "macro_category"
RESULT_SUBMACRO: Final = "submacro_category"
MISSING: Final = "Missing"
APAC: Final = "APAC"
HO: Final = "HO"
#: Les entités comptables APAC portent ce préfixe (`PA868`, `PA275`…) ; celles du siège sont en `NX`.
APAC_ENTITY_PREFIX: Final = "PA"
HO_ENTITY_PREFIX: Final = "NX"
PNL_LABEL: Final = "P&L"
BALANCE_SHEET_LABEL: Final = "BS & Off BS"
PNL_CODE: Final = "PL"
BALANCE_SHEET_CODE: Final = "CRS"
#: Suffixes des feuilles du classeur de périmètres : `<périmètre>_PNL` et `<périmètre>_CRS`.
PNL_SHEET: Final = "PNL"
BALANCE_SHEET_SHEET: Final = BALANCE_SHEET_CODE
CONTROLS_SHEET: Final = "Controls"
#: Toutes les lignes du résultat (demande du PO), juste après la notice : remplace le classeur principal séparé.
GLOBAL_SHEET: Final = "Global"
#: Feuilles de repli : écritures que l'on ne sait pas ranger, mises à part et jamais supprimées.
TYPOLOGY_MISSING_SHEET: Final = "Account_Typology_Missing"
OTHER_ENTITIES_SHEET: Final = "Other_Entities"
CLASSIFICATION_MISSING_SHEET: Final = "PCI_Classification_Missing"
OTHER_LOCATION: Final = "Other"
#: Première feuille du classeur : ce que contient chaque feuille, en clair, et combien d'écritures.
README_SHEET: Final = "Lisez_moi"
README_COLUMNS: Final = ("Feuille", "Contenu", "Nombre d'écritures")
#: Première colonne des feuilles de repli : pourquoi l'écriture a été mise à part.
REASON_COLUMN: Final = "Motif"
_FALLBACK_REASONS: Final = {
    TYPOLOGY_MISSING_SHEET: "Compte absent du référentiel des comptes : typologie du compte inconnue",
    OTHER_ENTITIES_SHEET: "Entité ni APAC (code en PA) ni siège (code en NX), ou entité vide",
    CLASSIFICATION_MISSING_SHEET: "Classification du compte inconnue : ni résultat, ni bilan, ni hors bilan",
}
_SHEET_NOTES: Final = {
    GLOBAL_SHEET: (
        "Toutes les écritures du résultat, une ligne par écriture, dans l'ordre du résultat : celles des feuilles de périmètre "
        "et celles des feuilles de repli, dont la colonne Motif dit pourquoi elles ont été mises à part (vide sinon). "
        "Elles figurent AUSSI dans les autres feuilles : ne pas additionner cette feuille aux autres."
    ),
    f"{APAC}_{PNL_SHEET}": "Entités APAC (code en PA, ou listées dans le paramétrage). Comptes de résultat : PCI_Classification = PnL.",
    f"{HO}_{PNL_SHEET}": "Entités du siège (code en NX). Comptes de résultat : PCI_Classification = PnL.",
    f"{APAC}_{BALANCE_SHEET_SHEET}": (
        "Entités APAC (code en PA, ou listées dans le paramétrage). Comptes de bilan et de hors bilan : toute classification autre que PnL."
    ),
    f"{HO}_{BALANCE_SHEET_SHEET}": "Entités du siège (code en NX). Comptes de bilan et de hors bilan : toute classification autre que PnL.",
    APAC: "Entités APAC, résultat et bilan confondus : la colonne PCI_Classification est absente, la séparation PNL / CRS est impossible.",
    HO: "Entités du siège, résultat et bilan confondus : la colonne PCI_Classification est absente, la séparation PNL / CRS est impossible.",
    TYPOLOGY_MISSING_SHEET: (
        "Écritures retirées des feuilles de périmètre : leur compte (PCI) n'a pas été trouvé dans le référentiel des comptes, "
        "la colonne Account_Typology vaut Missing ou est vide. À faire : compléter le référentiel des comptes, puis relancer."
    ),
    OTHER_ENTITIES_SHEET: (
        "Écritures retirées des feuilles de périmètre : leur entité n'est ni APAC (code en PA) ni siège (code en NX), ou elle est vide. "
        "À faire : vérifier le code de l'entité ; si elle est APAC, l'ajouter au paramètre location_apac_entities du contrôle."
    ),
    CLASSIFICATION_MISSING_SHEET: (
        "Écritures retirées des feuilles de périmètre : la colonne PCI_Classification vaut Missing ou est vide, on ne sait donc pas "
        "si le compte relève du résultat ou du bilan. À faire : compléter la classification du compte, puis relancer."
    ),
    CONTROLS_SHEET: (
        "Écritures qui restent à catégoriser : macro ou sous-macro à Missing. Elles figurent AUSSI dans leur feuille de périmètre "
        "ou de repli : ne pas les additionner aux autres feuilles."
    ),
}
_README_FOOTNOTE: Final = (
    "Hors Global et Controls, chaque écriture figure dans une feuille et une seule. Les feuilles de repli portent une colonne Motif."
)
NO_OPERATOR_LABEL: Final = "SANS_OPERATEUR"
PERIMETERS_STEP: Final = "perimeters"
DISTRIBUTION_STEP: Final = "cc_c_distribution"
DISTRIBUTION_SHEET: Final = "Sheet1"
#: Colonnes remises à CC&C, dans l'ordre du projet EasyMorph. `Macro_Category` et
#: `Submacro_Category` y portent les catégories du résultat Hermes.
CCC_COLUMNS: Final[tuple[str, ...]] = (
    "Key",
    "Activity",
    "Management_Application",
    "Accounting_Application",
    "TradeID",
    "BO_Contract_Nb",
    "ISIN_Code",
    "PCI",
    "Accounting_Event_Code",
    "RDJ_Product_Code",
    "Value_Date",
    "Origin_Ccy",
    "Net_Amount_Accounting_Ccy",
    "Accounting_Entry_Comment",
    "External_Counterparty",
    "Imputation_Date",
    "Macro_Category_OD",
    "Accounting_Result",
    "Accounting_Result_df",
    "eMatch_Product",
    PCI_CLASSIFICATION,
    OPERATOR_NAME,
    "Division_Manager",
    "Section_Manager",
    "Correction_Type_Detail",
    "Macro_Category",
    "Submacro_Category",
    LOCATION,
)
_HEADER_FORMAT: Final = {"bold": True, "font_color": "#FFFFFF", "bg_color": "#581D74", "align": "center", "valign": "vcenter"}
_COLUMN_WIDTH: Final = 18
#: Clé des métriques du run qui dit où en est le classeur des périmètres : ``failed`` (avec ``error``) ou ``regenerated``.
PERIMETERS_METRIC: Final = "perimeters_workbook"
#: Erreurs de données ou d'écriture du classeur : le run reste réussi, l'échec est enregistré, le classeur se régénère.
PERIMETER_WRITE_ERRORS: Final = (OSError, ValueError, LookupError, TypeError, AttributeError, XlsxWriterException)
_FAILURE_MESSAGE_LIMIT: Final = 500
class PerimeterOutputsError(ValueError):
    """Les colonnes nécessaires au découpage par périmètre sont absentes."""
def perimeters_failure(error: BaseException) -> dict[str, str]:
    """État « en échec » du classeur des périmètres, avec sa cause lisible (type et message, bornés)."""
    return {"status": "failed", "error": f"{type(error).__name__}: {error}"[:_FAILURE_MESSAGE_LIMIT]}
@dataclass(frozen=True, slots=True)
class PerimeterTables:
    apac: pd.DataFrame
    ho: pd.DataFrame
    controls: pd.DataFrame
@dataclass(frozen=True, slots=True)
class OperatorBatch:
    pci_code: str
    operator: str
    location: str
    table: pd.DataFrame
    @property
    def file_name(self) -> str:
        stem = f"TO_CATEGORIZE_{self.pci_code}_{self.operator or NO_OPERATOR_LABEL}_{self.location}"
        return f"{clean_filename(stem)}.xlsx"
# — Découpage (fonctions pures) ─────────────────────────────────────────────
def _require_columns(frame: pd.DataFrame, columns: tuple[str, ...]) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise PerimeterOutputsError(f"colonnes absentes du résultat : {', '.join(missing)}")
def _text(series: pd.Series) -> pd.Series:
    """Texte sans espaces de bord ; vide pour NaN, None et pd.NA."""
    return series.astype("string").fillna("").str.strip().astype(object)
def _uncategorized_mask(frame: pd.DataFrame) -> pd.Series:
    return (_text(frame[RESULT_MACRO]) == MISSING) | (_text(frame[RESULT_SUBMACRO]) == MISSING)
def _pci_label(value: Any) -> str:
    return PNL_LABEL if _is_pnl(value) else BALANCE_SHEET_LABEL
def _pci_code(value: Any) -> str:
    return PNL_CODE if _is_pnl(value) else BALANCE_SHEET_CODE
def _is_pnl(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() == "pnl"
def _apac_mask(entities: pd.Series, apac_entities: list[str]) -> pd.Series:
    """Écritures APAC : entité listée dans le paramétrage, ou entité de préfixe `PA`.

    La liste seule ne suffit pas : une entité `PA` oubliée du paramètre (ou écrite avec une autre casse)
    partait en HO sans aucun signal. Le préfixe garantit qu'aucune entité `PA` n'est écrite en HO ;
    la liste reste prise en compte pour une entité APAC qui ne porterait pas ce préfixe.
    """
    codes = _text(entities).str.upper()
    listed = codes.isin({str(entity).strip().upper() for entity in apac_entities} - {""})
    by_prefix = codes.str.startswith(APAC_ENTITY_PREFIX)
    unlisted = sorted(set(codes[by_prefix & ~listed]))
    if unlisted:
        logger.warning(
            "périmètres : entités classées en {} par leur préfixe {}, absentes du paramètre location_apac_entities : {}",
            APAC,
            APAC_ENTITY_PREFIX,
            ", ".join(unlisted),
        )
    return (listed | by_prefix).astype(bool)
def split_by_perimeter(df: pd.DataFrame, apac_entities: list[str]) -> PerimeterTables:
    """APAC (entités listées ou de préfixe `PA`), HO (les autres) et Controls (macro ou sous-macro `Missing`).

    `Location` est écrasée par le périmètre ; `Classification_PCI` n'existe que côté APAC,
    comme dans le projet EasyMorph. Le DataFrame reçu n'est jamais modifié.
    """
    _require_columns(df, (RESULT_MACRO, RESULT_SUBMACRO))
    if ENTITY in df.columns:
        in_apac = _apac_mask(df[ENTITY], apac_entities)
    else:
        logger.warning("périmètres : colonne {} absente, toutes les écritures sont classées en {}", ENTITY, HO)
        in_apac = pd.Series(False, index=df.index)
    apac = df.loc[in_apac].copy()
    apac[LOCATION] = APAC
    apac[CLASSIFICATION_PCI] = apac[PCI_CLASSIFICATION].map(_pci_label) if PCI_CLASSIFICATION in apac.columns else BALANCE_SHEET_LABEL
    ho = df.loc[~in_apac].copy()
    ho[LOCATION] = HO
    controls = df.loc[_uncategorized_mask(df)].copy()
    return PerimeterTables(apac=apac, ho=ho, controls=controls)
def _set_aside(
    locations: list[tuple[str, pd.DataFrame]], column: str, sheet: str, is_apart: Any, reason: str
) -> tuple[list[tuple[str, pd.DataFrame]], pd.DataFrame | None]:
    """Retire de chaque périmètre les écritures désignées par ``is_apart`` ; None si ``column`` est absente.

    Les écritures retirées ne sont pas perdues : elles sont réunies dans une table écrite dans la feuille ``sheet``.
    """
    if any(column not in table.columns for _, table in locations):
        logger.warning("périmètres : colonne {} absente, feuille {} non produite", column, sheet)
        return locations, None
    masks = [is_apart(location, table).astype(bool) for location, table in locations]
    kept = [(location, table.loc[~mask]) for (location, table), mask in zip(locations, masks, strict=True)]
    # Index d'origine conservé (non écrit dans la feuille) : la feuille Global remet les lignes dans l'ordre du résultat.
    apart = pd.concat([table.loc[mask] for (_, table), mask in zip(locations, masks, strict=True)])
    if len(apart):
        logger.warning("périmètres : {} écriture(s) {} retirée(s) des périmètres et écrite(s) dans la feuille {}", len(apart), reason, sheet)
    # Le motif en première colonne : la feuille se comprend sans ouvrir la notice.
    apart.insert(0, REASON_COLUMN, _FALLBACK_REASONS[sheet])
    return kept, apart
def _is_other_entity(location: str, table: pd.DataFrame) -> pd.Series:
    """Écritures classées en HO par défaut alors que leur entité n'est pas du siège (préfixe `NX`)."""
    if location != HO:
        return pd.Series(False, index=table.index)
    return ~_text(table[ENTITY]).str.upper().str.startswith(HO_ENTITY_PREFIX).astype(bool)
def perimeter_sheets(tables: PerimeterTables) -> list[tuple[str, pd.DataFrame]]:
    """Feuilles du classeur : `APAC_PNL`, `HO_PNL`, `APAC_CRS`, `HO_CRS`, trois feuilles de repli, puis `Controls`.

    Une écriture que l'on ne sait pas ranger n'est ni supprimée ni glissée dans une feuille qui ne lui
    correspond pas. Elle est retirée des périmètres et écrite dans une feuille de repli, dans cet ordre :

    - `Account_Typology_Missing` : typologie de compte `Missing` ou vide (compte absent du référentiel) ;
    - `Other_Entities` : entité ni APAC (listée ou préfixe `PA`) ni siège (préfixe `NX`), ou entité vide.
      Sa `Location`, qui vaudrait `HO` par défaut, y est remplacée par `Other` ;
    - `PCI_Classification_Missing` : classification `Missing` ou vide, donc ni résultat ni bilan connu.

    Le reste est séparé comme la distribution CC&C (`_is_pnl`) : `PCI_Classification` = `PnL` va en PNL, toute
    autre valeur en CRS (bilan et hors bilan). Sans colonne `PCI_Classification`, la séparation est impossible :
    les feuilles `APAC` et `HO` sont écrites entières. Une feuille de repli dont la colonne est absente n'est pas
    produite. Chaque écriture figure dans une de ces feuilles et une seule ; `Controls` est indépendante.
    """
    locations = [(APAC, tables.apac), (HO, tables.ho)]
    fallbacks: list[tuple[str, pd.DataFrame]] = []
    locations, apart = _set_aside(
        locations,
        ACCOUNT_TYPOLOGY,
        TYPOLOGY_MISSING_SHEET,
        lambda _, table: _text(table[ACCOUNT_TYPOLOGY]).isin(["", MISSING]),
        f"sans {ACCOUNT_TYPOLOGY} (vide ou {MISSING})",
    )
    if apart is not None:
        fallbacks.append((TYPOLOGY_MISSING_SHEET, apart))
    locations, apart = _set_aside(
        locations, ENTITY, OTHER_ENTITIES_SHEET, _is_other_entity, f"dont l'entité n'est ni {APAC} ni {HO} (préfixe {HO_ENTITY_PREFIX})"
    )
    if apart is not None:
        fallbacks.append((OTHER_ENTITIES_SHEET, apart.assign(**{LOCATION: OTHER_LOCATION})))
    if any(PCI_CLASSIFICATION not in table.columns for _, table in locations):
        logger.warning("périmètres : colonne {} absente, feuilles {} et {} non séparées en PNL / CRS", PCI_CLASSIFICATION, APAC, HO)
        return [*locations, *fallbacks, (CONTROLS_SHEET, tables.controls)]
    locations, apart = _set_aside(
        locations,
        PCI_CLASSIFICATION,
        CLASSIFICATION_MISSING_SHEET,
        lambda _, table: _text(table[PCI_CLASSIFICATION]).isin(["", MISSING]),
        f"sans {PCI_CLASSIFICATION} (vide ou {MISSING})",
    )
    if apart is not None:
        fallbacks.append((CLASSIFICATION_MISSING_SHEET, apart))
    pnl, balance_sheet = [], []
    for location, table in locations:
        is_pnl = table[PCI_CLASSIFICATION].map(_is_pnl).astype(bool)
        pnl.append((f"{location}_{PNL_SHEET}", table.loc[is_pnl]))
        balance_sheet.append((f"{location}_{BALANCE_SHEET_SHEET}", table.loc[~is_pnl]))
    return [*pnl, *balance_sheet, *fallbacks, (CONTROLS_SHEET, tables.controls)]
def with_global_sheet(sheets: list[tuple[str, pd.DataFrame]]) -> list[tuple[str, pd.DataFrame]]:
    """Ajoute en tête la feuille `Global` : toutes les lignes du résultat, chacune une fois, dans l'ordre du résultat.

    Hors `Controls` (qui répète des écritures), les feuilles forment une partition du résultat : leur réunion
    est le résultat entier. Chaque ligne y garde les valeurs de sa feuille (`Location`, `Classification_PCI`
    côté APAC). Colonnes : celles des feuilles APAC, puis `Motif`, vide pour les écritures de périmètre.
    """
    tables = [table for name, table in sheets if name != CONTROLS_SHEET]
    columns = list(dict.fromkeys(column for table in tables for column in table.columns))
    filled = [table for table in tables if len(table)]
    combined = pd.concat(filled).sort_index(kind="stable") if filled else pd.DataFrame()
    return [(GLOBAL_SHEET, combined.reindex(columns=columns)), *sheets]
def readme_table(sheets: list[tuple[str, pd.DataFrame]]) -> pd.DataFrame:
    """Notice du classeur : une ligne par feuille, ce qu'elle contient en clair et son nombre d'écritures."""
    rows: list[tuple[str, str, int | None]] = [(name, _SHEET_NOTES.get(name, ""), len(table)) for name, table in sheets]
    rows.append(("", _README_FOOTNOTE, None))
    return pd.DataFrame(rows, columns=list(README_COLUMNS))
def to_categorize_table(tables: PerimeterTables) -> pd.DataFrame:
    """Écritures APAC et HO à sous-macro `Missing`, colonnes CC&C, PCI recodé `PL` / `CRS`."""
    combined = pd.concat([tables.apac, tables.ho], ignore_index=True)
    pending = combined.loc[_text(combined[RESULT_SUBMACRO]) == MISSING]
    selected = pending.assign(Macro_Category=pending[RESULT_MACRO], Submacro_Category=pending[RESULT_SUBMACRO])
    present = [column for column in CCC_COLUMNS if column in selected.columns]
    absent = [column for column in CCC_COLUMNS if column not in selected.columns]
    if absent:
        logger.warning("distribution CC&C : colonnes absentes ignorées : {}", ", ".join(absent))
    table = selected[present].copy()
    table[PCI_CLASSIFICATION] = table[PCI_CLASSIFICATION].map(_pci_code)
    return table
def operator_batches(table: pd.DataFrame) -> list[OperatorBatch]:
    """Un lot par triplet distinct (PCI, opérateur, localisation), dans un ordre stable."""
    keys = pd.DataFrame(
        {
            "pci": table[PCI_CLASSIFICATION].astype(str).to_numpy(),
            "operator": _text(table[OPERATOR_NAME]).to_numpy(),
            "location": _text(table[LOCATION]).to_numpy(),
        }
    )
    batches = []
    for _, group in keys.groupby(["pci", "operator", "location"], sort=True):
        first = group.iloc[0]
        positions = [int(position) for position in group.index]
        batches.append(
            OperatorBatch(str(first["pci"]), str(first["operator"]), str(first["location"]), table.iloc[positions].reset_index(drop=True))
        )
    return batches
def unique_file_names(batches: list[OperatorBatch]) -> list[str]:
    """Noms de fichiers distincts : le nettoyage ASCII peut faire collisionner deux opérateurs."""
    seen: dict[str, int] = {}
    names = []
    for batch in batches:
        name = batch.file_name
        count = seen.get(name, 0)
        seen[name] = count + 1
        names.append(name if count == 0 else f"{name.removesuffix('.xlsx')}_{count + 1}.xlsx")
    return names
# ── Écriture (I/O) ───────────────────────────────────────────────────────────
def _write_cell(sheet: xlsxwriter.worksheet.Worksheet, row: int, column: int, value: Any) -> None:
    """`write_string` pour tout texte : `write` interpréterait « =… » comme une formule."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        sheet.write_blank(row, column, None)
    elif isinstance(value, str):
        sheet.write_string(row, column, value)
    elif isinstance(value, bool | np.bool_):
        sheet.write_boolean(row, column, bool(value))
    elif isinstance(value, Number):
        sheet.write_number(row, column, float(value))  # type: ignore[arg-type]
    else:
        sheet.write_string(row, column, str(value))
def _write_sheet(workbook: xlsxwriter.Workbook, data: pd.DataFrame, name: str) -> None:
    data = excel_labels(data)  # « hors bilan » : une seule écriture dans le classeur
    sheet = workbook.add_worksheet(name)
    header = workbook.add_format(_HEADER_FORMAT)
    sheet.set_column(0, max(len(data.columns) - 1, 0), _COLUMN_WIDTH)
    sheet.freeze_panes(1, 0)
    for column, label in enumerate(data.columns):
        sheet.write_string(0, column, str(label), header)
    # Même fichier, écrit colonne par colonne ; cellule par cellule si le chemin rapide ne s'applique pas.
    if not write_data_rows(sheet, data, semantics="typed"):
        for row, values in enumerate(data.itertuples(index=False), start=1):
            for column, value in enumerate(values):
                _write_cell(sheet, row, column, value)
    if len(data.columns):
        sheet.autofilter(0, 0, len(data), len(data.columns) - 1)
def _write_readme(workbook: xlsxwriter.Workbook, notice: pd.DataFrame) -> None:
    """Notice en première feuille, texte renvoyé à la ligne pour être lue sans élargir les colonnes."""
    sheet = workbook.add_worksheet(README_SHEET)
    header = workbook.add_format(_HEADER_FORMAT)
    wrapped = workbook.add_format({"text_wrap": True, "valign": "top"})
    for column, width in enumerate((30, 110, 20)):
        sheet.set_column(column, column, width, wrapped)
    sheet.freeze_panes(1, 0)
    for column, label in enumerate(notice.columns):
        sheet.write_string(0, column, str(label), header)
    for row, values in enumerate(notice.itertuples(index=False), start=1):
        for column, value in enumerate(values):
            _write_cell(sheet, row, column, value)
def _new_workbook(target: Path | BytesIO) -> xlsxwriter.Workbook:
    return xlsxwriter.Workbook(target, {"constant_memory": True, "strings_to_urls": False, "nan_inf_to_errors": True})
def write_perimeter_workbook(tables: PerimeterTables, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        workbook = _new_workbook(temporary)
        try:
            sheets = with_global_sheet(perimeter_sheets(tables))
            _write_readme(workbook, readme_table(sheets))
            for name, table in sheets:
                _write_sheet(workbook, table, name)
        finally:
            workbook.close()
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path
def _batch_workbook_bytes(batch: OperatorBatch) -> bytes:
    buffer = BytesIO()
    workbook = _new_workbook(buffer)
    try:
        _write_sheet(workbook, batch.table, DISTRIBUTION_SHEET)
    finally:
        workbook.close()
    return buffer.getvalue()
def write_distribution_archive(batches: list[OperatorBatch], path: Path) -> Path:
    """Archive atomique (fichier temporaire puis remplacement) des classeurs par opérateur."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for batch, name in zip(batches, unique_file_names(batches), strict=True):
                archive.writestr(name, _batch_workbook_bytes(batch))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path
def write_perimeter_outputs(
    df: pd.DataFrame,
    *,
    apac_entities: list[str],
    run_dir: Path,
    control_id: str,
    timestamp: str,
) -> dict[str, str]:
    """Écrit le classeur de périmètres et rend son chemin.

    L'archive CC&C de petits classeurs par opérateur n'est plus produite (demande métier du 2026-12-18) :
    `write_distribution_archive` et le découpage qu'il utilise restent disponibles, mais ne sont plus appelés.
    """
    tables = split_by_perimeter(df, apac_entities)
    perimeters = write_perimeter_workbook(tables, run_dir / output_name(control_id, PERIMETERS_STEP, timestamp, "xlsx"))
    outputs = {"perimeters_path": str(perimeters)}
    logger.info(
        "périmètres : APAC {} | HO {} | Controls {} → {}",
        len(tables.apac),
        len(tables.ho),
        len(tables.controls),
        perimeters.name,
    )
    return outputs
