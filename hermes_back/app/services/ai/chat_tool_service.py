"""Service d'exécution d'outils pour le chatbot section_setting.

Fournit un jeu d'outils (filter, aggregate, count, describe) que le LLM peut
invoquer via le protocole simulé ``<<<TOOL_CALL>>>`` / ``<<<TOOL_RESULT>>>``
pour interroger le parquet section_setting complet sans être limité au top-30
du frontend.

Chaque outil reçoit un dict de paramètres JSON-parsé et retourne une chaîne
de résultat prête à être injectée dans le contexte LLM.

Ce module ne fait AUCUN appel réseau : il opère sur un DataFrame pandas déjà
chargé en mémoire par l'appelant.
"""
from __future__ import annotations
import json
import logging
import math
import operator
from typing import Any
import numpy as np
import pandas as pd
logger = logging.getLogger(__name__)
# ---------------------------------------------------------------------------
# Colonnes exposées au LLM (noms internes du parquet)
# ---------------------------------------------------------------------------
_CTRL_RULES: list[tuple[str, str]] = [
    ("ctrl_service_ok", "service"),
    ("ctrl_unit_mgr_ok", "unit_mgr"),
    ("ctrl_unit_mgr_authorized_ok", "unit_mgr_authorized"),
    ("ctrl_section_mgr_ok", "section_mgr"),
    ("ctrl_mgr_hierarchy_ok", "mgr_hierarchy"),
    ("ctrl_financing_ok", "financing"),
    ("ctrl_books_coherency_ok", "books_coherency"),
]
_ALLOWED_COLUMNS: set[str] = {
    "section_code",
    "n_ko",
    "n_pending",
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
    "service_expected_comment",
    "service_rule_level",
    # ctrl boolean columns
    "ctrl_service_ok",
    "ctrl_unit_mgr_ok",
    "ctrl_unit_mgr_authorized_ok",
    "ctrl_section_mgr_ok",
    "ctrl_mgr_hierarchy_ok",
    "ctrl_financing_ok",
    "ctrl_books_coherency_ok",
}
_MAX_RESULT_ROWS = 100  # plafond de lignes retournées par un outil
def prepare_chat_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Calcule les compteurs KO stricts sans modifier les données fournies."""
    result = df.copy()
    result["n_ko"] = 0
    result["n_pending"] = 0
    for col, _ in _CTRL_RULES:
        if col not in result.columns:
            continue
        values = result[col]
        if not values.dropna().map(lambda value: isinstance(value, (bool, np.bool_))).all():
            raise ValueError(f"Valeurs de contrôle non booléennes dans '{col}'")
        values = values.astype("boolean")
        result[col] = values
        result["n_ko"] += values.eq(False).fillna(False).astype("int64")
        result["n_pending"] += values.isna().astype("int64")
    return result
# ---------------------------------------------------------------------------
# Définition des outils (texte pour le system prompt)
# ---------------------------------------------------------------------------
TOOLS_DESCRIPTION = """\
Tu disposes des outils suivants pour interroger le jeu de données complet \
du contrôle section_setting. Pour les utiliser, insère un bloc outil dans ta \
réponse au format exact ci-dessous (un seul appel par réponse) :

<<<TOOL_CALL>>>
{"tool": "<nom_outil>", "params": {<paramètres JSON>}}
<<<END_TOOL_CALL>>>

Outils disponibles :

1. **filter** — Filtre les sections selon des critères et retourne les lignes.
   Paramètres :
   - "filters": objet dont chaque clé est un nom de colonne et chaque valeur \
est la valeur recherchée (correspondance partielle insensible à la casse). \
Ex: {"area": "PARIS", "section_status": "KO"}
   - "columns": liste optionnelle de colonnes à retourner (par défaut : \
section_code, section_status, area, service_actual, unit_mgr_actual).
   - "limit": nombre max de lignes (défaut 50, max 100).
   - "sort_by": colonne de tri optionnelle.
   - "sort_desc": true pour tri descendant (défaut false).

2. **count** — Compte les sections correspondant à des filtres.
   Paramètres :
   - "filters": même format que ci-dessus (optionnel, sans filtre = total).
   - "group_by": colonne optionnelle pour un comptage par groupe.

   Pour « au moins deux règles KO », utilise exactement :
   {"tool": "count", "params": {"filters": {"n_ko": {"op": "gte", "value": 2}}}}
   Les filtres numériques acceptent eq, ne, gt, gte, lt, lte et une valeur finie.
   Une valeur scalaire numérique conserve la comparaison par égalité.
   n_ko compte les règles False uniquement ; n_pending compte les valeurs manquantes.
   True = OK, False = KO, manquant = PENDING. Un KO et un PENDING ne font pas deux KO.
   Compte toujours sur le jeu complet avec count, jamais sur les lignes affichées
   ou les 500 sections du résumé. Le plafond de filter ne limite pas count.

3. **aggregate** — Calcule des statistiques par groupe.
   Paramètres :
   - "group_by": colonne de regroupement (obligatoire).
   - "metric": "count" | "sum" | "mean" — appliqué à la colonne `value_col`.
   - "value_col": colonne numérique ou booléenne (obligatoire si metric != "count").
   - "filters": filtres optionnels (même format).
   - "limit": nombre max de groupes retournés (défaut 30).

4. **describe** — Décrit le schéma du jeu de données.
   Paramètres : aucun.
   Retourne la liste des colonnes disponibles avec leur type.

Colonnes disponibles (noms internes) :
section_code, section_status, section_label, section_type, service_actual, \
service_expected, unit_mgr_actual, unit_mgr_expected, section_mgr_actual, \
section_mgr_expected, bu3, bu5, bu7, accounting_entity, area, \
operational_responsibility, financing, financing_business, desactivated, \
followed_madonne, comment_actual, service_expected_comment, \
service_rule_level (niveau de la règle qui a décidé le service attendu : section, \
section_label, bu5, bu3, bu2, entity, entity_prefix), ctrl_service_ok, ctrl_unit_mgr_ok, \
ctrl_unit_mgr_authorized_ok, ctrl_section_mgr_ok, ctrl_mgr_hierarchy_ok, \
ctrl_financing_ok, ctrl_books_coherency_ok, n_ko, n_pending.

IMPORTANT : n'utilise un outil QUE si le résumé fourni dans le contexte ne \
contient pas déjà l'information demandée. Le résumé couvre les KPI globaux, \
les ventilations par zone/service/manager/règle et les 500 premières sections. \
Utilise les outils pour des requêtes plus fines ou au-delà du résumé.
"""
# ---------------------------------------------------------------------------
# Parsing du bloc <<<TOOL_CALL>>>
# ---------------------------------------------------------------------------
TOOL_CALL_START = "<<<TOOL_CALL>>>"
TOOL_CALL_END = "<<<END_TOOL_CALL>>>"
def parse_tool_call(text: str) -> dict[str, Any] | None:
    """Extrait le premier bloc <<<TOOL_CALL>>> d'une réponse LLM.

    Retourne un dict ``{"tool": ..., "params": ...}`` ou None si absent.
    """
    start = text.find(TOOL_CALL_START)
    if start == -1:
        return None
    end = text.find(TOOL_CALL_END, start)
    if end == -1:
        return None
    json_str = text[start + len(TOOL_CALL_START) : end].strip()
    try:
        parsed = json.loads(json_str)
    except json.JSONDecodeError:
        logger.warning("Bloc TOOL_CALL non parsable : %s", json_str[:200])
        return None
    if not isinstance(parsed, dict) or "tool" not in parsed:
        return None
    if "params" not in parsed:
        parsed["params"] = {}
    return parsed
# ---------------------------------------------------------------------------
# Exécution des outils
# ---------------------------------------------------------------------------
def _apply_filters(df: pd.DataFrame, filters: dict[str, Any]) -> pd.DataFrame:
    """Valide et combine les filtres par AND, sans inclure les valeurs absentes."""
    if not isinstance(filters, dict):
        raise ValueError("filters doit être un objet")
    result = df
    for col, val in filters.items():
        if col not in _ALLOWED_COLUMNS:
            raise ValueError(f"Colonne de filtre non autorisée : {col}")
        if col not in result.columns:
            raise ValueError(f"Colonne de filtre absente du jeu de données : {col}")
        col_series = result[col]
        if pd.api.types.is_bool_dtype(col_series):
            targets = {"true": True, "1": True, "ok": True, "oui": True, "false": False, "0": False, "ko": False, "non": False}
            if not isinstance(val, (str, bool, int)) or str(val).lower() not in targets:
                raise ValueError(f"Valeur booléenne invalide pour '{col}'")
            mask = col_series.eq(targets[str(val).lower()]).fillna(False)
        elif pd.api.types.is_numeric_dtype(col_series):
            op = "eq"
            if isinstance(val, dict):
                if set(val) != {"op", "value"}:
                    raise ValueError(f"Filtre numérique invalide pour '{col}'")
                op, val = val["op"], val["value"]
            comparisons = {
                "eq": operator.eq,
                "ne": operator.ne,
                "gt": operator.gt,
                "gte": operator.ge,
                "lt": operator.lt,
                "lte": operator.le,
            }
            if not isinstance(op, str) or op not in comparisons:
                raise ValueError(f"Opérateur numérique invalide pour '{col}'")
            try:
                if isinstance(val, bool) or not isinstance(val, (str, int, float)):
                    raise ValueError
                numeric_val = float(val)
                if not math.isfinite(numeric_val):
                    raise ValueError
            except (ValueError, TypeError, OverflowError) as exc:
                raise ValueError(f"Valeur numérique finie requise pour '{col}'") from exc
            mask = comparisons[op](col_series, numeric_val) & col_series.notna()
        else:
            if val is None or not isinstance(val, (str, int, float, bool)):
                raise ValueError(f"Valeur de filtre scalaire requise pour '{col}'")
            mask = col_series.astype("string").str.contains(str(val), case=False, regex=False, na=False)
        result = result[mask.fillna(False)]
    return result
def _safe_columns(requested: list[str] | None, available: list[str]) -> list[str]:
    """Retourne l'intersection des colonnes demandées et autorisées."""
    defaults = ["section_code", "section_status", "area", "service_actual", "unit_mgr_actual"]
    if not requested:
        return [c for c in defaults if c in available]
    return [c for c in requested if c in available and c in _ALLOWED_COLUMNS]
def _df_to_text(df: pd.DataFrame, limit: int = _MAX_RESULT_ROWS) -> str:
    """Sérialise un DataFrame en texte tabulaire lisible."""
    if df.empty:
        return "(aucun résultat)"
    truncated = len(df) > limit
    df_out = df.head(limit)
    lines: list[str] = []
    headers = list(df_out.columns)
    lines.append(" | ".join(str(h) for h in headers))
    lines.append(" | ".join("---" for _ in headers))
    for _, row in df_out.iterrows():
        vals = []
        for h in headers:
            v = row[h]
            if pd.isna(v):
                vals.append("")
            else:
                vals.append(str(v))
        lines.append(" | ".join(vals))
    text = "\n".join(lines)
    if truncated:
        text += f"\n... (tronqué, {len(df)} résultats au total, limité à {limit})"
    else:
        text += f"\n({len(df_out)} résultat{'s' if len(df_out) > 1 else ''})"
    return text
def execute_tool(df: pd.DataFrame, tool_call: dict[str, Any]) -> str:
    """Exécute un appel d'outil sur le DataFrame et retourne le résultat textuel.

    Args:
        df: DataFrame parquet section_setting complet.
        tool_call: Dict parsé depuis ``parse_tool_call`` — ``{"tool": ..., "params": ...}``.

    Returns:
        Résultat textuel prêt à injecter dans ``<<<TOOL_RESULT>>>`` block.
    """
    name = tool_call.get("tool", "")
    params = tool_call.get("params", {})
    try:
        if not isinstance(params, dict):
            raise ValueError("params doit être un objet")
        df = prepare_chat_dataframe(df)
        if name == "filter":
            return _exec_filter(df, params)
        elif name == "count":
            return _exec_count(df, params)
        elif name == "aggregate":
            return _exec_aggregate(df, params)
        elif name == "describe":
            return _exec_describe(df)
        else:
            return f"Outil inconnu : {name}"
    except Exception as exc:
        logger.warning("Erreur exécution outil %s : %s", name, exc, exc_info=True)
        return f"Erreur lors de l'exécution de l'outil '{name}' : {exc}"
def _exec_filter(df: pd.DataFrame, params: dict) -> str:
    """Outil filter : filtre, sélectionne, trie et pagine."""
    filters = params.get("filters", {})
    columns = params.get("columns")
    limit = min(int(params.get("limit", 50)), _MAX_RESULT_ROWS)
    sort_by = params.get("sort_by")
    sort_desc = bool(params.get("sort_desc", False))
    result = _apply_filters(df, filters)
    if sort_by and sort_by in result.columns:
        result = result.sort_values(sort_by, ascending=not sort_desc, na_position="last")
    cols = _safe_columns(columns, list(result.columns))
    if not cols:
        cols = [c for c in result.columns if c in _ALLOWED_COLUMNS][:5]
    return _df_to_text(result[cols], limit=limit)
def _exec_count(df: pd.DataFrame, params: dict) -> str:
    """Outil count : compte les lignes, éventuellement par groupe."""
    filters = params.get("filters", {})
    group_by = params.get("group_by")
    result = _apply_filters(df, filters)
    if group_by:
        if group_by not in _ALLOWED_COLUMNS:
            return f"Colonne group_by non autorisée : {group_by}"
        if group_by not in result.columns:
            return f"Colonne group_by absente du jeu de données : {group_by}"
        counts = result.groupby(group_by, dropna=False).size().sort_values(ascending=False)
        lines = [f"Comptage par {group_by} :"]
        for val, cnt in counts.items():
            val_str = str(val) if pd.notna(val) else "(vide)"
            lines.append(f"  {val_str}: {cnt}")
        lines.append(f"Total : {int(counts.sum())}")
        return "\n".join(lines)
    else:
        return f"Nombre de sections : {len(result)}"
def _exec_aggregate(df: pd.DataFrame, params: dict) -> str:
    """Outil aggregate : stats par groupe."""
    group_by = params.get("group_by")
    metric = params.get("metric", "count")
    value_col = params.get("value_col")
    filters = params.get("filters", {})
    limit = min(int(params.get("limit", 30)), _MAX_RESULT_ROWS)
    if not group_by:
        return "Paramètre group_by obligatoire manquant."
    if group_by not in _ALLOWED_COLUMNS:
        return f"Colonne group_by non autorisée : {group_by}"
    if group_by not in df.columns:
        return f"Colonne group_by absente du jeu de données : {group_by}"
    result = _apply_filters(df, filters)
    if metric == "count":
        agg = result.groupby(group_by, dropna=False).size().sort_values(ascending=False).head(limit)
        lines = [f"Comptage par {group_by} :"]
        for val, cnt in agg.items():
            val_str = str(val) if pd.notna(val) else "(vide)"
            lines.append(f"  {val_str}: {cnt}")
        return "\n".join(lines)
    if not value_col or value_col not in result.columns:
        return f"Colonne value_col invalide ou manquante : {value_col}"
    if value_col not in _ALLOWED_COLUMNS:
        return f"Colonne non autorisée : {value_col}"
    grp = result.groupby(group_by, dropna=False)[value_col]
    if metric == "sum":
        agg = grp.sum().sort_values(ascending=False).head(limit)
    elif metric == "mean":
        agg = grp.mean().sort_values(ascending=False).head(limit)
    else:
        return f"Métrique inconnue : {metric}"
    lines = [f"{metric} de {value_col} par {group_by} :"]
    for val, stat in agg.items():
        val_str = str(val) if pd.notna(val) else "(vide)"
        if isinstance(stat, float):
            lines.append(f"  {val_str}: {stat:.2f}")
        else:
            lines.append(f"  {val_str}: {stat}")
    return "\n".join(lines)
def _exec_describe(df: pd.DataFrame) -> str:
    """Outil describe : schéma du DataFrame."""
    lines = [f"Jeu de données : {len(df)} lignes, {len(df.columns)} colonnes.", ""]
    lines.append("Colonnes disponibles :")
    for col in sorted(df.columns):
        if col in _ALLOWED_COLUMNS:
            dtype = str(df[col].dtype)
            n_null = int(df[col].isna().sum())
            lines.append(f"  - {col} ({dtype}, {n_null} valeurs manquantes)")
    return "\n".join(lines)
