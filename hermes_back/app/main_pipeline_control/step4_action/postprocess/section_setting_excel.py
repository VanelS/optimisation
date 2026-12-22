"""Livrable Excel métier pour le contrôle Section Setting (SEC-C02/C03).

Produit un classeur multi-onglets conforme au format attendu par FDI-DATR :

    Control_Service               — anomalies de service (toutes les sections + colonnes de check)
    Control_Manager               — anomalies de managers (FDI + non-FDI)
    Control_FinancingTick_Service — anomalies de financing tick
    Control_SectionBooksCoherency — anomalies de cohérence section/sous-section
    Reporting_Service             — synthèse : nombre de sections par service, évolution
    Service_Stats                 — ventilation détaillée par service / entité / domaine

Ce fichier est appelé par le nœud 4 (action) quand le contrôle est `section_setting`.

Le constructeur public ``build_section_setting_views`` expose les dix jeux de données
sous forme structurée pour que l'API puisse servir exactement les mêmes vues que
le classeur Excel, sans duplication de logique.
"""
from __future__ import annotations
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
import pandas as pd
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.main_pipeline_control.step4_action.postprocess.excel_text_cells import keep_texts_as_texts
# ═══════════════════════════════════════════════════════════════════════════
# Styles
# ═══════════════════════════════════════════════════════════════════════════
HEADER_FONT = Font(bold=True, color="FFFFFFFF", size=10)
HEADER_FILL = PatternFill(start_color="FF2F5496", end_color="FF2F5496", fill_type="solid")
KO_FILL = PatternFill(start_color="FFF4CCCC", end_color="FFF4CCCC", fill_type="solid")
OK_FILL = PatternFill(start_color="FFC6EFCE", end_color="FFC6EFCE", fill_type="solid")
WARN_FILL = PatternFill(start_color="FFFDE9CE", end_color="FFFDE9CE", fill_type="solid")
PENDING_FILL = PatternFill(start_color="FFFFF3CD", end_color="FFFFF3CD", fill_type="solid")
TITLE_FONT = Font(bold=True, size=14, color="FF2F5496")
SUBTITLE_FONT = Font(bold=True, size=11, color="FF595959")
def _format_sheet(ws, df: pd.DataFrame, *, freeze: str = "A2") -> None:
    """Applique les styles métier : header coloré, filtres, largeurs auto, freeze."""
    if df.empty:
        return
    row_count, col_count = df.shape
    for col_idx in range(1, col_count + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        # Largeur auto (plafonnée)
        max_len = max(
            len(str(cell.value or "")),
            df.iloc[:, col_idx - 1].astype(str).str.len().max() if len(df) > 0 else 0,
        )
        letter = get_column_letter(col_idx)
        ws.column_dimensions[letter].width = min(40, max(10, int(max_len) + 2))
    ws.freeze_panes = freeze
    ws.auto_filter.ref = f"A1:{get_column_letter(col_count)}{row_count + 1}"
def _add_conditional_formatting(ws, df: pd.DataFrame, col_name: str) -> None:
    """Mise en forme conditionnelle True/False/PENDING sur une colonne."""
    if col_name not in df.columns or len(df) == 0:
        return
    col_idx = df.columns.get_loc(col_name) + 1
    letter = get_column_letter(col_idx)
    n = len(df) + 1
    range_str = f"{letter}2:{letter}{n}"
    rule_false = CellIsRule(operator="equal", formula=['"False"'], fill=KO_FILL)
    rule_true = CellIsRule(operator="equal", formula=['"True"'], fill=OK_FILL)
    ws.conditional_formatting.add(range_str, rule_false)
    ws.conditional_formatting.add(range_str, rule_true)
def _add_status_conditional_formatting(ws, df: pd.DataFrame, col_name: str) -> None:
    """Mise en forme conditionnelle OK/KO/PENDING sur une colonne de statut."""
    if col_name not in df.columns or len(df) == 0:
        return
    col_idx = df.columns.get_loc(col_name) + 1
    letter = get_column_letter(col_idx)
    n = len(df) + 1
    range_str = f"{letter}2:{letter}{n}"
    rule_ko = CellIsRule(operator="equal", formula=['"KO"'], fill=KO_FILL)
    rule_ok = CellIsRule(operator="equal", formula=['"OK"'], fill=OK_FILL)
    rule_pending = CellIsRule(operator="equal", formula=['"PENDING"'], fill=PENDING_FILL)
    ws.conditional_formatting.add(range_str, rule_ko)
    ws.conditional_formatting.add(range_str, rule_ok)
    ws.conditional_formatting.add(range_str, rule_pending)
# ═══════════════════════════════════════════════════════════════════════════
# Colonnes de sortie (mapping transformation → format EasyMorph)
# ═══════════════════════════════════════════════════════════════════════════
# Colonnes eMatch brutes à conserver dans tous les onglets
_EMATCH_BASE_COLS = [
    "Reference source",
    "Section",
    "Sub-section",
    "Section label",
    "Section type",
    "Service",
    "Operationnal responsibility",
    "Unit manager",
    "Section manager",
    "Financing",
    "Financing business",
    "Business unit 3",
    "Business unit 4",
    "Bu 5 - domain",
    "Bu 6 - perimeter",
    "Bu 7 - sub-perimeter",
    "Accounting entity",
    "Area",
    "Entity",
    "Localization",
    "Book localization",
    "Accounting closing",
    "Published madonne",
    "Domain name",
    "Perimeter name",
    "Sub-perimeter name",
    "Desactivated",
    "Comment",
]
# Les utilisateurs de l'ancien écran cherchent encore `cs_check_service_entity` : chaque vue
# garde, pour ses colonnes renommées, le nom technique d'origine (colonne du parquet).
_SOURCES_ATTR = "sources"
def _with_sources(df: pd.DataFrame, sources: dict[str, str]) -> pd.DataFrame:
    """Attache à la vue ``{nom affiché: ancienne colonne technique}`` (colonnes renommées seulement)."""
    df.attrs[_SOURCES_ATTR] = {name: col for name, col in sources.items() if name in df.columns and name != col}
    return df
def _safe_col(df: pd.DataFrame, col: str) -> pd.Series:
    """Retourne la colonne si elle existe, sinon une série vide."""
    if col in df.columns:
        return df[col]
    return pd.Series("", index=df.index, dtype=str)
def _is_not_ok(series: pd.Series) -> pd.Series:
    """Filtre compatible avec les booléens nullables (dtype='boolean').

    Retourne True pour les lignes KO (False) et PENDING (pd.NA).
    Ne pas utiliser `~series.astype(bool)` car pd.NA lève une erreur
    ou produit un comportement indéfini avec les nullable booleans.
    """
    if hasattr(series, "dtype") and str(series.dtype) == "boolean":
        # Nullable boolean: True → exclude, False/pd.NA → include
        return ~series.fillna(False).astype(bool)
    # Classic bool fallback
    return ~series.astype(bool)
def _has_section_status(processed: pd.DataFrame) -> bool:
    """Vérifie si le DataFrame contient les colonnes tri-état (nouveau run)."""
    return "section_status" in processed.columns
def _status_col_or_fallback(processed: pd.DataFrame, status_col: str, ok_col: str) -> pd.Series:
    """Retourne la colonne de statut si présente, sinon reconstruit OK/KO depuis le booléen."""
    if status_col in processed.columns:
        return processed[status_col]
    # Old run: reconstruct from boolean (no PENDING)
    if ok_col in processed.columns:
        return processed[ok_col].apply(lambda v: "OK" if v else "KO")
    return pd.Series("OK", index=processed.index)
def _build_ematch_base(processed: pd.DataFrame, perimeters: pd.DataFrame) -> pd.DataFrame:
    """Reconstruit les colonnes eMatch brutes à partir des données originales.

    On fait un join section_code → Section dans perimeters (au niveau section=sub-section)
    pour récupérer toutes les colonnes eMatch originales.
    """
    # Filtre au niveau section dans perimeters
    sections = perimeters[perimeters["Section"] == perimeters["Sub-section"]].copy()
    sections = sections.drop_duplicates(subset=["Section"], keep="first")
    # Joindre les résultats du contrôle avec les données originales
    merged = processed.merge(
        sections[_EMATCH_BASE_COLS].rename(columns={"Section": "_merge_section"}),
        left_on="section_code",
        right_on=sections["Section"],
        how="left",
        suffixes=("_ctrl", "_raw"),
    )
    # Prendre les colonnes eMatch originales
    result = pd.DataFrame()
    for col in _EMATCH_BASE_COLS:
        if col + "_raw" in merged.columns:
            result[col] = merged[col + "_raw"]
        elif col in merged.columns:
            result[col] = merged[col]
        else:
            result[col] = ""
    return result, merged
# ═══════════════════════════════════════════════════════════════════════════
# Onglets de contrôle
# ═══════════════════════════════════════════════════════════════════════════
def _build_analysis_base(processed: pd.DataFrame) -> pd.DataFrame:
    """Onglet Analysis Base (Ticket 2) — toutes les sections, colonnes minimales + dérivées."""
    cols = [
        "section_code",
        "section_status",
        "section_label",
        "section_type",
        "service_actual",
        "service_expected",
        "unit_mgr_actual",
        "unit_mgr_expected",
        "section_mgr_actual",
        "section_mgr_expected",
        "bu3",
        "bu5",
        "bu7",
        "accounting_entity",
        "area",
        "operational_responsibility",
        "financing",
        "financing_business",
        "desactivated",
        "followed_madonne",
        "comment_actual",
    ]
    available = [c for c in cols if c in processed.columns]
    df = processed[available].copy()
    rename_map = {
        "section_code": "Section",
        "section_status": "Statut",
        "section_label": "Section label",
        "section_type": "Section type",
        "service_actual": "Service",
        "service_expected": "Service_attendu",
        "unit_mgr_actual": "Unit manager",
        "unit_mgr_expected": "UnitMgr_attendu",
        "section_mgr_actual": "Section manager",
        "section_mgr_expected": "SecMgr_attendu",
        "bu3": "Business unit 3",
        "bu5": "Bu 5 - domain",
        "bu7": "Bu 7 - sub-perimeter",
        "accounting_entity": "Accounting entity",
        "area": "Area",
        "operational_responsibility": "Operationnal responsibility",
        "financing": "Financing",
        "financing_business": "Financing business",
        "desactivated": "Desactivated",
        "followed_madonne": "Followed madonne",
        "comment_actual": "Comment",
    }
    df = df.rename(columns=rename_map)
    return _with_sources(df, {name: col for col, name in rename_map.items()})
def _build_anomalies_service(processed: pd.DataFrame) -> pd.DataFrame:
    """Onglet Anomalies_Service (Ticket 5) — anomalies de service (KO + PENDING)."""
    mask = _is_not_ok(processed["ctrl_service_ok"])
    anomalies = processed[mask].copy()
    cols = [
        "section_code",
        "section_label",
        "service_actual",
        "service_expected",
        "service_expected_comment",
        "accounting_entity",
        "area",
        "bu3",
        "desactivated",
        "section_type",
    ]
    available = [c for c in cols if c in anomalies.columns]
    df = anomalies[available].copy()
    df = df.rename(
        columns={
            "section_code": "Section",
            "section_label": "Section label",
            "service_actual": "Service actuel",
            "service_expected": "Service attendu",
            "service_expected_comment": "Raison",
            "accounting_entity": "Accounting entity",
            "area": "Area",
            "bu3": "Business unit 3",
            "desactivated": "Desactivated",
            "section_type": "Section type",
        }
    )
    return _with_sources(df, dict(zip(df.columns, available, strict=True)))
def _build_anomalies_unit_mgr(processed: pd.DataFrame) -> pd.DataFrame:
    """Onglet Anomalies_UnitMgr (Ticket 3) — anomalies Unit Manager (KO + PENDING)."""
    mask = _is_not_ok(processed["ctrl_unit_mgr_ok"])
    if "ctrl_unit_mgr_authorized_ok" in processed.columns:
        mask = mask | _is_not_ok(processed["ctrl_unit_mgr_authorized_ok"])
    anomalies = processed[mask].copy()
    cols = [
        "section_code",
        "section_label",
        "service_actual",
        "unit_mgr_actual",
        "unit_mgr_expected",
        "accounting_entity",
        "area",
        "ctrl_unit_mgr_ok",
        "ctrl_unit_mgr_detail",
        "ctrl_unit_mgr_authorized_ok",
        "ctrl_unit_mgr_authorized_detail",
    ]
    available = [c for c in cols if c in anomalies.columns]
    df = anomalies[available].copy()
    df = df.rename(
        columns={
            "section_code": "Section",
            "section_label": "Section label",
            "service_actual": "Service",
            "unit_mgr_actual": "Unit Manager actuel",
            "unit_mgr_expected": "UnitMgr_attendu",
            "accounting_entity": "Accounting entity",
            "area": "Area",
            "ctrl_unit_mgr_ok": "Check_FDI",
            "ctrl_unit_mgr_detail": "Detail_FDI",
            "ctrl_unit_mgr_authorized_ok": "Check_Liste_Autorisée",
            "ctrl_unit_mgr_authorized_detail": "Detail_Liste_Autorisée",
        }
    )
    return _with_sources(df, dict(zip(df.columns, available, strict=True)))
def _build_anomalies_sec_mgr(processed: pd.DataFrame) -> pd.DataFrame:
    """Onglet Anomalies_SecMgr (Ticket 4) — anomalies Section Manager (KO + PENDING)."""
    mask = _is_not_ok(processed["ctrl_section_mgr_ok"])
    anomalies = processed[mask].copy()
    cols = [
        "section_code",
        "section_label",
        "service_actual",
        "section_mgr_actual",
        "section_mgr_expected",
        "accounting_entity",
        "area",
        "ctrl_section_mgr_ok",
        "ctrl_section_mgr_detail",
    ]
    available = [c for c in cols if c in anomalies.columns]
    df = anomalies[available].copy()
    df = df.rename(
        columns={
            "section_code": "Section",
            "section_label": "Section label",
            "service_actual": "Service",
            "section_mgr_actual": "Section Manager actuel",
            "section_mgr_expected": "SecMgr_attendu",
            "accounting_entity": "Accounting entity",
            "area": "Area",
            "ctrl_section_mgr_ok": "Check_FDI",
            "ctrl_section_mgr_detail": "Anomalie",
        }
    )
    return _with_sources(df, dict(zip(df.columns, available, strict=True)))
def _build_control_service(processed: pd.DataFrame) -> pd.DataFrame:
    """Construit l'onglet Control_Service avec toutes les sections.

    Aligne exactement les 80 colonnes de la référence métier TowerControl_SectionParam.xlsx
    (feuille Control_Service) et de la logique EasyMorph (Section_Setting_Controls.morph).
    Comprend deux grands blocs fonctionnels :
      1. Attributs de référence, Périmètre & Données de base (25 colonnes)
      2. Contrôles, Synthèse globale & Sous-contrôles unitaires (55 colonnes)
    """
    col_mapping = [
        # Bloc 1 : Attributs de référence, Périmètre & Données de base (25 colonnes)
        ("Section", "section_code"),
        ("Section type", "section_type"),
        ("Service", "service_actual"),
        ("Operationnal responsibility", "operational_responsibility"),
        ("Unit manager", "unit_mgr_actual"),
        ("Section manager", "section_mgr_actual"),
        ("Financing", "financing"),
        ("Financing business", "financing_business"),
        ("Bu 5 - domain", "bu5"),
        ("Bu 6 - perimeter", "bu6"),
        ("Bu 7 - sub-perimeter", "bu7"),
        ("Accounting entity", "accounting_entity"),
        ("Area", "area"),
        ("Business unit 2 name", "business_unit_2_name"),
        ("Business unit 3 name", "business_unit_3_name"),
        ("Business unit 4 name", "business_unit_4_name"),
        ("Bu5 - domain name", "bu5_domain_name"),
        ("Bu6 - perimeter name", "bu6_perimeter_name"),
        ("Bu7 - sub-perimeter name", "bu7_sub_perimeter_name"),
        ("Section label", "section_label"),
        ("Reference source", "reference_source"),
        ("Desactivated", "desactivated"),
        ("Comment", "comment_actual"),
        ("Unit Manager_LowerLetter", "unit_mgr_lower"),
        ("Section Manager_LowerLetter", "sec_mgr_lower"),
        # Bloc 2 : Contrôles & Sous-contrôles (55 colonnes)
        # Sous-contrôle 1 : Règle Entité
        ("Entity_Followed", "cs_entity_followed"),
        ("Theorical_Comment_EntityRule", "cs_theorical_comment_entity"),
        ("Theorical_Service_EntityRule", "cs_theorical_service_entity"),
        ("Theorical_Mode_EntityRule", "cs_theorical_mode_entity"),
        ("Check_Service_EntityRule", "cs_check_service_entity"),
        ("Check_Comment_EntityRule", "cs_check_comment_entity"),
        ("Problem_Description_EntityRule", "cs_problem_desc_entity"),
        # Synthèse globale
        ("Theorical_Comment_Global", "cs_theorical_comment_global"),
        ("Theorical_Service_Global", "cs_theorical_service_global"),
        ("Check_Service_Global", "cs_check_service_global"),
        ("Check_Comment_Global", "cs_check_comment_global"),
        ("Problem_Description_Global", "cs_problem_desc_global"),
        # Sous-contrôle 2 : Règle Type de Section & Source
        ("SectionType_ReferenceSource_Eligible", "cs_section_type_eligible"),
        ("Theorical_Service_SectionTypeRule", "cs_theorical_service_section_type"),
        ("Theorical_Comment_SectionTypeRule", "cs_theorical_comment_section_type"),
        ("Theorical_Mode_SectionTypeRule", "cs_theorical_mode_section_type"),
        ("Check_Service_SectionTypeRule", "cs_check_service_section_type"),
        ("Check_Comment_SectionTypeRule", "cs_check_comment_section_type"),
        ("Problem_Description_SectionTypeRule", "cs_problem_desc_section_type"),
        # Sous-contrôle 3 : Règle Section Désactivée
        ("Theorical_Service_SectionDesactivatedRule", "cs_theorical_service_desact"),
        ("Theorical_Comment_SectionDesactivatedRule", "cs_theorical_comment_desact"),
        ("Theorical_Mode_SectionDesactivatedRule", "cs_theorical_mode_desact"),
        ("Check_Service_SectionDesactivatedRule", "cs_check_service_desact"),
        ("Check_Comment_SectionDesactivatedRule", "cs_check_comment_desact"),
        ("Problem_Description_SectionDesactivatedRule", "cs_problem_desc_desact"),
        # Sous-contrôle 4 : Règle Défaut Section Code
        ("Theorical_Service_SectionDefaultRule", "cs_theorical_service_sec_def"),
        ("Theorical_Comment_SectionDefaultRule", "cs_theorical_comment_sec_def"),
        ("Theorical_Mode_SectionDefaultRule", "cs_theorical_mode_sec_def"),
        ("Check_Service_SectionDefaultRule", "cs_check_service_sec_def"),
        ("Check_Comment_SectionDefaultRule", "cs_check_comment_sec_def"),
        ("Problem_Description_SectionDefaultRule", "cs_problem_desc_sec_def"),
        # Sous-contrôle 5 : Règle Défaut Section Label
        ("Theorical_Service_SectionLabelDefaultRule", "cs_theorical_service_sec_lbl_def"),
        ("Theorical_Comment_SectionLabelDefaultRule", "cs_theorical_comment_sec_lbl_def"),
        ("Theorical_Mode_SectionLabelDefaultRule", "cs_theorical_mode_sec_lbl_def"),
        ("Check_Service_SectionLabelDefaultRule", "cs_check_service_sec_lbl_def"),
        ("Check_Comment_SectionLabelDefaultRule", "cs_check_comment_sec_lbl_def"),
        ("Problem_Description_SectionLabelDefaultRule", "cs_problem_desc_sec_lbl_def"),
        # Sous-contrôle 6 : Règle Défaut BU 5
        ("Theorical_Service_BU5DefaultRule", "cs_theorical_service_bu5_def"),
        ("Theorical_Comment_BU5DefaultRule", "cs_theorical_comment_bu5_def"),
        ("Theorical_Mode_BU5DefaultRule", "cs_theorical_mode_bu5_def"),
        ("Check_Service_BU5DefaultRule", "cs_check_service_bu5_def"),
        ("Check_Comment_BU5DefaultRule", "cs_check_comment_bu5_def"),
        ("Problem_Description_BU5DefaultRule", "cs_problem_desc_bu5_def"),
        # Sous-contrôle 7 : Règle Défaut BU 3
        ("Theorical_Service_BU3DefaultRule", "cs_theorical_service_bu3_def"),
        ("Theorical_Comment_BU3DefaultRule", "cs_theorical_comment_bu3_def"),
        ("Theorical_Mode_BU3DefaultRule", "cs_theorical_mode_bu3_def"),
        ("Check_Service_BU3DefaultRule", "cs_check_service_bu3_def"),
        ("Check_Comment_BU3DefaultRule", "cs_check_comment_bu3_def"),
        ("Problem_Description_BU3DefaultRule", "cs_problem_desc_bu3_def"),
        # Sous-contrôle 8 : Règle Défaut BU 2
        ("Theorical_Service_BU2DefaultRule", "cs_theorical_service_bu2_def"),
        ("Theorical_Comment_BU2DefaultRule", "cs_theorical_comment_bu2_def"),
        ("Theorical_Mode_BU2DefaultRule", "cs_theorical_mode_bu2_def"),
        ("Check_Service_BU2DefaultRule", "cs_check_service_bu2_def"),
        ("Check_Comment_BU2DefaultRule", "cs_check_comment_bu2_def"),
        ("Problem_Description_BU2DefaultRule", "cs_problem_desc_bu2_def"),
    ]
    out_df = pd.DataFrame()
    n_rows = len(processed)
    # Boolean columns that require nullable boolean dtype
    bool_targets = {
        "Financing",
        "Desactivated",
        "Entity_Followed",
        "Check_Service_EntityRule",
        "Check_Comment_EntityRule",
        "Check_Service_Global",
        "Check_Comment_Global",
        "SectionType_ReferenceSource_Eligible",
        "Check_Service_SectionTypeRule",
        "Check_Comment_SectionTypeRule",
        "Check_Service_SectionDesactivatedRule",
        "Check_Comment_SectionDesactivatedRule",
        "Check_Service_SectionDefaultRule",
        "Check_Comment_SectionDefaultRule",
        "Check_Service_SectionLabelDefaultRule",
        "Check_Comment_SectionLabelDefaultRule",
        "Check_Service_BU5DefaultRule",
        "Check_Comment_BU5DefaultRule",
        "Check_Service_BU3DefaultRule",
        "Check_Comment_BU3DefaultRule",
        "Check_Service_BU2DefaultRule",
        "Check_Comment_BU2DefaultRule",
    }
    # Helper function to convert series to boolean array safely (handling 'Y'/'N', True/False, 1/0, etc.)
    def _to_bool_series(s):
        if s.dtype == "boolean" or s.dtype == bool:
            return pd.array(s.values, dtype="boolean")
        bool_list = []
        for val in s:
            if pd.isna(val) or val is None or val == "":
                bool_list.append(pd.NA)
            elif isinstance(val, bool):
                bool_list.append(val)
            elif str(val).strip().upper() in ("TRUE", "Y", "YES", "OUI", "1"):
                bool_list.append(True)
            elif str(val).strip().upper() in ("FALSE", "N", "NO", "NON", "0"):
                bool_list.append(False)
            else:
                bool_list.append(False)
        return pd.array(bool_list, dtype="boolean")
    # Rétrocompatibilité anciens runs (fallback sur les colonnes synthétiques si les colonnes cs_* sont absentes)
    for target_col, src_col in col_mapping:
        if src_col in processed.columns:
            series = processed[src_col]
            if target_col in bool_targets:
                out_df[target_col] = _to_bool_series(series)
            else:
                out_df[target_col] = series.values
        else:
            # Fallback gracieux pour anciens runs
            if target_col == "Check_Service_Global" and "ctrl_service_ok" in processed.columns:
                out_df[target_col] = _to_bool_series(processed["ctrl_service_ok"])
            elif target_col == "Theorical_Service_Global" and "service_expected" in processed.columns:
                out_df[target_col] = processed["service_expected"].values
            elif target_col == "Theorical_Comment_Global" and "service_expected_comment" in processed.columns:
                out_df[target_col] = processed["service_expected_comment"].values
            elif target_col == "Problem_Description_Global" and "ctrl_service_detail" in processed.columns:
                out_df[target_col] = processed["ctrl_service_detail"].values
            elif target_col == "Unit Manager_LowerLetter" and "unit_mgr_actual" in processed.columns:
                out_df[target_col] = (
                    processed["unit_mgr_actual"].apply(lambda x: str(x).lower().replace(",", "") if pd.notna(x) else "").values
                )
            elif target_col == "Section Manager_LowerLetter" and "section_mgr_actual" in processed.columns:
                out_df[target_col] = (
                    processed["section_mgr_actual"].apply(lambda x: str(x).lower().replace(",", "") if pd.notna(x) else "").values
                )
            elif target_col in bool_targets:
                # Default boolean value for missing checks
                default_bool = True if target_col.startswith("Check_") or target_col.endswith("_Eligible") else False
                out_df[target_col] = pd.array([default_bool] * n_rows, dtype="boolean")
            else:
                out_df[target_col] = [""] * n_rows
    return _with_sources(out_df, {name: col for name, col in col_mapping if col in processed.columns})
def _build_control_manager(processed: pd.DataFrame) -> pd.DataFrame:
    """Construit l'onglet Control_Manager — anomalies (KO + PENDING).

    Aligne les 45 colonnes exactes de la référence métier TowerControl_SectionParam.xlsx
    (feuille Control_Manager) organisées en 4 blocs fonctionnels prioritaires :
      1. Périmètres & Localisation détaillée (24 colonnes)
      2. Contrôles et sous-contrôles (8 colonnes)
      3. Financements (2 colonnes)
      4. Champs techniques & Références (11 colonnes)
    """
    # Filtrage : si la colonne dédiée ctrl_cm_global_ok existe, on filtre sur False / non-OK
    if "ctrl_cm_global_ok" in processed.columns:
        mask = _is_not_ok(processed["ctrl_cm_global_ok"])
    else:
        # Rétrocompatibilité anciens runs
        mask = (
            _is_not_ok(processed["ctrl_unit_mgr_ok"])
            | _is_not_ok(processed["ctrl_section_mgr_ok"])
            | _is_not_ok(processed["ctrl_mgr_hierarchy_ok"])
        )
    anomalies = processed[mask].copy()
    # Définition des 45 colonnes dans l'ordre fonctionnel
    # Bloc 1: Périmètres & Localisation détaillée (24 cols)
    # Bloc 2: Contrôles et sous-contrôles (8 cols)
    # Bloc 3: Financements (2 cols)
    # Bloc 4: Champs techniques & Références (11 cols)
    col_mapping = [
        # Bloc 1
        ("Section", "section_code"),
        ("Sub-section", "sub_section"),
        ("Section label", "section_label"),
        ("Section type", "section_type"),
        ("Service", "service_actual"),
        ("Operationnal responsibility", "operational_responsibility"),
        ("Unit manager", "unit_mgr_actual"),
        ("Section manager", "section_mgr_actual"),
        ("Accounting entity", "accounting_entity"),
        ("Area", "area"),
        ("Entity", "entity_code"),
        ("Localization", "localization"),
        ("Book localization", "book_localization"),
        ("Accounting closing", "accounting_closing"),
        ("Published madonne", "published_madonne"),
        ("Business unit 2 name", "business_unit_2_name"),
        ("Business unit 3 name", "business_unit_3_name"),
        ("Business unit 4 name", "business_unit_4_name"),
        ("Bu 5 - domain", "bu5"),
        ("Bu5 - domain name", "bu5_domain_name"),
        ("Bu 6 - perimeter", "bu6"),
        ("Bu6 - perimeter name", "bu6_perimeter_name"),
        ("Bu 7 - sub-perimeter", "bu7"),
        ("Bu7 - sub-perimeter name", "bu7_sub_perimeter_name"),
        # Bloc 2
        ("Check_UnitManager_IsFDI", "ctrl_cm_unit_mgr_fdi_ok"),
        ("Check_SectionManagerIsFDI", "ctrl_cm_sec_mgr_fdi_ok"),
        ("Check_UnitManagerCoherency_AccordingSectionManager", "ctrl_cm_hierarchy_ok"),
        ("Check_Operationnal_responsibility", "ctrl_cm_op_resp_ok"),
        ("Check_UnitManager", "ctrl_cm_non_fdi_unit_ok"),
        ("Check_SectionManager", "ctrl_cm_non_fdi_sec_ok"),
        ("Check_Global", "ctrl_cm_global_ok"),
        ("Problem_Description", "ctrl_cm_problem_desc"),
        # Bloc 3
        ("Financing", "financing"),
        ("Financing business", "financing_business"),
        # Bloc 4
        ("Reference source", "reference_source"),
        ("Desactivated", "desactivated"),
        ("Comment", "comment_actual"),
        ("Unit Manager_LowerLetter", "unit_mgr_lower"),
        ("Section Manager_LowerLetter", "sec_mgr_lower"),
        ("Unit Manager - Status", "unit_mgr_status"),
        ("Section Manager - Status", "sec_mgr_status"),
        ("Section Manager - Code Pays", "sec_mgr_code_pays"),
        ("Section Manager - Code_UO", "sec_mgr_code_uo"),
        ("Section Manager - Manager Full Name", "sec_mgr_mgr_name"),
        ("Porto side - Manager Full Name", "porto_mgr_name"),
    ]
    out_df = pd.DataFrame()
    for target_col, src_col in col_mapping:
        if src_col in anomalies.columns:
            out_df[target_col] = anomalies[src_col].values
        else:
            # Fallbacks pour rétrocompatibilité
            if target_col == "Sub-section" and "section_code" in anomalies.columns:
                out_df[target_col] = anomalies["section_code"].values
            elif target_col == "Check_Global" and "ctrl_unit_mgr_ok" in anomalies.columns:
                out_df[target_col] = False
            elif target_col == "Problem_Description":
                parts_list = []
                for _, r in anomalies.iterrows():
                    parts = [
                        str(r.get(c, "")).strip()
                        for c in ["ctrl_unit_mgr_detail", "ctrl_section_mgr_detail", "ctrl_mgr_hierarchy_detail"]
                        if str(r.get(c, "")).strip()
                    ]
                    parts_list.append("|".join(parts) if parts else "")
                out_df[target_col] = parts_list
            elif target_col in (
                "Check_UnitManager_IsFDI",
                "Check_SectionManagerIsFDI",
                "Check_UnitManagerCoherency_AccordingSectionManager",
                "Check_Operationnal_responsibility",
                "Unit Manager - Status",
                "Section Manager - Status",
            ) or target_col in ("Check_UnitManager", "Check_SectionManager"):
                out_df[target_col] = None
            elif target_col in ("Published madonne", "Desactivated", "Financing"):
                out_df[target_col] = False
            else:
                out_df[target_col] = ""
    return _with_sources(out_df, {name: col for name, col in col_mapping if col in processed.columns})
def _build_control_financing(processed: pd.DataFrame) -> pd.DataFrame:
    """Construit l'onglet Control_FinancingTick_Service — anomalies (KO + PENDING).

    Aligne les 37 colonnes exactes de la référence métier TowerControl_SectionParam.xlsx
    (feuille Control_FinancingTick_Service).
    """
    mask = _is_not_ok(processed["ctrl_financing_ok"])
    anomalies = processed[mask].copy()
    col_mapping = [
        ("Section", "section_code"),
        ("Sub-section", "sub_section"),
        ("Section type", "section_type"),
        ("Service", "service_actual"),
        ("Operationnal responsibility", "operational_responsibility"),
        ("Unit manager", "unit_mgr_actual"),
        ("Section manager", "section_mgr_actual"),
        ("Financing", "financing"),
        ("Financing business", "financing_business"),
        ("Bu 5 - domain", "bu5"),
        ("Bu 6 - perimeter", "bu6"),
        ("Bu 7 - sub-perimeter", "bu7"),
        ("Accounting entity", "accounting_entity"),
        ("Area", "area"),
        ("Entity", "entity_code"),
        ("Localization", "localization"),
        ("Book localization", "book_localization"),
        ("Accounting closing", "accounting_closing"),
        ("Published madonne", "published_madonne"),
        ("Business unit 2 name", "business_unit_2_name"),
        ("Business unit 3 name", "business_unit_3_name"),
        ("Business unit 4 name", "business_unit_4_name"),
        ("Bu5 - domain name", "bu5_domain_name"),
        ("Bu6 - perimeter name", "bu6_perimeter_name"),
        ("Bu7 - sub-perimeter name", "bu7_sub_perimeter_name"),
        ("Section label", "section_label"),
        ("Reference source", "reference_source"),
        ("Desactivated", "desactivated"),
        ("Comment", "comment_actual"),
        ("Unit Manager_LowerLetter", "unit_mgr_lower"),
        ("Section Manager_LowerLetter", "sec_mgr_lower"),
        ("Financing Tick", "financing_tick_expected"),
        ("Check_Financing_Synthesis", "ctrl_fin_synthesis_ok"),
        ("Check_Service_Financing", "ctrl_fin_service_ok"),
        ("Check_FinancingTick_BU3", "ctrl_fin_bu3_ok"),
        ("Check_Global", "ctrl_financing_ok"),
        ("Problem_Description", "ctrl_financing_detail"),
    ]
    bool_targets = {
        "Financing",
        "Published madonne",
        "Desactivated",
        "Financing Tick",
        "Check_Financing_Synthesis",
        "Check_Service_Financing",
        "Check_FinancingTick_BU3",
        "Check_Global",
    }
    def _to_bool_series(s):
        if s.dtype == "boolean" or s.dtype == bool:
            return pd.array(s.values, dtype="boolean")
        bool_list = []
        for val in s:
            if pd.isna(val) or val is None or val == "":
                bool_list.append(pd.NA)
            elif isinstance(val, bool):
                bool_list.append(val)
            elif str(val).strip().upper() in ("TRUE", "Y", "YES", "OUI", "1"):
                bool_list.append(True)
            elif str(val).strip().upper() in ("FALSE", "N", "NO", "NON", "0"):
                bool_list.append(False)
            else:
                bool_list.append(False)
        return pd.array(bool_list, dtype="boolean")
    out_df = pd.DataFrame()
    for target_col, src_col in col_mapping:
        if src_col in anomalies.columns:
            series = anomalies[src_col]
            if target_col in bool_targets:
                out_df[target_col] = _to_bool_series(series)
            elif target_col == "Problem_Description":
                # Si le message vient du format brut (e.g. '; ' ou sous-contrôles),
                # reformater selon la convention de la feuille Excel: |...||...|
                formatted_descs = []
                for _, r in anomalies.iterrows():
                    cs = r.get("ctrl_fin_synthesis_ok")
                    cf = r.get("ctrl_fin_service_ok")
                    cb = r.get("ctrl_fin_bu3_ok")
                    if cs is not None and cf is not None and cb is not None:
                        desc = (
                            ("|Tick financing not coherent with financing synthesis|" if cs is False else "")
                            + ("|Tick not coherent according the service assigned|" if cf is False else "")
                            + ("|Tick not coherent according the Business Unit 3|" if cb is False else "")
                        )
                        if not desc and pd.notna(r.get("ctrl_financing_detail")):
                            raw_d = str(r.get("ctrl_financing_detail", "")).strip()
                            desc = f"|{raw_d}|" if raw_d and not raw_d.startswith("|") else raw_d
                        formatted_descs.append(desc)
                    else:
                        raw_d = str(r.get("ctrl_financing_detail", "")).strip()
                        if not raw_d:
                            formatted_descs.append("")
                        elif raw_d.startswith("|"):
                            formatted_descs.append(raw_d)
                        else:
                            # Split by ; if needed or wrap
                            parts = [p.strip() for p in raw_d.split(";") if p.strip()]
                            pipe_d = "".join(f"|{p}|" for p in parts)
                            formatted_descs.append(pipe_d)
                out_df[target_col] = formatted_descs
            else:
                out_df[target_col] = series.values
        else:
            # Fallbacks pour rétrocompatibilité
            if target_col == "Sub-section" and "section_code" in anomalies.columns:
                out_df[target_col] = anomalies["section_code"].values
            elif target_col == "Check_Global" and "ctrl_financing_ok" in anomalies.columns:
                out_df[target_col] = _to_bool_series(anomalies["ctrl_financing_ok"])
            elif target_col == "Problem_Description" and "ctrl_financing_detail" in anomalies.columns:
                raw_s = anomalies["ctrl_financing_detail"]
                out_df[target_col] = [
                    f"|{str(v).strip()}|" if str(v).strip() and not str(v).strip().startswith("|") else str(v).strip() for v in raw_s
                ]
            elif target_col == "Unit Manager_LowerLetter" and "unit_mgr_actual" in anomalies.columns:
                out_df[target_col] = (
                    anomalies["unit_mgr_actual"].apply(lambda x: str(x).lower().replace(",", "") if pd.notna(x) else "").values
                )
            elif target_col == "Section Manager_LowerLetter" and "section_mgr_actual" in anomalies.columns:
                out_df[target_col] = (
                    anomalies["section_mgr_actual"].apply(lambda x: str(x).lower().replace(",", "") if pd.notna(x) else "").values
                )
            elif target_col in bool_targets:
                out_df[target_col] = pd.array([pd.NA if target_col == "Financing Tick" else False] * len(anomalies), dtype="boolean")
            else:
                out_df[target_col] = [""] * len(anomalies)
    return _with_sources(out_df, {name: col for name, col in col_mapping if col in processed.columns})
def _build_control_books(processed: pd.DataFrame) -> pd.DataFrame:
    """Construit l'onglet Control_SectionBooksCoherency — anomalies (KO + PENDING)."""
    mask = _is_not_ok(processed["ctrl_books_coherency_ok"])
    anomalies = processed[mask].copy()
    cols = [
        "section_code",
        "section_label",
        "section_type",
        "service_actual",
        "unit_mgr_actual",
        "section_mgr_actual",
        "bu3",
        "accounting_entity",
        "area",
        "desactivated",
        "ctrl_books_coherency_ok",
        "ctrl_books_coherency_detail",
    ]
    available = [c for c in cols if c in anomalies.columns]
    df = anomalies[available].copy()
    rename_map = {
        "section_code": "Section",
        "section_label": "Section label",
        "section_type": "Section type",
        "service_actual": "Service",
        "unit_mgr_actual": "Unit manager",
        "section_mgr_actual": "Section manager",
        "bu3": "Business unit 3",
        "accounting_entity": "Accounting entity",
        "area": "Area",
        "desactivated": "Desactivated",
        "ctrl_books_coherency_ok": "Check_Global",
        "ctrl_books_coherency_detail": "Problem_Description",
    }
    df = df.rename(columns=rename_map)
    return _with_sources(df, {name: col for col, name in rename_map.items()})
# ═══════════════════════════════════════════════════════════════════════════
# Onglets de reporting
# ═══════════════════════════════════════════════════════════════════════════
def _build_reporting_service(processed: pd.DataFrame, run_date: str) -> pd.DataFrame:
    """Synthèse : nombre de sections par service."""
    counts = (
        processed.groupby("service_actual", dropna=False)
        .size()
        .reset_index(name=run_date)
        .rename(columns={"service_actual": "Service"})
        .sort_values(run_date, ascending=False)
    )
    total = len(processed)
    # Weight % global
    counts["Sum of Weight %"] = counts[run_date] / total if total > 0 else 0.0
    # FDI/Total Weight % — FDI = sections area == "FR"
    # TODO: valider la définition exacte de "FDI" avec le métier
    if "area" in processed.columns:
        fdi_mask = processed["area"].str.upper() == "FR"
        fdi_total = fdi_mask.sum()
        if fdi_total > 0:
            fdi_counts = (
                processed[fdi_mask]
                .groupby("service_actual", dropna=False)
                .size()
                .reset_index(name="_fdi_count")
                .rename(columns={"service_actual": "Service"})
            )
            counts = counts.merge(fdi_counts, on="Service", how="left")
            counts["_fdi_count"] = counts["_fdi_count"].fillna(0)
            counts["Sum of FDI/Total Weight %"] = counts["_fdi_count"] / fdi_total
            counts = counts.drop(columns=["_fdi_count"])
        else:
            counts["Sum of FDI/Total Weight %"] = 0.0
    else:
        counts["Sum of FDI/Total Weight %"] = None
    total_row = pd.DataFrame(
        [
            {
                "Service": "Total",
                run_date: total,
                "Sum of Weight %": 1.0,
                "Sum of FDI/Total Weight %": 1.0 if "area" in processed.columns else None,
            }
        ]
    )
    counts = pd.concat([counts, total_row], ignore_index=True)
    return _with_sources(counts, {"Service": "service_actual"})
def _build_reporting_carto_ccc(processed: pd.DataFrame, run_date: str) -> pd.DataFrame:
    """Synthèse : nombre de sections par localisation (colonne area)."""
    if "area" not in processed.columns:
        return pd.DataFrame(columns=["Localization", run_date, "Sum of Weight %"])
    counts = (
        processed.groupby("area", dropna=False)
        .size()
        .reset_index(name=run_date)
        .rename(columns={"area": "Localization"})
        .sort_values(run_date, ascending=False)
    )
    total = len(processed)
    counts["Sum of Weight %"] = counts[run_date] / total if total > 0 else 0.0
    total_row = pd.DataFrame(
        [
            {
                "Localization": "Grand Total",
                run_date: total,
                "Sum of Weight %": 1.0,
            }
        ]
    )
    return _with_sources(pd.concat([counts, total_row], ignore_index=True), {"Localization": "area"})
def _build_service_stats(processed: pd.DataFrame, run_date: str) -> pd.DataFrame:
    """Ventilation détaillée par Service / Accounting entity / Area / Entity / Domain."""
    group_cols = ["service_actual", "accounting_entity", "area"]
    for c in ["bu5", "bu7"]:
        if c in processed.columns:
            group_cols.append(c)
    stats = processed.groupby(group_cols, dropna=False).size().reset_index(name=run_date).sort_values(run_date, ascending=False)
    total = len(processed)
    stats["Total_Current_Section"] = total
    # Nombre total par entité
    entity_totals = processed.groupby("accounting_entity").size()
    stats["Total_Current_Entity"] = stats["accounting_entity"].map(entity_totals)
    # Nombre de services distincts par entité
    services_by_entity = processed.groupby("accounting_entity")["service_actual"].nunique()
    stats["CountDistinctService_byEntity"] = stats["accounting_entity"].map(services_by_entity)
    # Poids
    stats["Weight %"] = stats[run_date] / total if total > 0 else 0
    rename_map = {
        "service_actual": "Service",
        "accounting_entity": "Accounting entity",
        "area": "Area",
        "bu5": "Domain name",
        "bu7": "Sub-perimeter name",
    }
    stats = stats.rename(columns=rename_map)
    return _with_sources(stats, {name: col for col, name in rename_map.items()})
# ═══════════════════════════════════════════════════════════════════════════
# Diagnostic structuré par section
# ═══════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class RuleDiagnostic:
    """Résultat d'une règle pour une section donnée."""
    rule_id: str
    """Identifiant stable de la règle (ex: ``service``)."""
    label: str
    """Libellé métier de la règle."""
    status: str
    """``OK``, ``KO`` ou ``PENDING``."""
    detail: str
    """Message explicatif."""
    actual: str
    """Valeur actuelle."""
    expected: str
    """Valeur attendue (si disponible)."""
    applied_rule: str = ""
    """Règle qui a décidé le résultat (libellé issu du paramétrage)."""
    is_default: bool = False
    """Vrai quand une règle par défaut (plus large que le code section) a décidé."""
    default_level: str = ""
    """Niveau de la règle par défaut : section_label, bu5, bu3, bu2, entity, entity_prefix."""
@dataclass(frozen=True)
class SectionDiagnostic:
    """Diagnostic complet d'une section."""
    section_code: str
    section_status: str
    """Statut global (KO > PENDING > OK)."""
    rules: list[RuleDiagnostic]
    """Liste des règles, triées KO > PENDING > OK."""
    n_ko: int
    n_pending: int
    n_ok: int
def build_section_diagnostics(processed: pd.DataFrame) -> dict[str, SectionDiagnostic]:
    """Construit les diagnostics structurés pour chaque section.

    Retourne un dict section_code → SectionDiagnostic.
    Ne produit de PENDING que pour les nouvelles exécutions ayant les colonnes
    *_status. Pour les anciennes exécutions, reconstitue OK/KO depuis les booléens.
    """
    from app.main_pipeline_control.step2_data_transformation.transform.section_setting import (
        DEFAULT_RULE_LEVELS,
        OUT_SERVICE_COMMENT,
        OUT_SERVICE_RULE_LEVEL,
        RULE_CATALOG,
        RULE_COLUMNS,
        RULE_SERVICE,
        SECTION_STATUS,
        STATUS_KO,
        STATUS_OK,
        STATUS_PENDING,
        compute_section_status,
    )
    _STATUS_ORDER = {STATUS_KO: 0, STATUS_PENDING: 1, STATUS_OK: 2}
    result: dict[str, SectionDiagnostic] = {}
    # Values for actual/expected per rule
    _ACTUAL_COLS: dict[str, str] = {
        "service": "service_actual",
        "unit_mgr": "unit_mgr_actual",
        "section_mgr": "section_mgr_actual",
        "mgr_hierarchy": "unit_mgr_actual",
        "financing": "financing",
        "unit_mgr_authorized": "unit_mgr_actual",
        "books_coherency": "section_code",
    }
    # Première colonne non vide ; aucune pour books_coherency (pas de valeur attendue unique).
    _EXPECTED_COLS: dict[str, tuple[str, ...]] = {
        "service": ("service_expected",),
        "unit_mgr": ("unit_mgr_expected",),
        "section_mgr": ("section_mgr_expected",),
        "mgr_hierarchy": ("porto_mgr_name", "sec_mgr_mgr_name"),
        "financing": ("financing_tick_expected",),
        "unit_mgr_authorized": ("unit_mgr_expected",),
        "books_coherency": (),
    }

    def _text(row: pd.Series, col: str) -> str:
        value = row.get(col) if col in processed.columns else None
        return "" if value is None or pd.isna(value) else str(value)
    for _, row in processed.iterrows():
        section_code = str(row.get("section_code", ""))
        rules_diag: list[RuleDiagnostic] = []
        for status_col, detail_col, ok_col, rule_id in RULE_COLUMNS:
            # Determine status
            if status_col in processed.columns:
                status_val = str(row.get(status_col, STATUS_OK))
            elif ok_col in processed.columns:
                ok_val = row.get(ok_col)
                if ok_val is True or bool(ok_val) is True:
                    status_val = STATUS_OK
                elif ok_val is False or bool(ok_val) is False:
                    status_val = STATUS_KO
                else:
                    status_val = STATUS_OK  # old run, no PENDING
            else:
                status_val = STATUS_OK
            detail = str(row.get(detail_col, "")) if detail_col in processed.columns else ""
            cat = RULE_CATALOG.get(rule_id, {})
            label = cat.get("label_fr", rule_id)
            actual_col = _ACTUAL_COLS.get(rule_id, "")
            actual = str(row.get(actual_col, "")) if actual_col and actual_col in processed.columns else ""
            expected = next((t for t in (_text(row, c) for c in _EXPECTED_COLS.get(rule_id, ())) if t), "")
            # Seule la règle service passe par la cascade du paramétrage ; anciens runs : champs vides.
            level = _text(row, OUT_SERVICE_RULE_LEVEL) if rule_id == RULE_SERVICE else ""
            rules_diag.append(
                RuleDiagnostic(
                    rule_id=rule_id,
                    label=label,
                    status=status_val,
                    detail=detail,
                    actual=actual,
                    expected=expected,
                    applied_rule=_text(row, OUT_SERVICE_COMMENT) if rule_id == RULE_SERVICE else "",
                    is_default=level in DEFAULT_RULE_LEVELS,
                    default_level=level if level in DEFAULT_RULE_LEVELS else "",
                )
            )
        # Sort: KO first, then PENDING, then OK
        rules_diag.sort(key=lambda r: _STATUS_ORDER.get(r.status, 2))
        n_ko = sum(1 for r in rules_diag if r.status == STATUS_KO)
        n_pending = sum(1 for r in rules_diag if r.status == STATUS_PENDING)
        n_ok = sum(1 for r in rules_diag if r.status == STATUS_OK)
        # Section status
        if SECTION_STATUS in processed.columns:
            sec_status = str(row.get(SECTION_STATUS, STATUS_OK))
        else:
            sec_status = compute_section_status([r.status for r in rules_diag])
        result[section_code] = SectionDiagnostic(
            section_code=section_code,
            section_status=sec_status,
            rules=rules_diag,
            n_ko=n_ko,
            n_pending=n_pending,
            n_ok=n_ok,
        )
    return result
# ═══════════════════════════════════════════════════════════════════════════
# Constructeur public des vues métier (consommé par l'API ET par l'Excel)
# ═══════════════════════════════════════════════════════════════════════════
# Groupes de navigation (premier niveau d'onglets dans l'UI).
ViewGroup = Literal["families", "overview", "anomalies", "controls", "reporting"]
@dataclass(frozen=True)
class SectionSettingView:
    """Une vue métier du contrôle section_setting.

    Porte le DataFrame, les métadonnées d'affichage et les contraintes de tri/filtre
    qui s'appliquent tant à l'API qu'au classeur Excel.
    """
    key: str
    """Identifiant technique stable (ex. ``anomalies_service``)."""
    label: str
    """Nom Excel de la feuille (≤ 31 caractères)."""
    group: ViewGroup
    """Groupe de navigation de premier niveau."""
    group_label: str
    """Libellé du groupe pour l'UI."""
    pinned_column: str | None
    """Première colonne métier à épingler (sticky), ou None."""
    sortable_columns: list[str] = field(default_factory=list)
    """Colonnes sur lesquelles le tri est autorisé."""
    filterable_columns: list[str] = field(default_factory=list)
    """Colonnes sur lesquelles le filtre texte est autorisé."""
    default_sort_column: str | None = None
    """Colonne de tri par défaut."""
    default_sort_direction: Literal["asc", "desc"] = "asc"
    """Direction de tri par défaut."""
    df: pd.DataFrame = field(default_factory=pd.DataFrame)
    """Le DataFrame des données."""
    row_count: int = 0
    """Nombre total de lignes (pré-calculé pour éviter len(df) redondant)."""
    column_kinds: dict[str, str] = field(default_factory=dict)
    """Nature de chaque colonne : ``result``, ``id``, ``check``, ``source`` ou ``computed``."""
    summary: dict | None = None
    """Vues famille : compteurs OK/KO/PENDING et motifs de KO, agrégés depuis ``df``."""
    @property
    def column_sources(self) -> dict[str, str]:
        """Nom affiché → ancienne colonne technique du parquet, pour les colonnes renommées."""
        return self.df.attrs.get(_SOURCES_ATTR, {})
def _view_columns(df: pd.DataFrame) -> list[str]:
    """Retourne la liste des colonnes du DataFrame sous forme de strings."""
    return [str(c) for c in df.columns]
BOOKS_ARTIFACT_NAME = "books_coherency"
ALL_COLUMNS_VIEW = "all_columns"
def load_books_detail(run_dir: Path, run_timestamp: str) -> pd.DataFrame | None:
    """Charge l'artefact des anomalies books (granularité sous-section) d'un run.

    L'artefact est retrouvé par l'horodatage du run : un dossier contenant
    plusieurs exécutions ne peut pas mélanger l'artefact d'une exécution avec le
    parquet jugé d'une autre. Retourne ``None`` pour un run antérieur à
    l'artefact : l'appelant retombe alors sur la vue agrégée par section.
    """
    path = run_dir / f"{BOOKS_ARTIFACT_NAME}_data_transformation_{run_timestamp}.parquet"
    if not path.exists():
        return None
    return pd.read_parquet(path)
def run_timestamp_of(processed_parquet: Path) -> str:
    """Horodatage ``%Y%m%d_%H%M%S`` extrait du nom ``<id>_processed_<ts>.parquet``."""
    return processed_parquet.stem.rsplit("_processed_", 1)[-1]
# ═══════════════════════════════════════════════════════════════════════════
# Familles de contrôle : synthèse et détail par famille
# ═══════════════════════════════════════════════════════════════════════════
RESULT_COLUMN = "Global result"
REASON_COLUMN = "KO reason"
SECTION_STATUS_COLUMN = "Section status"
_FAMILY_ID_COLUMNS = (
    ("Section", "section_code"),
    ("Section label", "section_label"),
    ("Accounting entity", "accounting_entity"),
)
# Coupe la partie variable d'un message (valeurs, noms) pour regrouper les motifs de KO.
_REASON_CUT = re.compile(r":| \(| for |, got ")
_REASON_SPLIT = re.compile(r"; | \| ")
@dataclass(frozen=True)
class ControlFamily:
    """Une famille de contrôle : ses règles et les valeurs qui expliquent leur résultat."""
    key: str
    label: str
    rule_ids: tuple[str, ...]
    source: tuple[tuple[str, str], ...] = ()
    """(libellé, colonne du parquet) des données source lues par les règles."""
    computed: tuple[tuple[str, str], ...] = ()
    """(libellé, colonne du parquet) des valeurs calculées (attendus)."""
# Libellés provisoires : les noms métier des 4 familles restent à confirmer (question Q1).
CONTROL_FAMILIES = (
    ControlFamily("books", "Book Control", ("books_coherency",)),
    ControlFamily(
        "service",
        "Service Control",
        ("service",),
        source=(("Service", "service_actual"), ("Comment", "comment_actual")),
        computed=(("Expected service", "service_expected"), ("Applied rule", "service_expected_comment")),
    ),
    ControlFamily(
        "manager",
        "Manager Control",
        ("unit_mgr", "section_mgr", "mgr_hierarchy", "unit_mgr_authorized"),
        source=(
            ("Service", "service_actual"),
            ("Unit manager", "unit_mgr_actual"),
            ("Section manager", "section_mgr_actual"),
            ("Operationnal responsibility", "operational_responsibility"),
        ),
        computed=(("Expected unit manager", "unit_mgr_expected"), ("Expected section manager", "section_mgr_expected")),
    ),
    ControlFamily(
        "financing",
        "Financing Control",
        ("financing",),
        source=(
            ("Service", "service_actual"),
            ("Financing", "financing"),
            ("Financing business", "financing_business"),
            ("Business unit 3", "bu3"),
        ),
        computed=(("Expected financing tick", "financing_tick_expected"),),
    ),
)
def _build_family_view(processed: pd.DataFrame, family: ControlFamily) -> SectionSettingView:
    """Une ligne par section : résultat de la famille, contrôles unitaires, motif, valeurs.

    Le résultat de la famille est calculé à partir des contrôles unitaires sans les
    modifier, et la synthèse est comptée sur ces mêmes lignes.
    """
    from app.main_pipeline_control.step2_data_transformation.transform.section_setting import (
        RULE_CATALOG,
        RULE_COLUMNS,
        STATUS_KO,
        STATUS_OK,
        STATUS_PENDING,
        compute_section_status,
    )
    rules = [(RULE_CATALOG[rule_id]["label_en"], s, d, ok) for s, d, ok, rule_id in RULE_COLUMNS if rule_id in family.rule_ids]
    rule_ids = [rule_id for _, _, _, rule_id in RULE_COLUMNS if rule_id in family.rule_ids]
    statuses = pd.DataFrame(
        {label: _status_col_or_fallback(processed, s, ok).astype(str) for label, s, _, ok in rules}, index=processed.index
    )
    details = pd.DataFrame({label: _safe_col(processed, d).fillna("").astype(str) for label, _, d, _ in rules}, index=processed.index)
    result = [compute_section_status(list(row)) for row in statuses.itertuples(index=False)]
    # Motif affiché : le détail de chaque contrôle non OK, préfixé par sa règle s'il y en a plusieurs.
    shown = details.where(statuses != STATUS_OK, "")
    if len(rules) > 1:
        shown = shown.apply(lambda col: (f"{col.name}: " + col).where(col != "", ""))
    reasons: Counter[str] = Counter()
    for row_status, row_detail in zip(statuses.itertuples(index=False), details.itertuples(index=False), strict=True):
        reasons.update(
            {
                _REASON_CUT.split(part, maxsplit=1)[0].strip()
                for (label, _, _, _), status, detail in zip(rules, row_status, row_detail, strict=True)
                if status == STATUS_KO
                for part in _REASON_SPLIT.split(detail or label)
                if part.strip()
            }
        )
    out = pd.DataFrame({RESULT_COLUMN: result}, index=processed.index)
    for name, column in _FAMILY_ID_COLUMNS:
        out[name] = _safe_col(processed, column)
    # Le statut de la section, tous contrôles confondus, à côté du résultat de la famille
    # (absent des anciens runs, calculés avant ce statut).
    if "section_status" in processed.columns:
        out[SECTION_STATUS_COLUMN] = processed["section_status"].astype(str)
    out = pd.concat([out, statuses], axis=1)
    out[REASON_COLUMN] = ["; ".join(part for part in row if part) for row in shown.itertuples(index=False)]
    for name, column in (*family.source, *family.computed):
        out[name] = _safe_col(processed, column)
    out = out.reset_index(drop=True)
    sources = dict((*_FAMILY_ID_COLUMNS, *family.source, *family.computed, (SECTION_STATUS_COLUMN, "section_status")))
    sources.update({label: s for label, s, _, _ in rules if s in processed.columns})
    if len(rules) == 1:
        sources[REASON_COLUMN] = rules[0][2]
    _with_sources(out, {name: col for name, col in sources.items() if col in processed.columns})
    kinds = {RESULT_COLUMN: "result", REASON_COLUMN: "computed"}
    kinds.update({name: "id" for name, _ in _FAMILY_ID_COLUMNS})
    kinds[SECTION_STATUS_COLUMN] = "check"
    kinds.update({label: "check" for label, _, _, _ in rules})
    kinds.update({name: "source" for name, _ in family.source})
    kinds.update({name: "computed" for name, _ in family.computed})
    counts = Counter(result)
    return SectionSettingView(
        key=f"family_{family.key}",
        label=family.label,
        group="families",
        group_label="Familles de contrôle",
        pinned_column="Section",
        sortable_columns=_view_columns(out),
        filterable_columns=_view_columns(out),
        default_sort_column=RESULT_COLUMN,
        default_sort_direction="asc",
        df=out,
        row_count=len(out),
        column_kinds=kinds,
        summary={
            "n_ok": counts[STATUS_OK],
            "n_ko": counts[STATUS_KO],
            "n_pending": counts[STATUS_PENDING],
            "reasons": sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[:5],
            # (identifiant de règle, colonne de la vue, nombre de sections KO) : filtre « règle en échec ».
            "rules": [
                (rule_id, label, int((statuses[label] == STATUS_KO).sum()))
                for rule_id, (label, _, _, _) in zip(rule_ids, rules, strict=True)
            ],
        },
    )
def build_section_setting_views(
    processed: pd.DataFrame,
    *,
    run_timestamp: str = "",
    books_detail: pd.DataFrame | None = None,
) -> list[SectionSettingView]:
    """Construit les quatre vues famille puis les douze vues métier, dans leur ordre canonique.

    Ce constructeur est le SEUL point de construction : ``write_section_setting_excel``
    et les routes API le consomment tous les deux.

    Args:
        processed: DataFrame jugé (sortie du nœud 3, avec colonnes ctrl_*).
        run_timestamp: Horodatage de l'exécution (utilisé comme nom de colonne
                       dans les vues de reporting).
        books_detail: Anomalies de cohérence à la granularité sous-section
                      (59 colonnes). Si absent (run antérieur à l'artefact),
                      la vue ``control_books`` retombe sur l'agrégat par section.

    Returns:
        Liste ordonnée des seize vues (les quatre familles en tête).
    """
    run_date = run_timestamp[:10] if run_timestamp else "Current"
    analysis_base_df = _build_analysis_base(processed)
    anomalies_service_df = _build_anomalies_service(processed)
    anomalies_unit_mgr_df = _build_anomalies_unit_mgr(processed)
    anomalies_sec_mgr_df = _build_anomalies_sec_mgr(processed)
    service_df = _build_control_service(processed)
    manager_df = _build_control_manager(processed)
    financing_df = _build_control_financing(processed)
    books_df = _build_control_books(processed) if books_detail is None else books_detail.copy()
    reporting_df = _build_reporting_service(processed, run_date)
    carto_df = _build_reporting_carto_ccc(processed, run_date)
    stats_df = _build_service_stats(processed, run_date)
    # Toutes les colonnes du parquet sous leur nom technique, comme l'ancien écran « Lines ».
    # Seul le code section est renommé : c'est la colonne épinglée qui porte le diagnostic.
    all_df = _with_sources(processed.rename(columns={"section_code": "Section"}), {"Section": "section_code"})
    def _all_cols(df: pd.DataFrame) -> list[str]:
        return _view_columns(df)
    return [
        *(_build_family_view(processed, family) for family in CONTROL_FAMILIES),
        SectionSettingView(
            key="analysis_base",
            label="Analysis Base",
            group="overview",
            group_label="Vue d'ensemble",
            pinned_column="Section",
            sortable_columns=_all_cols(analysis_base_df),
            filterable_columns=_all_cols(analysis_base_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=analysis_base_df,
            row_count=len(analysis_base_df),
        ),
        SectionSettingView(
            key=ALL_COLUMNS_VIEW,
            label="All columns",
            group="overview",
            group_label="Vue d'ensemble",
            pinned_column="Section",
            sortable_columns=_all_cols(all_df),
            filterable_columns=_all_cols(all_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=all_df,
            row_count=len(all_df),
        ),
        SectionSettingView(
            key="anomalies_service",
            label="Anomalies_Service",
            group="anomalies",
            group_label="Anomalies",
            pinned_column="Section",
            sortable_columns=_all_cols(anomalies_service_df),
            filterable_columns=_all_cols(anomalies_service_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=anomalies_service_df,
            row_count=len(anomalies_service_df),
        ),
        SectionSettingView(
            key="anomalies_unit_mgr",
            label="Anomalies_UnitMgr",
            group="anomalies",
            group_label="Anomalies",
            pinned_column="Section",
            sortable_columns=_all_cols(anomalies_unit_mgr_df),
            filterable_columns=_all_cols(anomalies_unit_mgr_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=anomalies_unit_mgr_df,
            row_count=len(anomalies_unit_mgr_df),
        ),
        SectionSettingView(
            key="anomalies_sec_mgr",
            label="Anomalies_SecMgr",
            group="anomalies",
            group_label="Anomalies",
            pinned_column="Section",
            sortable_columns=_all_cols(anomalies_sec_mgr_df),
            filterable_columns=_all_cols(anomalies_sec_mgr_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=anomalies_sec_mgr_df,
            row_count=len(anomalies_sec_mgr_df),
        ),
        SectionSettingView(
            key="reporting_service",
            label="Reporting_Service",
            group="reporting",
            group_label="Reporting",
            pinned_column="Service",
            sortable_columns=_all_cols(reporting_df),
            filterable_columns=_all_cols(reporting_df),
            default_sort_column=run_date,
            default_sort_direction="desc",
            df=reporting_df,
            row_count=len(reporting_df),
        ),
        SectionSettingView(
            key="reporting_carto_ccc",
            label="Reporting_Carto_CCC",
            group="reporting",
            group_label="Reporting",
            pinned_column="Localization",
            sortable_columns=_all_cols(carto_df),
            filterable_columns=_all_cols(carto_df),
            default_sort_column=run_date,
            default_sort_direction="desc",
            df=carto_df,
            row_count=len(carto_df),
        ),
        SectionSettingView(
            key="service_stats",
            label="Service_Stats",
            group="reporting",
            group_label="Reporting",
            pinned_column="Service",
            sortable_columns=_all_cols(stats_df),
            filterable_columns=_all_cols(stats_df),
            default_sort_column=run_date,
            default_sort_direction="desc",
            df=stats_df,
            row_count=len(stats_df),
        ),
        SectionSettingView(
            key="control_service",
            label="Control_Service",
            group="controls",
            group_label="Contrôles",
            pinned_column="Section",
            sortable_columns=_all_cols(service_df),
            filterable_columns=_all_cols(service_df),
            default_sort_column="Check_Service_Global" if "Check_Service_Global" in service_df.columns else "Section",
            default_sort_direction="asc",
            df=service_df,
            row_count=len(service_df),
        ),
        SectionSettingView(
            key="control_manager",
            label="Control_Manager",
            group="controls",
            group_label="Contrôles",
            pinned_column="Section",
            sortable_columns=_all_cols(manager_df),
            filterable_columns=_all_cols(manager_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=manager_df,
            row_count=len(manager_df),
        ),
        SectionSettingView(
            key="control_financing",
            label="Control_FinancingTick_Service",
            group="controls",
            group_label="Contrôles",
            pinned_column="Section",
            sortable_columns=_all_cols(financing_df),
            filterable_columns=_all_cols(financing_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=financing_df,
            row_count=len(financing_df),
        ),
        SectionSettingView(
            key="control_books",
            label="Control_SectionBooksCoherency",
            group="controls",
            group_label="Contrôles",
            pinned_column="Section",
            sortable_columns=_all_cols(books_df),
            filterable_columns=_all_cols(books_df),
            default_sort_column="Section",
            default_sort_direction="asc",
            df=books_df,
            row_count=len(books_df),
        ),
    ]
# ═══════════════════════════════════════════════════════════════════════════
# Point d'entrée Excel
# ═══════════════════════════════════════════════════════════════════════════
def write_section_setting_excel(
    processed: pd.DataFrame,
    path: Path,
    *,
    run_timestamp: str = "",
    books_detail: pd.DataFrame | None = None,
) -> Path:
    """Écrit le classeur Control_Results métier pour le contrôle Section Setting.

    Args:
        processed: DataFrame jugé (sortie du nœud 3, avec colonnes ctrl_*).
        path: Chemin de sortie du fichier Excel.
        run_timestamp: Horodatage de l'exécution (utilisé comme nom de colonne).
        books_detail: Anomalies books à la granularité sous-section (optionnel).

    Returns:
        Le chemin du fichier écrit.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # Construire les vues via le constructeur commun
    views = build_section_setting_views(processed, run_timestamp=run_timestamp, books_detail=books_detail)
    # Le classeur garde son format métier : les vues famille restent propres à l'écran (export T7.1 à cadrer).
    # La vue « toutes les colonnes » est le parquet lui-même, déjà livré à part.
    sheets = [(v.label, v.df) for v in views if v.group != "families" and v.key != ALL_COLUMNS_VIEW]
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for sheet_name, df in sheets:
            # Nom d'onglet limité à 31 caractères (contrainte Excel)
            safe_name = sheet_name[:31]
            df.to_excel(writer, sheet_name=safe_name, index=False)
            keep_texts_as_texts(writer.sheets[safe_name], df)
        # Formater chaque onglet
        for sheet_name, df in sheets:
            safe_name = sheet_name[:31]
            if safe_name in writer.sheets:
                ws = writer.sheets[safe_name]
                _format_sheet(ws, df)
                for col in df.columns:
                    # Mise en forme conditionnelle sur les colonnes Check_*
                    if col.startswith("Check_"):
                        _add_conditional_formatting(ws, df, col)
                    # Mise en forme conditionnelle tri-état sur la colonne Statut
                    if col == "Statut":
                        _add_status_conditional_formatting(ws, df, col)
    return path
