"""Le livrable Excel : trois feuilles, écrit à chaque exécution.

Il est aussi le « rapport xlsx » : il contient déjà toutes les lignes, il est produit
systématiquement, et il n'y a rien à templater. Un template .xlsx à plages nommées
n'a pas de sémantique pour une liste de longueur variable.

Note mémoire : xlsxwriter avec `constant_memory=True` écrit ligne par ligne sans
construire la représentation complète du classeur en RAM, contrairement à openpyxl
qui matérialise l'intégralité de l'arbre XML en mémoire avant l'écriture.
Conséquence : la feuille Donnees (>200k lignes) ne consomme qu'une fraction de la RAM
nécessaire avec openpyxl. Contrepartie : le formatage conditionnel et le
freeze_panes doivent être déclarés avant l'écriture des données.
"""
from pathlib import Path
from typing import Any
import pandas as pd
import xlsxwriter
from app import config_control as cc
from app.core.mem_debug import log_dataframe_mem, log_mem
from app.main_pipeline_control.step4_action.postprocess.excel_labels import excel_labels
from app.main_pipeline_control.step4_action.postprocess.xlsx_fast_rows import write_data_rows
# — Couleurs (ARGB sans #) ──────────────────────────────────────────────────
_KO_BG = "#F4CCCC"
_PENDING_BG = "#FDE9CE"
_HEADER_BG = "#581D74"
_HEADER_FG = "#FFFFFF"
# Largeur par défaut des colonnes (caractères) — fixe, sans scan du contenu
_DEFAULT_COL_WIDTH = 18
_MIN_COL_WIDTH = 12
_MAX_COL_WIDTH = 38
# Colonnes de texte long : retour à la ligne et largeur fixe.
_WRAPPED_COLUMNS = frozenset({"categorization_rationale", "categorization_confidence_detail"})
_WRAPPED_COL_WIDTH = 60
# Rapprochement des volumes (catégorisation) : colonnes lues dans le DataFrame.
_SOURCE_COLUMN = "categorization_source"
_AMOUNT_COLUMN = "Net_Amount_Base_Ccy"
_KNOWN_SOURCES = ("Q1", "RULE", "ML", "AI_FALLBACK", "AI_UNRESOLVED", "PREEXISTING", "UNMATCHED")
def _order_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Place l'identité technique en tête."""
    head = [c for c in cc.TECHNICAL_IDENTITY_COLUMNS if c in df.columns]
    if cc.COL_SOURCE_ROWS in df.columns:
        head.append(cc.COL_SOURCE_ROWS)
    rest = [c for c in df.columns if c not in head]
    return df[head + rest]
def _categorization_export(df: pd.DataFrame) -> pd.DataFrame:
    """Project only the Excel data sheet; keep internal contracts and raw inputs."""
    renames = {
        "macro_category": "final_macro",
        "submacro_category": "final_sub_macro",
        "categorization_source": "source",
        "preexisting_macro_category": "preexisting_macro",
        "preexisting_submacro_category": "preexisting_sub_macro",
    }
    data = df.drop(
        columns=[
            "computed_macro_category",
            "computed_submacro_category",
            "workflow_macro_category",
            "workflow_submacro_category",
            "workflow_source",
        ],
        errors="ignore",
    )
    # Reserve output names without overwriting an input column with the same name.
    collisions = {}
    occupied = set(data.columns) | set(renames.values())
    for internal, exported in renames.items():
        if internal not in data.columns or exported not in data.columns:
            continue
        candidate = f"{exported}_input"
        suffix = 2
        while candidate in occupied:
            candidate = f"{exported}_input_{suffix}"
            suffix += 1
        collisions[exported] = candidate
        occupied.add(candidate)
    return data.rename(columns=collisions).rename(columns=renames)
def _reconciliation_rows(df: pd.DataFrame, fdi_stats: dict[str, Any]) -> list[dict[str, Any]]:
    """Lignes et montants par source de catégorisation, avec écarts de rapprochement.

    Les montants d'entrée sont des chaînes : conversion tolérante, les valeurs vides
    comptent pour 0 et les valeurs non numériques sont dénombrées à part. Une source
    inattendue est listée à part. Les écarts comparent le classeur à des références
    produites en amont par le moteur (``total_rows``, ``not_fdi_rows``, ``blank_rows``,
    ``amount_total``) ; une référence absente supprime la ligne d'écart correspondante.
    """
    sources = df[_SOURCE_COLUMN].fillna("").astype(str)
    has_amounts = _AMOUNT_COLUMN in df.columns
    raw_amounts = df[_AMOUNT_COLUMN] if has_amounts else pd.Series(index=df.index, dtype=float)
    amounts = pd.to_numeric(raw_amounts, errors="coerce")
    non_blank = raw_amounts.notna() & (raw_amounts.astype(str).str.strip() != "")
    non_numeric = int((non_blank & amounts.isna()).sum())
    amounts = amounts.fillna(0.0)
    rows: list[dict[str, Any]] = [
        {"Indicateur": "Lignes sans clé (exclues)", "Valeur": fdi_stats.get("blank_rows", 0)},
        {"Indicateur": "Lignes traitées", "Valeur": len(df)},
    ]
    for name in [*_KNOWN_SOURCES, *sorted(set(sources) - set(_KNOWN_SOURCES))]:
        mask = sources == name
        rows.append({"Indicateur": f"Source « {name} » : lignes", "Valeur": int(mask.sum())})
        if has_amounts:
            rows.append({"Indicateur": f"Source « {name} » : montant", "Valeur": round(float(amounts[mask].sum()), 2)})
    total_rows = fdi_stats.get("total_rows")
    not_fdi_rows = fdi_stats.get("not_fdi_rows")
    blank_rows = fdi_stats.get("blank_rows")
    if isinstance(total_rows, int) and isinstance(not_fdi_rows, int) and isinstance(blank_rows, int):
        rows.append({"Indicateur": "Écart de rapprochement (lignes)", "Valeur": total_rows - not_fdi_rows - blank_rows - len(df)})
    if has_amounts:
        rows.append({"Indicateur": "Montants non numériques", "Valeur": non_numeric})
        reference = fdi_stats.get("amount_total")
        if isinstance(reference, int | float):
            rows.append({"Indicateur": "Écart de rapprochement (montant)", "Valeur": round(float(amounts.sum()) - float(reference), 2)})
    return rows
def _summary_sheet(
    counts: dict[str, int],
    n_new_ko: int,
    context: dict[str, Any],
    fdi_stats: dict[str, Any] | None = None,
    df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Effectifs par statut — personnalisés compris — et identité de l'exécution.

    ``df`` active le rapprochement par source de catégorisation lorsqu'il porte la colonne
    ``categorization_source`` ; sinon la feuille garde sa forme historique.
    """
    rows: list[dict[str, Any]] = [
        {"Indicateur": "Contrôle", "Valeur": context.get("control_id", "")},
        {"Indicateur": "Version", "Valeur": context.get("control_version", "")},
        {"Indicateur": "Exécution", "Valeur": context.get("run_id", "")},
        {"Indicateur": "Horodatage (UTC)", "Valeur": context.get("run_timestamp", "")},
    ]
    if fdi_stats:
        rows += [
            {"Indicateur": "Lignes OD chargées (total)", "Valeur": fdi_stats.get("total_rows", "")},
            {"Indicateur": "dont FDI (soumis aux règles)", "Valeur": fdi_stats.get("fdi_rows", "")},
            {"Indicateur": "dont Non-FDI (exclus)", "Valeur": fdi_stats.get("not_fdi_rows", "")},
        ]
        if df is not None and _SOURCE_COLUMN in df.columns:
            rows += _reconciliation_rows(df, fdi_stats)
    rows.append({"Indicateur": "Lignes contrôlées", "Valeur": sum(counts.values())})
    rows += [{"Indicateur": f"Statut « {s} »", "Valeur": n} for s, n in counts.items()]
    rows.append({"Indicateur": "dont « ko » nouveaux", "Valeur": n_new_ko})
    for name, sha in (context.get("sources_sha") or {}).items():
        rows.append({"Indicateur": f"sha256 source « {name} »", "Valeur": sha})
    return pd.DataFrame(rows)
def _rules_sheet(rules: list[dict[str, Any]]) -> pd.DataFrame:
    """Les règles appliquées, en clair, dans leur ordre de priorité."""
    if not rules:
        return pd.DataFrame([{"Ordre": 1, "Règle": "(aucune)", "Statut": "", "Conditions": ""}])
    rows = []
    for position, rule in enumerate(rules, start=1):
        mode = next((m for m in ("any_of", "all_of", "none_of") if rule.get(m)), "")
        conditions = "  |  ".join(
            f"{c['column']} {c['op']}"
            + (f" {c['other_column']}" if c.get("other_column") else "")
            + (f" {c['value']!r}" if c.get("value") is not None else "")
            for c in (rule.get(mode) or [])
        )
        rows.append(
            {
                "Ordre": position,
                "Règle": rule["name"],
                "Statut": rule["status"],
                "Composition": mode,
                "Conditions": conditions,
            }
        )
    return pd.DataFrame(rows)
def _write_donnees_sheet(
    workbook: xlsxwriter.Workbook,
    data: pd.DataFrame,
    status_col_index: int | None,
) -> None:
    """Écrit la feuille Donnees ligne par ligne (constant_memory).

    Le formatage conditionnel et le freeze_panes sont déclarés avant l'écriture
    des données car xlsxwriter en mode constant_memory ne permet pas de revenir
    en arrière.
    """
    data = excel_labels(data)  # « hors bilan » : une seule écriture dans le classeur
    sheet = workbook.add_worksheet("Donnees")
    row_count, col_count = data.shape
    # — Formats ─────────────────────────────────────────────────────────────
    header_fmt = workbook.add_format(
        {
            "bold": True,
            "font_color": _HEADER_FG,
            "bg_color": _HEADER_BG,
            "align": "center",
            "valign": "vcenter",
            "text_wrap": True,
        }
    )
    ko_fmt = workbook.add_format({"bg_color": _KO_BG})
    pending_fmt = workbook.add_format({"bg_color": _PENDING_BG})
    rationale_fmt = workbook.add_format({"text_wrap": True})
    body_formats = [rationale_fmt if col in _WRAPPED_COLUMNS else None for col in data.columns]
    # — Largeurs colonnes (fixe — pas de scan du contenu) ───────────────────
    for col_idx in range(col_count):
        col_name = str(data.columns[col_idx])
        width = _WRAPPED_COL_WIDTH if col_name in _WRAPPED_COLUMNS else max(_MIN_COL_WIDTH, min(_MAX_COL_WIDTH, len(col_name) + 4))
        sheet.set_column(col_idx, col_idx, width)
    # — Freeze panes et autofiltre ──────────────────────────────────────────
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, row_count, col_count - 1)
    # — Formatage conditionnel sur la colonne statut ────────────────────────
    if status_col_index is not None:
        col_letter_start = xlsxwriter.utility.xl_col_to_name(status_col_index)
        range_str = f"{col_letter_start}2:{col_letter_start}{row_count + 1}"
        sheet.conditional_format(
            range_str,
            {
                "type": "cell",
                "criteria": "==",
                "value": f'"{cc.STATUS_KO}"',
                "format": ko_fmt,
            },
        )
        sheet.conditional_format(
            range_str,
            {
                "type": "cell",
                "criteria": "==",
                "value": f'"{cc.STATUS_PENDING}"',
                "format": pending_fmt,
            },
        )
    # — En-têtes ────────────────────────────────────────────────────────────
    for col_idx, col_name in enumerate(data.columns):
        sheet.write(0, col_idx, str(col_name), header_fmt)
    # — Données : même fichier, écrit colonne par colonne ; sinon ligne par ligne ─
    if write_data_rows(sheet, data, semantics="generic", formats=body_formats):
        return
    for row_idx, row in enumerate(data.itertuples(index=False), start=1):
        for col_idx, value in enumerate(row):
            # xlsxwriter gère nativement int, float, str, bool, None
            if value is None or pd.isna(value):  # NaN, NAType, None
                sheet.write_blank(row_idx, col_idx, None, body_formats[col_idx])
            else:
                sheet.write(row_idx, col_idx, value, body_formats[col_idx])
def _write_simple_sheet(workbook: xlsxwriter.Workbook, df: pd.DataFrame, sheet_name: str) -> None:
    """Écrit un petit DataFrame (Synthese, Regles) sans formatage complexe."""
    sheet = workbook.add_worksheet(sheet_name)
    header_fmt = workbook.add_format({"bold": True})
    for col_idx, col_name in enumerate(df.columns):
        sheet.write(0, col_idx, str(col_name), header_fmt)
    for row_idx, row in enumerate(df.itertuples(index=False), start=1):
        for col_idx, value in enumerate(row):
            if value is None or pd.isna(value):
                sheet.write_blank(row_idx, col_idx, None)
            else:
                sheet.write(row_idx, col_idx, value)
def write_excel(
    df: pd.DataFrame,
    path: Path,
    *,
    counts: dict[str, int],
    n_new_ko: int,
    rules: list[dict[str, Any]],
    context: dict[str, Any],
    fdi_stats: dict[str, Any] | None = None,
) -> Path:
    """Écrit le classeur de restitution et renvoie son chemin."""
    log_mem("write_excel:DÉBUT")
    log_dataframe_mem("write_excel:df_input", df)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _order_columns(_categorization_export(df) if context.get("control_id") == "manual_entries_categorization" else df)
    log_dataframe_mem("write_excel:data_ordered", data)
    log_mem("write_excel:après_order_columns")
    # Index de la colonne statut pour le formatage conditionnel
    status_col_index: int | None = None
    if cc.COL_CONTROL_STATUS in data.columns:
        loc = data.columns.get_loc(cc.COL_CONTROL_STATUS)
        if isinstance(loc, int):
            status_col_index = loc
    log_mem("write_excel:avant_Workbook")
    workbook = xlsxwriter.Workbook(str(path), {"constant_memory": True, "strings_to_urls": False})
    try:
        log_mem("write_excel:avant_donnees_sheet")
        _write_donnees_sheet(workbook, data, status_col_index)
        log_mem("write_excel:après_donnees_sheet")
        summary_df = _summary_sheet(counts, n_new_ko, context, fdi_stats=fdi_stats, df=df)
        _write_simple_sheet(workbook, summary_df, "Synthese")
        log_mem("write_excel:après_synthese_sheet")
        rules_df = _rules_sheet(rules)
        _write_simple_sheet(workbook, rules_df, "Regles")
        log_mem("write_excel:après_regles_sheet")
    finally:
        workbook.close()
    log_mem("write_excel:après_Workbook_close")
    return path
