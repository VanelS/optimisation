"""Sorties par périmètre (APAC / HO / Controls) et distribution CC&C par opérateur.

Port des modules EasyMorph `OD_With_Categorization_*` et `CCC_*` du projet
`od-categorization`, appliqué au DataFrame jugé de `manual_entries_categorization`.

Deux livrables, écrits à côté du classeur principal dans le répertoire du run
(donc listés et téléchargeables par `/api/executions/{run_id}/artifacts`) :

- `<control>_perimeters_<ts>.xlsx` : feuilles `APAC_PNL`, `HO_PNL`, `APAC_CRS`, `HO_CRS` et `Controls`
  (résultat d'une part, bilan et hors bilan d'autre part, comme les fichiers métier OD PNL et OD CRS) ;
- `<control>_cc_c_distribution_<ts>.zip` : un classeur
  `TO_CATEGORIZE_<PCI>_<Opérateur>_<Localisation>.xlsx` par triplet.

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
from app.core.utils_io import clean_filename, output_name
ENTITY: Final = "Entity"
LOCATION: Final = "Location"
CLASSIFICATION_PCI: Final = "Classification_PCI"
PCI_CLASSIFICATION: Final = "PCI_Classification"
OPERATOR_NAME: Final = "Operator_Name"
RESULT_MACRO: Final = "macro_category"
RESULT_SUBMACRO: Final = "submacro_category"
MISSING: Final = "Missing"
APAC: Final = "APAC"
HO: Final = "HO"
#: Les entités comptables APAC portent ce préfixe (`PA868`, `PA275`…) ; celles du siège sont en `NX`.
APAC_ENTITY_PREFIX: Final = "PA"
PNL_LABEL: Final = "P&L"
BALANCE_SHEET_LABEL: Final = "BS & Off BS"
PNL_CODE: Final = "PL"
BALANCE_SHEET_CODE: Final = "CRS"
#: Suffixes des feuilles du classeur de périmètres : `<périmètre>_PNL` et `<périmètre>_CRS`.
PNL_SHEET: Final = "PNL"
BALANCE_SHEET_SHEET: Final = BALANCE_SHEET_CODE
CONTROLS_SHEET: Final = "Controls"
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
class PerimeterOutputsError(ValueError):
    """Les colonnes nécessaires au découpage par périmètre sont absentes."""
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
def perimeter_sheets(tables: PerimeterTables) -> list[tuple[str, pd.DataFrame]]:
    """Feuilles du classeur, dans l'ordre : `APAC_PNL`, `HO_PNL`, `APAC_CRS`, `HO_CRS`, puis `Controls`.

    Même règle que la distribution CC&C (`_is_pnl`) : `PCI_Classification` = `PnL` va en PNL, toute autre
    valeur en CRS (bilan et hors bilan). Une classification `Missing` ou vide suit donc en CRS : elle est
    comptée dans un avertissement, pour ne pas passer pour du bilan sans que personne le sache.
    Sans colonne `PCI_Classification`, la séparation est impossible : les feuilles `APAC` et `HO` sont
    écrites entières. Chaque écriture figure dans une feuille de périmètre et une seule.
    """
    locations = ((APAC, tables.apac), (HO, tables.ho))
    if any(PCI_CLASSIFICATION not in table.columns for _, table in locations):
        logger.warning("périmètres : colonne {} absente, feuilles {} et {} non séparées en PNL / CRS", PCI_CLASSIFICATION, APAC, HO)
        return [*locations, (CONTROLS_SHEET, tables.controls)]
    pnl, balance_sheet = [], []
    unclassified = 0
    for location, table in locations:
        is_pnl = table[PCI_CLASSIFICATION].map(_is_pnl).astype(bool)
        pnl.append((f"{location}_{PNL_SHEET}", table.loc[is_pnl]))
        balance_sheet.append((f"{location}_{BALANCE_SHEET_SHEET}", table.loc[~is_pnl]))
        unclassified += int(_text(table[PCI_CLASSIFICATION]).isin(["", MISSING]).sum())
    if unclassified:
        logger.warning(
            "périmètres : {} écriture(s) sans {} (vide ou {}) rangée(s) dans les feuilles {}",
            unclassified,
            PCI_CLASSIFICATION,
            MISSING,
            BALANCE_SHEET_SHEET,
        )
    return [*pnl, *balance_sheet, (CONTROLS_SHEET, tables.controls)]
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
    sheet = workbook.add_worksheet(name)
    header = workbook.add_format(_HEADER_FORMAT)
    sheet.set_column(0, max(len(data.columns) - 1, 0), _COLUMN_WIDTH)
    sheet.freeze_panes(1, 0)
    for column, label in enumerate(data.columns):
        sheet.write_string(0, column, str(label), header)
    for row, values in enumerate(data.itertuples(index=False), start=1):
        for column, value in enumerate(values):
            _write_cell(sheet, row, column, value)
    if len(data.columns):
        sheet.autofilter(0, 0, len(data), len(data.columns) - 1)
def _new_workbook(target: Path | BytesIO) -> xlsxwriter.Workbook:
    return xlsxwriter.Workbook(target, {"constant_memory": True, "strings_to_urls": False, "nan_inf_to_errors": True})
def write_perimeter_workbook(tables: PerimeterTables, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        workbook = _new_workbook(temporary)
        try:
            for name, table in perimeter_sheets(tables):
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
    """Écrit le classeur de périmètres, puis l'archive CC&C si les colonnes le permettent.

    Rend les chemins produits. La distribution exige `Operator_Name` et `PCI_Classification` :
    sans elles, elle est ignorée avec un avertissement et les périmètres sont tout de même écrits.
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
    if OPERATOR_NAME not in df.columns or PCI_CLASSIFICATION not in df.columns:
        logger.warning("distribution CC&C ignorée : {} et {} sont requises", OPERATOR_NAME, PCI_CLASSIFICATION)
        return outputs
    batches = operator_batches(to_categorize_table(tables))
    if not batches:
        logger.info("distribution CC&C : aucune écriture à catégoriser")
        return outputs
    archive = write_distribution_archive(batches, run_dir / output_name(control_id, DISTRIBUTION_STEP, timestamp, "zip"))
    outputs["cc_c_distribution_path"] = str(archive)
    logger.info("distribution CC&C : {} classeur(s) → {}", len(batches), archive.name)
    return outputs
