"""Transformation « Manual Entries Categorization » : historique, règles et IA.

Applique les règles de catégorisation du fichier
`data/controls/manual_entries_categorization/categorization_rules.json`
aux écritures manuelles (synthèse OD).

Contrat du registre :
  - Signature (sources, **params) → (DataFrame, statistiques de campagne)
  - Ne mute pas les DataFrames sources ; conserve les colonnes _source_*
  - Peut lire les règles JSON, émettre des logs et appeler le service IA
  - Traitement synchrone ; les durées et décisions sont tracées par étape

Priorité d'attribution : règles Pass 1 > règles Pass 2 > reprise Q-1 > IA.

  - Après les deux passes de règles : reprise de l'historique Q-1. Une ligne
    éligible dont la clé Q-1 a une qualification complète et
    non ambiguë (un seul couple macro/submacro, hors vide / ``Missing`` /
    ``0x17``) est affectée avec ``categorization_source = "Q1"`` et n'est plus
    évaluée par l'IA. Les couples fiables des règles sont préservés et leurs
    macros partielles sont imposées à la complétion Q-1. Source : ``sources["synthese_od_q1"]``
    si fournie, sinon les colonnes ``*_Q1`` de ``synthese_od``.
    La clé utilise ``AlternativeKey`` par défaut, ou les colonnes indiquées
    par ``q1_key_columns`` (tous les composants présents et non vides).
    Si la table est vide ou les colonnes requises absentes, le traitement
    continue ; ``History unavailable.`` est ajouté au rationale des lignes
    restant éligibles à la passe 1.

Pipeline en 2 passes reproduisant la logique EasyMorph
(``IterateAndAppendResults`` → dedup → unicity) :

  - Pass 1 : règles ayant une sous-macro, avec ou sans macro.
    Chaque règle est évaluée sur **toutes** les lignes éligibles
    indépendamment ; une ligne peut matcher plusieurs règles.

    Toutes les catégories produites (guards et replis AST compris) sont
    dédupliquées par Key avant affectation. Une catégorie unique non vide
    est propagée aux cibles éligibles ; une ambiguïté conserve leur valeur
    d'entrée. Macro et sous-macro sont indépendantes.

  - Pass 2 : règles macro-only (``macro_only=true``).
    Appliquées uniquement aux lignes dont la macro reste Missing après Pass 1
    (dans le périmètre initial en mode réévaluation).
    Même logique toutes-règles + dédup + unicité macro, sur une copie du
    contexte après passe 1. Sous-macros et conflits sous-macro inchangés.

  - **Conditions asymétriques** : une règle peut avoir des conditions
    supplémentaires spécifiques à la macro (``macro_conditions``) ou
    à la submacro (``submacro_conditions``), en plus des ``conditions``
    communes.  Ceci reproduit les cas rares où les formules EasyMorph
    de macro et submacro diffèrent.

Conformité EasyMorph (résolu) :
  - DIFF-C1 : conditions asymétriques macro/submacro supportées
  - DIFF-C2 : unicité découplée macro/submacro (indépendante par Key)
  - DIFF-M2 : en mode préservation, les macros Missing, vides ou absentes sont
    éligibles ; les macros préexistantes sont préservées
  - DIFF-M4 : toutes les règles sont appliquées, puis dédup + unicité
    (pas de « last match wins »)
  - DIFF-M5 : en mode préservation, le couple des lignes ayant une macro
    préexistante est conservé, sous réserve de la complétion DIFF-P1 ci-dessous

Différence intentionnelle (Python uniquement) :
  - Filtre FDI : si la colonne ``Department`` est présente, seules les
    lignes égales à ``FDI`` après conversion en chaîne, trim et passage en
    majuscules sont conservées. Ce filtre est propre au pipeline Python et
    n'existe pas dans le workflow EasyMorph.
  - DIFF-P1 : complétion IA de la sous-macro. Une ligne dont la
    macro est fiable et la sous-macro reste ``Missing`` après les règles et Q-1
    règles peut être soumise à un appel dédié (``mode="submacro_only"``),
    si l'IA est activée et sa macro a un catalogue fermé
    de sous-macros. La macro est imposée pour cet appel ; si la complétion
    échoue, une macro issue des règles peut être réexaminée avec le couple
    global. Une macro préexistante préservée n'est jamais révisée.
    (``categorization_source`` = ``AI_FALLBACK`` ou ``AI_UNRESOLVED``).
    Paramètre ``enable_ai_submacro_completion`` (défaut ``True``) : ne concerne
    que l'appel IA ; sans effet si ``enable_ai_fallback`` est ``False``.
  - DIFF-P1 (étape Q-1 et règles) : avant l'IA, la sous-macro de ces lignes est
    d'abord complétée par les règles de passe 1 dont la ``macro_category`` égale
    la macro imposée, puis par l'historique Q-1 (couple clé + macro non ambigu).
    La macro n'est jamais modifiée.  Ces lignes sont tracées avec
    ``submacro_resolved_by`` = ``Q1`` ou ``RULES_1`` et ``categorization_source``
    = ``Q1`` ou ``RULE``.  Seul le résidu non complété est envoyé à l'IA.
    Ces reprises ont lieu même si ``enable_ai_fallback`` est ``False``.
  - Réévaluation : ``reevaluate_preexisting=True`` (défaut global) soumet toutes
    les lignes FDI au workflow règles > Q-1 > IA, sans imposer la macro initiale.
    Un couple complet sans conflit remplace le couple initial ; sinon celui-ci est
    repris en dernier recours. Les colonnes ``preexisting_*``, ``workflow_*``
    et ``preexisting_status`` permettent de comparer les deux résultats.
    La complétion à macro imposée s'applique aux macros fiables des règles.
    - Colonnes calculées : ``computed_macro_category`` / ``computed_submacro_category``
    portent le résultat du workflow (règles > Q-1 > IA) avant tout repli sur une
    valeur préexistante, dans tous les modes. ``Missing`` si le workflow n'a rien
    trouvé ; une valeur préexistante conservée n'est pas un calcul et reste
    ``Missing``. Les colonnes source ``Macro_Category`` /
    ``Submacro_Category`` ne sont jamais réécrites.
  - Rationale : référence de la règle (``Matched rule N``), vide pour Q-1, texte de
    l'IA pour l'arbitrage. Le niveau de confiance, ses motifs et les notes
    techniques (Q-1, repli préexistant, historique indisponible) sont dans
    ``categorization_confidence_detail``.
  - Lignes sans ``Key`` : exclues du résultat et comptées dans ``blank_rows``.
"""
from __future__ import annotations
import json
import logging
import math
import re
import time
from array import array
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, cast
from uuid import uuid4
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from app.config import resolve_manual_entries_reevaluation
from app.core import progress
from app.domain import audit_rule_misses
from app.main_pipeline_control.step2_data_transformation.transform import categorization_steps, filter_report
from app.main_pipeline_control.step2_data_transformation.transform.categorization_ml_batches import (
    _ML_BATCH_ROWS,
    _assistance_from_trace,
    _contextualize_in_batches,
    _valid_ml_decision,
)
from app.main_pipeline_control.step2_data_transformation.transform.categorization_priority import Pass2Proposals
from app.main_pipeline_control.step2_data_transformation.transform.categorization_summary import (
    COL_MACRO,
    COL_RULE_CONFLICT,
    COL_SOURCE,
    COL_SUBMACRO,
    build_campaign_summary,
)
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import (
    ExpressionError,
    _cell_value,
    evaluate_expression,
    validate_expression,
)
from app.main_pipeline_control.step2_data_transformation.transform.registry import register
from app.main_pipeline_control.step2_data_transformation.transform.rule_activity import (
    RuleHit,
    RuleHitCollector,
    RuleRef,
    compute_rule_activity,
)
# ──────────────────────────────────────────────────────────────────────────
# Constantes
# ──────────────────────────────────────────────────────────────────────────
_logger = logging.getLogger(__name__)
_DEFAULT_CATEGORY = "Missing"
# Suivi de progression : un `advance()` par paquet d'évaluations, jamais par ligne
# (la boucle règles × lignes tourne des millions de fois sur un gros périmètre).
_PROGRESS_BATCH = 5000
# Chemin rapide par colonnes des règles purement « legacy » (hors audit). Désactivable pour obtenir la
# référence ligne à ligne (tests de parité, diagnostic) ; sans effet sur les résultats.
_VECTORIZED_RULES_ENABLED = True
# Formules du mapping évaluées par colonne : lignes éligibles recalculées ligne à ligne, par règle, pour
# vérifier le résultat ; à la moindre différence la règle repasse au ligne à ligne.
_SHADOW_SAMPLE = 16
_PASS_LABELS = {"rules_pass1": "Passe 1 – règles", "rules_pass2": "Passe 2 – règles macro seules"}
_RULES_PATH = Path(__file__).resolve().parents[4] / "data" / "controls" / "manual_entries_categorization" / "categorization_rules.json"
# Colonnes ajoutées par la transformation.
# Convention : snake_case pour les colonnes de sortie (macro_category,
# submacro_category, etc.) vs PascalCase pour les colonnes source OD
# (Macro_Category_OD, Entity_ShortName, etc.).  Le code aval (controls.py)
# utilise systématiquement les noms snake_case.
OUT_MACRO = "macro_category"
OUT_SUBMACRO = "submacro_category"
OUT_RULE_ID = "rule_id"
OUT_RULE_CONFLICT = "rule_conflict"
OUT_MACRO_CONFLICT = "macro_conflict"
OUT_SUBMACRO_CONFLICT = "submacro_conflict"
OUT_KEY = "key"
OUT_CATEGORIZATION_SOURCE = "categorization_source"
OUT_CATEGORIZATION_CONFIDENCE = "categorization_confidence"
OUT_CATEGORIZATION_RATIONALE = "categorization_rationale"
OUT_CATEGORIZATION_CONFIDENCE_DETAIL = "categorization_confidence_detail"
OUT_COMPUTED_MACRO = "computed_macro_category"
OUT_COMPUTED_SUBMACRO = "computed_submacro_category"
OUT_MACRO_RESOLVED_BY = "macro_resolved_by"
OUT_SUBMACRO_RESOLVED_BY = "submacro_resolved_by"
# Filtre FDI : seules les lignes égales à FDI_VALUE après conversion en chaîne,
# trim et passage en majuscules sont conservées pour la catégorisation.
# Si la colonne est absente (ancienne version du fichier), toutes les
# lignes sont traitées (comportement rétrocompatible).
# Note : ce filtre est propre au pipeline Python et n'existe pas dans
# le fichier EasyMorph d'origine.
# Le périmètre FDI est porté par la colonne ``Department`` et non par
# ``STATS Recategorization MC`` (statut de recatégorisation, valeurs du type
# « Full Auto » ou « Not FDI », jamais « FDI »).
FDI_SCOPE_COL = "Department"
# Conservé pour compatibilité : n'est plus utilisé pour délimiter le périmètre FDI.
STATS_RECAT_COL = "STATS Recategorization MC"
NOT_FDI_VALUE = "Not FDI"
FDI_VALUE = "FDI"
# Reprise de l'historique Q-1 sur le résidu des deux passes de règles.
# Par défaut, AlternativeKey (PCI + Account_Typology + Section + Accounting_Ccy)
# est stable d'une clôture à l'autre, contrairement à Key (contient Document_Nb).
# q1_key_columns permet de choisir une autre clé, sans repli sur AlternativeKey.
Q1_SOURCE_NAME = categorization_steps.Q1_SOURCE
Q1_KEY_COL = "AlternativeKey"
Q1_MACRO_COL = "Macro_Category_Q1"
Q1_SUBMACRO_COL = "Submacro_Category_Q1"
OUT_CATEGORIZATION_SOURCE_Q1 = "Q1"
Q1_UNAVAILABLE_NOTE = "History unavailable."
# Montant de référence pour la couverture en valeur (synthèse de campagne).
AMOUNT_COL = "Net_Amount_Base_Ccy"
_Q1_SENTINEL_VALUES = frozenset({"", "nan", "none", "0x17", "missing"})
# ──────────────────────────────────────────────────────────────────────────
# Chargement des règles
# ──────────────────────────────────────────────────────────────────────────
def _load_rules(rules_path: Path) -> list[dict[str, Any]]:
    """Charge et trie les règles par rule_id croissant."""
    with open(rules_path, encoding="utf-8") as fh:
        data = json.load(fh)
    rules = data["rules"]
    return sorted(rules, key=lambda r: r["rule_id"])
# ──────────────────────────────────────────────────────────────────────────
# Évaluation d'une condition
# ──────────────────────────────────────────────────────────────────────────
def _cell_str(value: Any) -> str:
    """Convertit une cellule en str ; normalise None, NaN, pd.NA et pd.NaT en vide."""
    if value is None or value is pd.NA or value is pd.NaT or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).strip()
def _evaluate_condition(row_value: str, op: str, expected: Any) -> bool:
    """Évalue UNE condition atomique.

    Opérateurs supportés : eq, neq, in, not_in, contains, starts_with.

    **Case-sensitivity** : toutes les comparaisons sont case-sensitive sauf
    ``contains`` (qui applique ``.upper()`` des deux côtés, conformément au
    ``CONTAINS`` EasyMorph qui est case-insensitive).  Les données OD sont
    normalisées en amont, ce qui garantit la cohérence pour ``eq``, ``neq``,
    ``in``, ``not_in`` et ``starts_with``.

    **Convention is_empty** : EasyMorph ``isempty()`` doit être transposé en
    ``{"op": "eq", "value": ""}``.  ``_cell_str()`` normalise ``None``/``NaN``
    en ``""``, donc ``eq ""`` est strictement équivalent à un test ``is_empty``.
    Symétriquement, ``is_not_empty`` se transpose en ``{"op": "neq", "value": ""}``.
    """
    if op == "eq":
        return row_value == str(expected)
    if op == "neq":
        return row_value != str(expected)
    if op == "in":
        return row_value in [str(v) for v in expected]
    if op == "not_in":
        return row_value not in [str(v) for v in expected]
    if op == "contains":
        return str(expected).upper() in row_value.upper()
    if op == "starts_with":
        return row_value.startswith(str(expected))
    raise ValueError(f"Opérateur inconnu dans les règles de catégorisation : {op!r}")
class _EvalCache:
    """Mémoïsation propre à une passe : AST déjà validés et templates ``expression_v1`` déjà décodés.

    N'altère ni les résultats ni les erreurs : un AST invalide échoue à sa première évaluation, au même
    endroit qu'avant, et n'est jamais mémorisé. Les AST doivent rester vivants pendant la passe (identité).
    """
    __slots__ = ("templates", "validated")
    def __init__(self) -> None:
        self.validated: set[int] = set()
        self.templates: dict[str, dict[str, Any]] = {}
    def evaluate(self, ast: dict[str, Any], row: Any, observer: Callable[[dict[str, Any]], None] | None = None) -> Any:
        key = id(ast)
        if key not in self.validated:
            validate_expression(ast)
            self.validated.add(key)
        if observer is None:
            return evaluate_expression(ast, row, validate=False)
        return evaluate_expression(ast, row, observer=observer, validate=False)
    def template_ast(self, template: str) -> dict[str, Any]:
        ast = self.templates.get(template)
        if ast is None:
            ast = self.templates[template] = _parse_expression_template(template)
        return ast
class _RuleContext:
    """Contexte d'erreur paresseux ``Categorization rule {rid}, row {idx}`` : le texte n'est construit qu'en cas d'erreur."""
    __slots__ = ("idx", "rid", "suffix")
    def __init__(self, rid: Any, suffix: str = "") -> None:
        self.rid = rid
        self.idx = 0
        self.suffix = suffix
    def __call__(self) -> str:
        return f"Categorization rule {self.rid}, row {self.idx}{self.suffix}"
def _context_text(context: str | Callable[[], str]) -> str:
    return context() if callable(context) else context
def _rule_matches(
    row: pd.Series | dict[str, Any],
    conditions: list[dict[str, Any]],
    *,
    context: str | Callable[[], str] = "",
    observer: Callable[[dict[str, Any]], None] | None = None,
    cache: _EvalCache | None = None,
) -> bool:
    """Vérifie que TOUTES les conditions d'une règle sont satisfaites.

    ``cache`` : mémoïsation optionnelle (validation d'AST, templates ``expression_v1``) ; sans effet sur le résultat.
    """
    for index, cond in enumerate(conditions):
        if "expression_version" in cond or "expression" in cond:
            try:
                if type(cond.get("expression_version")) is not int or cond["expression_version"] != 1:
                    raise ExpressionError("expression_version must be integer 1", 0, "unsupported")
                ast = cond.get("expression")
                if not isinstance(ast, dict):
                    raise ExpressionError("Expression AST must be a dictionary", 0, "unsupported")
                def observe_expression(event: dict[str, Any], condition_index: int = index) -> None:
                    if observer is not None:
                        observer({**event, "expression_ref": f"conditions[{condition_index}]"})
                if cache is not None:
                    matched = cache.evaluate(ast, row, None if observer is None else observe_expression)
                elif observer is None:
                    matched = evaluate_expression(ast, row)
                else:
                    matched = evaluate_expression(ast, row, observer=observe_expression)
                if type(matched) is not bool:
                    raise ExpressionError("Boolean expression required for condition", ast["position"], "evaluation")
            except ExpressionError as error:
                text = _context_text(context)
                if not text:
                    raise
                raise ExpressionError(f"{text}: {error.message}", error.position, error.kind) from error
            if observer is not None:
                observer({"kind": "condition", "index": index, "matched": matched})
            if not matched:
                return False
            continue
        col = cond["column"]
        cell = _cell_str(row.get(col))
        matched = _evaluate_condition(cell, cond["op"], cond["value"])
        if observer is not None:
            observer({"kind": "condition", "index": index, "matched": matched})
        if not matched:
            return False
    return True
# ──────────────────────────────────────────────────────────────────────────
# Résolution des sous-macros dynamiques
# ──────────────────────────────────────────────────────────────────────────
# Pattern : {dynamic: [Col]}  ou  {dynamic: [Col1] & ' sep ' & [Col2]}
# ou  {dynamic: LEFT([Col], N)}  /  RIGHT([Col], len-N)
_RE_COLUMN_REF = re.compile(r"\[([^\]]+)\]")
_RE_LEFT = re.compile(r"Left\(\[([^\]]+)\]\s*,\s*(\d+)\)", re.IGNORECASE)
_RE_RIGHT_LEN = re.compile(r"RIGHT\(\[([^\]]+)\]\s*,\s*len-(\d+)\)", re.IGNORECASE)
# EasyMorph if(isempty([Col]),'fallback', EXPR)
_RE_IF_ISEMPTY = re.compile(
    r"if\(isempty\(\[([^\]]+)\]\)\s*,\s*'([^']*)'\s*,\s*(.+)\)",
    re.IGNORECASE,
)
# EasyMorph if(FIND([Col],'-')=0,'Missing',LEFT([Col], LEN([Col])-FIND([Col],'-')))
_RE_IF_FIND_LEFT = re.compile(
    r"if\(FIND\(\[([^\]]+)\]\s*,\s*'([^']*)'\)\s*=\s*0\s*,\s*'([^']*)'\s*,\s*"
    r"LEFT\(\[([^\]]+)\]\s*,\s*LEN\(\[([^\]]+)\]\)\s*-\s*FIND\(\[([^\]]+)\]\s*,\s*'([^']*)'\)\)\)",
    re.IGNORECASE,
)
def _parse_expression_template(template: str) -> Any:
    """Décode un template ``{expression_v1:<JSON>}`` ; lève ``ExpressionError`` si mal formé."""
    if not template.endswith("}"):
        raise ExpressionError("Unterminated expression_v1 template", 0)
    try:
        return json.loads(template[len("{expression_v1:") : -1])
    except (ValueError, RecursionError) as error:
        raise ExpressionError("Invalid expression_v1 JSON", 0) from error
def _resolve_dynamic_submacro(
    template: str,
    row: pd.Series | dict[str, Any],
    *,
    context: str | Callable[[], str] = "",
    observer: Callable[[dict[str, Any]], None] | None = None,
    cache: _EvalCache | None = None,
) -> str:
    """Résout un template de sous-macro dynamique.

    Exemples :
      {dynamic: [BU3_BU5_ShortName]}
      {dynamic: [Desk] & ' vs ' & Left([Mnemo_External_Party_FM],3)}
      {dynamic: RIGHT([Mnemo_External_Party_FM], len-3)}
      {dynamic: [BU3_BU5_ShortName] & ' ' & [Desk]}
      {dynamic: if(isempty([Col]),'Missing', EXPR)}
      {dynamic: if(FIND([Col],'-')=0,'Missing',LEFT([Col], LEN([Col])-FIND([Col],'-')))}
    """
    if template.startswith("{expression_v1:"):
        try:
            ast = _parse_expression_template(template) if cache is None else cache.template_ast(template)
            if cache is not None:
                value = cache.evaluate(ast, row, observer)
            else:
                value = evaluate_expression(ast, row) if observer is None else evaluate_expression(ast, row, observer=observer)
            if type(value) is not str:
                raise ExpressionError("String expression required for submacro", ast["position"], "evaluation")
            return value
        except ExpressionError as error:
            text = _context_text(context)
            if not text:
                raise
            raise ExpressionError(f"{text}: {error.message}", error.position, error.kind) from error
    if not template.startswith("{dynamic:"):
        return template
    # Extraire l'expression entre {dynamic: … }
    expr = template[len("{dynamic:") :].rstrip("}").strip()
    # Handle if(FIND([Col],'-')=0,'Missing',LEFT([Col], LEN([Col])-FIND([Col],'-')))
    m_find = _RE_IF_FIND_LEFT.match(expr)
    if m_find:
        col = m_find.group(1)
        sep = m_find.group(2)
        fallback = m_find.group(3)
        val = _cell_str(row.get(col))
        pos = val.find(sep)
        if pos < 0:
            return fallback
        return val[:pos]
    # Handle if(isempty([Col]),'fallback', EXPR)
    m_empty = _RE_IF_ISEMPTY.match(expr)
    if m_empty:
        col = m_empty.group(1)
        fallback = m_empty.group(2)
        inner_expr = m_empty.group(3).strip()
        val = _cell_str(row.get(col))
        if not val:
            return fallback if fallback else _DEFAULT_CATEGORY
        # Recursively resolve the inner expression
        return _resolve_dynamic_submacro("{dynamic: " + inner_expr + "}", row)
    # Découper sur les « & » (séparateur de concaténation EasyMorph)
    parts = [p.strip() for p in expr.split("&")]
    resolved_parts: list[str] = []
    for part in parts:
        # Littéral entre quotes : 'xxx'
        if part.startswith("'") and part.endswith("'"):
            resolved_parts.append(part[1:-1])
            continue
        # LEFT([Col], N)
        m_left = _RE_LEFT.search(part)
        if m_left:
            col_name = m_left.group(1)
            length = int(m_left.group(2))
            val = _cell_str(row.get(col_name))
            resolved_parts.append(val[:length])
            continue
        # RIGHT([Col], len-N)
        m_right = _RE_RIGHT_LEN.search(part)
        if m_right:
            col_name = m_right.group(1)
            skip = int(m_right.group(2))
            val = _cell_str(row.get(col_name))
            resolved_parts.append(val[skip:] if len(val) > skip else val)
            continue
        # Simple [Col] reference
        m_col = _RE_COLUMN_REF.search(part)
        if m_col:
            col_name = m_col.group(1)
            resolved_parts.append(_cell_str(row.get(col_name)))
            continue
        # Fallback : texte brut
        resolved_parts.append(part)
    return "".join(resolved_parts)
# ──────────────────────────────────────────────────────────────────────────
# Point d'entrée
# ──────────────────────────────────────────────────────────────────────────
def _split_rules(
    rules: list[dict[str, Any]],
    default_category: str = _DEFAULT_CATEGORY,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Sépare les règles en deux groupes (logique EasyMorph 2 passes).

    - **pass1_rules** : règles ayant macro ET submacro (``macro_only`` absent ou False).
    - **pass2_rules** : règles macro-only (``macro_only=True``).

    Chaque groupe est trié par ``rule_id`` croissant.

    Un avertissement signale les règles ``macro_only`` portant une sous-macro
    non vide et différente de ``default_category``` : cette valeur est ignorée.
    Dans EasyMorph, la passe 2 correspond aux règles sans formule de sous-macro ;
    une telle valeur peut donc indiquer une désynchronisation JSON/Excel.
    """
    pass1: list[dict[str, Any]] = []
    pass2: list[dict[str, Any]] = []
    for r in rules:
        if r.get("macro_only", False) and r.get("submacro_only", False):
            raise ValueError(f"Categorization rule {r['rule_id']}: macro_only and submacro_only are mutually exclusive")
        ast_fields = ("macro_assignment_expression", "submacro_assignment_expression")
        if "assignment_expression_version" in r or any(field in r for field in ast_fields):
            from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import validate_expression
            if type(r.get("assignment_expression_version")) is not int or r["assignment_expression_version"] != 1:
                raise ExpressionError(
                    f"Categorization rule {r['rule_id']}: assignment_expression_version must be integer 1", 0, "unsupported"
                )
            for field in ast_fields:
                if field in r:
                    validate_expression(r[field])
            if r.get("submacro_only") and "macro_assignment_expression" in r:
                raise ValueError(f"Categorization rule {r['rule_id']}: submacro_only cannot have a macro assignment")
            if r.get("macro_only") and "submacro_assignment_expression" in r:
                raise ValueError(f"Categorization rule {r['rule_id']}: macro_only cannot have a submacro assignment")
        if r.get("macro_only", False):
            pass2.append(r)
        else:
            pass1.append(r)
    pass1.sort(key=lambda r: r["rule_id"])
    pass2.sort(key=lambda r: r["rule_id"])
    # Signaler une sous-macro qui ne sera pas évaluée en passe 2.
    for r in pass2:
        sub = r.get("submacro_category", "")
        if sub and sub != default_category:
            _logger.warning(
                "Rule %d is macro_only but has submacro_category=%r — submacro will be ignored in Pass 2",
                r["rule_id"],
                sub,
            )
    return pass1, pass2
def _dimension_candidate(
    rule: dict[str, Any],
    row: dict[str, Any],
    dimension: str,
    context: str | Callable[[], str],
    *,
    observer: Callable[[dict[str, Any]], None] | None = None,
    cache: _EvalCache | None = None,
) -> str | None:
    """Evaluate a full assignment when present, otherwise preserve legacy semantics.

    ``context`` peut être un texte ou un appelable construisant le texte uniquement en cas d'erreur.
    """
    if dimension == "macro" and rule.get("submacro_only"):
        return None
    expression_field = f"{dimension}_assignment_expression"
    if expression_field in rule:
        try:
            if cache is not None:
                value = cache.evaluate(rule[expression_field], row, observer)
            else:
                value = (
                    evaluate_expression(rule[expression_field], row)
                    if observer is None
                    else evaluate_expression(rule[expression_field], row, observer=observer)
                )
            if type(value) is not str:
                raise ExpressionError(
                    "String expression required for category assignment", rule[expression_field]["position"], "evaluation"
                )
            return value
        except ExpressionError as error:
            raise ExpressionError(f"{_context_text(context)} ({dimension}): {error.message}", error.position, error.kind) from error
    conditions = rule.get("conditions", []) + rule.get(f"{dimension}_conditions", [])
    extra: dict[str, Any] = {}
    if observer is not None:
        extra["observer"] = observer
    if cache is not None:
        extra["cache"] = cache
    if not _rule_matches(row, conditions, context=context, **extra):
        return None
    value = rule[f"{dimension}_category"]
    return _resolve_dynamic_submacro(value, row, context=context, **extra) if dimension == "submacro" else value
class _RuleObserverFailure(BaseException):
    def __init__(self, error: BaseException) -> None:
        self.error = error
def _audit_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
class _RuleAuditObserver:
    """Persist bounded traces and exact writes; immutable proposals stay proposals.

    Ranks follow actual rule/row/dimension execution within each stage. UUIDs
    avoid collision if the transform is invoked twice within the same run.
    """
    def __init__(self, runtime: Any, positions: list[int], default_category: str) -> None:
        self.runtime = runtime
        self.positions = positions
        self.default_category = default_category
        self.ranks: dict[str, int] = {}
        self.invocation_id = uuid4().hex
        self.pending: dict[str, list[dict[str, Any]]] = {}
        self.pending_bytes: dict[str, int] = {}
        self.decisions: list[dict[str, Any]] = []
        self.decision_bytes = 0
        self.order = 0
        self.last_evaluation_id: str | None = None
        self.producer_counts: dict[str, int] = {}
        self.assignments: dict[tuple[int, str], dict[str, Any]] = {}
        self.direct_proofs: dict[tuple[int, str], tuple[str, str]] = {}
        self.ai_latest: dict[int, dict[str, Any]] = {}
        self.ai_resources: dict[str, tuple[str, str]] = {}
        self.history_pairs: dict[str, set[tuple[str, str]]] = {}
        self.history_rows: dict[str, list[dict[str, Any]]] = {}
        self.history_snapshot: str | None = None
        self.service_observer: Any | None = None
        self.last_rule_resource: tuple[bytes, str, str] | None = None
        self.stage_sequence = 0
        self.stage_states: dict[int, dict[str, str | None]] = {}
        self.row_stages: dict[int, list[dict[str, Any]]] = {}
        # True only for runs that include the ML stage: keeps the historical AI rank (4) for every other run.
        self.ml_ranked = False
        # Rule evaluations that proposed nothing, kept compact in memory (5 unsigned ints each) and written
        # once per row inside its audit-row-stages@2 resource, see app.domain.audit_rule_misses.
        self.miss_items: dict[int, array] = {}
        self.miss_operands: dict[int, dict[int, dict[str, dict[str, Any]]]] = {}
        self.miss_stages: list[str] = []
        self.miss_stage_by_name: dict[str, int] = {}
        self.miss_rules: list[dict[str, Any]] = []
        self.miss_rule_by_ref: dict[str, int] = {}
        self.miss_traces: list[list[dict[str, Any]]] = []
        self.miss_trace_by_key: dict[bytes, int] = {}
    def stage_boundary(
        self,
        stage: str,
        macros: list[str],
        submacros: list[str],
        eligible: list[bool],
        reasons: list[str],
        entry_reasons: list[str],
        executed: list[bool],
        macro_conflicts: list[bool],
        submacro_conflicts: list[bool],
    ) -> None:
        for idx, (macro, submacro) in enumerate(zip(macros, submacros, strict=True)):
            after = {
                "macro": macro if macro not in ("", self.default_category) else None,
                "sous_macro": submacro if submacro not in ("", self.default_category) else None,
            }
            # Kept in memory and written once per row by flush_row_stages: one resource per row,
            # not one file per row and stage.
            self.row_stages.setdefault(idx, []).append(
                {
                    "sequence": self.stage_sequence,
                    "stage": stage,
                    "before": self.stage_states.get(idx, {"macro": None, "sous_macro": None}),
                    "after": after,
                    "eligible": eligible[idx],
                    "executed": executed[idx],
                    "entry_reason": entry_reasons[idx],
                    "outcome_reason": reasons[idx] or "no_residual_reason",
                    "conflicts": {"macro": macro_conflicts[idx], "sous_macro": submacro_conflicts[idx]},
                }
            )
            self.stage_states[idx] = after
        self.stage_sequence += 1
    def flush_row_stages(self) -> None:
        """Write the accumulated observations: one ``audit-row-stages@2`` resource per row, in row order.

        A row resource carries the stage boundaries and, under ``rule_misses``, the rule evaluations of that row
        that proposed nothing; they are resolved against one ``audit-rule-miss-dictionary@1`` resource.
        """
        row_stages, self.row_stages = self.row_stages, {}
        miss_items, self.miss_items = self.miss_items, {}
        miss_operands, self.miss_operands = self.miss_operands, {}
        dictionary_ref = self.flush_miss_dictionary() if miss_items else None
        for idx in sorted(row_stages.keys() | miss_items.keys()):
            document: dict[str, Any] = {
                "schema_version": "audit-row-stages@2",
                "execution_id": self.runtime.execution_id,
                "invocation_id": self.invocation_id,
                "row_uid": self.row_uid(idx),
                "stages": row_stages.get(idx, []),
            }
            if idx in miss_items:
                flat = miss_items[idx]
                width = audit_rule_misses.ITEM_WIDTH
                document["rule_misses"] = {
                    "version": audit_rule_misses.ROW_MISSES_VERSION,
                    "dictionary_ref": dictionary_ref,
                    "items": [list(flat[start : start + width]) for start in range(0, len(flat), width)],
                    "operands": {str(stage_index): operands for stage_index, operands in sorted(miss_operands[idx].items())},
                }
            self.runtime.store.add_resource(_audit_json(document))
    def flush_miss_dictionary(self) -> str:
        """Store the stages, rules and test traces shared by the compact rule evaluations, then reset them."""
        dictionary = {
            "schema_version": audit_rule_misses.DICTIONARY_VERSION,
            "execution_id": self.runtime.execution_id,
            "invocation_id": self.invocation_id,
            "stages": self.miss_stages,
            "rules": self.miss_rules,
            "traces": self.miss_traces,
        }
        self.miss_stages, self.miss_stage_by_name = [], {}
        self.miss_rules, self.miss_rule_by_ref = [], {}
        self.miss_traces, self.miss_trace_by_key = [], {}
        return self.runtime.store.add_resource(_audit_json(dictionary))
    def parent(
        self,
        idx: int,
        dimension: str,
        stage: str,
        kind: str,
        value: str | None,
        reason: str,
        context_ref: str | None,
        *,
        failed: bool = False,
    ) -> str:
        evaluation_id = uuid4().hex
        rank = self.ranks.get(stage, 0)
        self.ranks[stage] = rank + 1
        self.write_records(
            "evaluation",
            (
                {
                    "execution_id": self.runtime.execution_id,
                    "evaluation_id": evaluation_id,
                    "row_uid": self.row_uid(idx),
                    "etape_id": stage,
                    "etape_rang": 3 if kind == "historique" else 4 if kind == "ml" else 5 if self.ml_ranked else 4,
                    "etape_type": kind,
                    "strategie": "manual_entries_categorization",
                    "strategie_version": "decision-observation@1",
                    "rang": rank,
                    "dimension": dimension,
                    "statut": "erreur" if failed else "proposee" if value is not None else "non_applicable",
                    "champs_proposes": [dimension] if value is not None else [],
                    "champs_attribues": [],
                    "macro_proposee": value if dimension == "macro" else None,
                    "sous_macro_proposee": value if dimension == "sous_macro" else None,
                    "raison": reason,
                    "contexte_ref": context_ref,
                },
            ),
        )
        return evaluation_id
    def capture_history(self, source: str, keys: list[str], macros: list[Any], submacros: list[Any]) -> None:
        if source not in self.runtime.sources:
            raise RuntimeError("audit history source is not declared")
        previous_ref = None
        for position, (key, macro, submacro) in enumerate(zip(keys, macros, submacros, strict=True)):
            pair = (_clean_q1_value(macro), _clean_q1_value(submacro))
            row = {
                "schema_version": "audit-history-row@1",
                "source": source,
                "original_position": position,
                "key": key,
                "macro": pair[0],
                "sous_macro": pair[1],
                "row_uid": self.runtime.row_uid(source, position),
            }
            row["previous_ref"] = previous_ref
            previous_ref = self.runtime.store.add_resource(_audit_json(row))
            if key and all(pair):
                self.history_pairs.setdefault(key, set()).add(pair)
                self.history_rows.setdefault(key, []).append(
                    {"row_uid": row["row_uid"], "source": source, "macro": pair[0], "sous_macro": pair[1]}
                )
        self.history_snapshot = self.runtime.store.add_resource(
            _audit_json(
                {
                    "schema_version": "audit-history-snapshot@1",
                    "source": source,
                    "population": "before_business_filters",
                    "chronology_verified": False,
                    "captured_file_ref": self.runtime.sources[source].captured_file_ref,
                    "normalisation_version": "q1-cell-str@1",
                    "last_row_ref": previous_ref,
                    "row_count": len(keys),
                }
            )
        )
    def history(self, idx: int, key: str, imposed_macro: str | None, values: tuple[str, str] | None, available: bool) -> None:
        pairs = self.history_pairs.get(key, set())
        candidates = {pair[1] for pair in pairs if pair[0] == imposed_macro} if imposed_macro is not None else pairs
        resolution = "retenue" if values is not None else "ambigue" if len(candidates) > 1 else "unique" if candidates else "aucune"
        snapshot = self.history_snapshot
        for dimension in ("sous_macro",) if imposed_macro is not None else ("macro", "sous_macro"):
            value = values[0 if dimension == "macro" else 1] if values is not None else None
            evaluation_id = self.parent(
                idx, dimension, "q1", "historique", value, "history_lookup" if available else "history_unavailable", snapshot
            )
            proof_ref = self.runtime.store.add_resource(
                _audit_json(
                    {
                        "schema_version": "audit-history-selection@1",
                        "snapshot_ref": snapshot,
                        "key": key,
                        "imposed_macro": imposed_macro,
                        "resolution": resolution,
                        "candidate_count": len(candidates),
                        "candidate_population_ref": snapshot,
                        "selected": values,
                        "matched_rows": [
                            row for row in self.history_rows.get(key, []) if imposed_macro is None or row["macro"] == imposed_macro
                        ],
                    }
                )
            )
            self.write_records(
                "evaluation_historique",
                (
                    {
                        "execution_id": self.runtime.execution_id,
                        "evaluation_id": evaluation_id,
                        "critere": "key_macro" if imposed_macro is not None else "key_pair",
                        "normalisation_version": "q1-cell-str@1",
                        "cle_rapprochement": key or None,
                        "snapshot_ref": snapshot,
                        "snapshot_version": "unknown",
                        "snapshot_empreinte": snapshot.split("/")[-1].removesuffix(".bin") if snapshot else None,
                        "nombre_correspondances": len(candidates),
                        "ecritures_references": [proof_ref],
                        "resolution": resolution,
                        "politique_selection": "unique_qualified_category",
                        "preuve_retenue_ref": proof_ref if value is not None else None,
                    },
                ),
            )
            if value is not None:
                self.direct_proofs[idx, dimension] = (evaluation_id, "Q1")
                self.event(
                    "direct_assignment",
                    row_uid=self.row_uid(idx),
                    dimension=dimension,
                    evaluation_id=evaluation_id,
                    value=value,
                    stage="q1",
                )
    def ai_observer(self) -> Any:
        from app.services.ai.categorization_arbitration_service import ArbitrationObserver
        if self.service_observer is not None:
            return self.service_observer
        def resource(payload: dict[str, Any]) -> None:
            if len(payload["content"]) > self.runtime.store.limits.resource_bytes:
                raise RuntimeError("audit AI resource byte budget exceeded")
            content = payload["content"].encode("utf-8")
            ref = self.runtime.store.add_resource(content)
            self.ai_resources[payload["resource_id"]] = (ref, payload["sha256"])
            self.event("ai_resource", resource_id=payload["resource_id"], role=payload["role"], ref=ref, sha256=payload["sha256"])
        def event(payload: dict[str, Any]) -> None:
            ref = self.runtime.store.add_resource(_audit_json({"schema_version": "audit-ai-service-event@1", "payload": payload}))
            self.event("ai_service_event", ref=ref, event=payload["event"])
            if payload["event"] != "row_result":
                return
            idx = payload["row_id"]
            previous = self.ai_latest.pop(idx, None)
            if previous is not None:
                for evaluation_id in previous["proofs"].values():
                    self.ai_child(evaluation_id, previous["payload"], previous["ref"], "erreur")
            dimensions = ("sous_macro",) if payload["mode"] == "submacro_only" else ("macro", "sous_macro")
            proofs = {}
            for dimension in dimensions:
                value = payload.get("proposed_macro" if dimension == "macro" else "proposed_submacro")
                proofs[dimension] = self.parent(
                    idx,
                    dimension,
                    "ai",
                    "ia",
                    value,
                    "ai_attempt",
                    ref,
                    failed=payload["outcome"] in {"invoke_error", "parse_error", "unexpected_error"},
                )
            self.ai_latest[idx] = {"payload": payload, "ref": ref, "proofs": proofs}
        self.service_observer = ArbitrationObserver(on_event=event, on_resource=resource, capture_id=self.invocation_id)
        return self.service_observer
    def ml_decision(
        self,
        idx: int,
        trace: dict[str, Any],
        decision: dict[str, Any] | None,
        threshold: float,
        model_id: str,
        model_sha256: str | None,
        taxonomy_sha256: str | None,
        imposed: str | None = None,
    ) -> None:
        """Persist the frozen-model proof for one row: parent per dimension, ML child, direct assignment when accepted."""
        candidates = [{key: item[key] for key in ("macro", "submacro", "score")} for item in trace.get("candidates", [])[:3]]
        top = candidates[0] if candidates else None
        accepted = decision is not None
        outcome = "acceptee" if accepted else "rejetee" if top is not None else "abstention"
        score_kind = trace.get("score_kind") or "uncalibrated_joint"
        for dimension in ("sous_macro",) if imposed is not None else ("macro", "sous_macro"):
            value = (top["macro"] if dimension == "macro" else top["submacro"]) if top is not None else None
            evaluation_id = self.parent(idx, dimension, "ml", "ml", value, "ml_decision" if accepted else "ml_below_threshold", None)
            self.write_records(
                "evaluation_ml",
                (
                    {
                        "execution_id": self.runtime.execution_id,
                        "evaluation_id": evaluation_id,
                        "modele_id": model_id,
                        "modele_empreinte": model_sha256,
                        "taxonomie_empreinte": taxonomy_sha256,
                        "seuil": float(threshold),
                        "confiance": float(top["score"]) if top is not None else None,
                        "type_score": score_kind,
                        "candidats_json": _audit_json(candidates).decode(),
                        "decision": outcome,
                    },
                ),
            )
            if decision is not None:
                self.direct_proofs[idx, dimension] = (evaluation_id, "ML")
                self.event(
                    "direct_assignment",
                    row_uid=self.row_uid(idx),
                    dimension=dimension,
                    evaluation_id=evaluation_id,
                    value=decision["macro"] if dimension == "macro" else decision["submacro"],
                    stage="ml",
                )
    def ai_child(self, evaluation_id: str, payload: dict[str, Any], ref: str, decision: str) -> None:
        resources = payload.get("resource_refs", {})
        def digest(role: str) -> str:
            resource_id = resources.get(role)
            if resource_id in self.ai_resources:
                return self.ai_resources[resource_id][1]
            marker_ref = self.runtime.store.add_resource(_audit_json({"schema_version": "audit-unavailable-resource@1", "role": role}))
            self.event("unavailable_resource", role=role, ref=marker_ref, complete=False)
            return marker_ref.split("/")[-1].removesuffix(".bin")
        score = payload.get("score_value")
        issue = (
            "erreur"
            if payload["outcome"] in ("invoke_error", "parse_error", "unexpected_error")
            else "invalide"
            if payload["outcome"] != "returned"
            else "succes"
        )
        self.write_records(
            "evaluation_ia",
            (
                {
                    "execution_id": self.runtime.execution_id,
                    "evaluation_id": evaluation_id,
                    "fournisseur": payload.get("provider") or "unknown",
                    "modele": payload.get("model") or "unknown",
                    "modele_version": payload.get("model_version"),
                    "prompt_version": payload.get("prompt_version") or "unknown",
                    "prompt_empreinte": digest("system_prompt"),
                    "contexte_empreinte": digest("context"),
                    "ressources_empreinte": sha256(_audit_json(resources)).hexdigest(),
                    "appel_passerelle_ref": ref,
                    "tentative": len(payload.get("attempt_path", [])) + 1,
                    "lot_ref": ref,
                    "seuil": payload["confidence_threshold"],
                    "confiance": float(score) if score is not None and payload.get("score_status") == "known" else None,
                    "issue_technique": issue,
                    "proposition_assainie_json": _audit_json(payload).decode(),
                    "decision": decision,
                },
            ),
        )
    def ai_decision(self, idx: int, accepted: bool, macro: str, submacro: str, completion: bool, technical_failure: bool) -> None:
        observation = self.ai_latest.pop(idx, None)
        if observation is None:
            self.event("ai_observation_missing", row_uid=self.row_uid(idx), complete=False)
            return
        decision = "acceptee" if accepted else "erreur" if technical_failure else "rejetee"
        for dimension, evaluation_id in observation["proofs"].items():
            self.ai_child(evaluation_id, observation["payload"], observation["ref"], decision)
            self.event(
                "ai_decision",
                row_uid=self.row_uid(idx),
                dimension=dimension,
                evaluation_id=evaluation_id,
                decision=decision,
                service_ref=observation["ref"],
                stage="ai",
            )
            if accepted:
                self.direct_proofs[idx, dimension] = (evaluation_id, "AI")
                self.event(
                    "direct_assignment",
                    row_uid=self.row_uid(idx),
                    dimension=dimension,
                    evaluation_id=evaluation_id,
                    value=macro if dimension == "macro" else submacro,
                    stage="ai",
                )
    def write_records(self, table: str, records: Iterable[dict[str, Any]]) -> None:
        for record in records:
            size = len(_audit_json(record))
            if self.pending.get(table) and (
                len(self.pending[table]) >= self.runtime.store.limits.batch_rows
                or self.pending_bytes[table] + size > self.runtime.store.limits.batch_bytes
            ):
                self.flush_table(table)
            self.pending.setdefault(table, []).append(record)
            self.pending_bytes[table] = self.pending_bytes.get(table, 0) + size
            if self.pending_bytes[table] >= self.runtime.store.limits.batch_bytes:
                self.flush_table(table)
    def flush_table(self, table: str) -> None:
        records = self.pending.pop(table, [])
        self.pending_bytes.pop(table, None)
        if records:
            self.runtime.store.write_records(table, (record for record in records))
    def event(self, kind: str, **fields: Any) -> None:
        event = {
            "kind": kind,
            "execution_id": self.runtime.execution_id,
            "invocation_id": self.invocation_id,
            "order": self.order,
            **fields,
        }
        self.order += 1
        size = len(_audit_json(event)) + 1
        if self.decisions and (
            len(self.decisions) >= self.runtime.store.limits.batch_rows
            or self.decision_bytes + size + 64 > self.runtime.store.limits.resource_bytes
        ):
            self.flush_events()
        self.decisions.append(event)
        self.decision_bytes += size
        if self.decision_bytes + 64 > self.runtime.store.limits.resource_bytes:
            self.flush_events()
    def flush_events(self) -> None:
        if self.decisions:
            self.runtime.store.add_resource(_audit_json({"schema_version": "audit-rule-decisions@1", "events": self.decisions}))
            self.decisions = []
            self.decision_bytes = 0
    def flush(self) -> None:
        for table in tuple(self.pending):
            self.flush_table(table)
        self.flush_events()
    def row_uid(self, idx: int) -> str:
        return self.runtime.row_uid("synthese_od", self.positions[idx])
    def artifact(self, stage: str, dimension: str, key: str, value: str) -> str:
        return sha256(_audit_json([self.invocation_id, stage, dimension, key, value])).hexdigest()
    def contribution(self, stage: str, dimension: str, idx: int, key: str, value: str) -> None:
        artifact = self.artifact(stage, dimension, key, value)
        self.producer_counts[artifact] = self.producer_counts.get(artifact, 0) + 1
        self.write_records(
            "lignage",
            (
                {
                    "execution_id": self.runtime.execution_id,
                    "lien_id": f"candidate-{self.last_evaluation_id}",
                    "etape_id": stage,
                    "artifact_id": artifact,
                    "result_uid": artifact,
                    "row_uid_source": self.row_uid(idx),
                    "evaluation_id": self.last_evaluation_id,
                    "dimension": dimension,
                    "nature": "candidat",
                },
            ),
        )
    def resolve(self, stage: str, dimension: str, idx: int, key: str, values: dict[str, int]) -> None:
        first_value = next(iter(values), "")
        resolution = "conflict" if len(values) > 1 else "unique" if first_value else "empty" if values else "no_candidate"
        self.event(
            "resolution", stage=stage, dimension=dimension, row_uid=self.row_uid(idx), resolution=resolution, candidate_count=len(values)
        )
        if resolution != "unique":
            return
        value = next(iter(values))
        artifact = self.artifact(stage, dimension, key, value)
        assignment = {
            "assignment_id": sha256(_audit_json([artifact, self.row_uid(idx), self.order])).hexdigest(),
            "artifact_id": artifact,
            "stage": stage,
            "dimension": dimension,
            "row_uid": self.row_uid(idx),
            "value": value,
        }
        self.assignments[idx, dimension] = assignment
        self.event("assignment", **assignment, producer_count=self.producer_counts[artifact])
    def withdraw(self, idx: int, dimension: str, reason: str) -> None:
        previous = self.assignments.pop((idx, dimension), None)
        direct = self.direct_proofs.pop((idx, dimension), None)
        if direct is not None:
            self.event("direct_withdrawal", row_uid=self.row_uid(idx), dimension=dimension, evaluation_id=direct[0], reason=reason)
        if previous is not None:
            self.event("withdrawal", **previous, reason=reason)
    def finish_reduction(self, stage: str) -> None:
        self.flush()
        targets: dict[str, list[dict[str, Any]]] = {}
        for assignment in self.assignments.values():
            if assignment["stage"] == stage:
                targets.setdefault(assignment["artifact_id"], []).append(assignment)
        # Read persisted contributions once, in bounded batches, without reevaluation.
        directory = self.runtime.store.staging_path / "lignage"
        part_count = sum(1 for _ in directory.glob("*.parquet"))
        def propagation_records():
            for part in range(part_count):
                with pq.ParquetFile(directory / f"part-{part:08d}.parquet") as reader:
                    for batch in reader.iter_batches(batch_size=self.runtime.store.limits.batch_rows):
                        for producer in batch.to_pylist():
                            if producer["nature"] != "candidat" or producer["etape_id"] != stage:
                                continue
                            for target in targets.get(producer["artifact_id"], ()):
                                yield {
                                    **producer,
                                    "lien_id": sha256(_audit_json([producer["lien_id"], target["assignment_id"]])).hexdigest(),
                                    "result_uid": target["assignment_id"],
                                    "row_uid_cible": target["row_uid"],
                                    "nature": "contribution" if producer["row_uid_source"] == target["row_uid"] else "propagation_key",
                                }
        if targets:
            self.runtime.store.write_records("lignage", propagation_records())
        self.producer_counts.clear()
    def final_references(self, macros: list[str], submacros: list[str], origins: tuple[list[str], list[str]]) -> None:
        for dimension, values, source in (("macro", macros, origins[0]), ("sous_macro", submacros, origins[1])):
            for idx, value in enumerate(values):
                assignment = self.assignments.get((idx, dimension))
                direct = self.direct_proofs.get((idx, dimension))
                available = assignment is not None and assignment["value"] == value and value not in ("", self.default_category)
                status = (
                    direct[1].lower()
                    if direct
                    else "rules"
                    if available
                    else "unresolved_history"
                    if source[idx] == "Q1"
                    else "unresolved_ai"
                    if source[idx] == "AI"
                    else "preexisting"
                    if source[idx] == "PREEXISTING"
                    else "no_rule_proof"
                )
                self.event(
                    "final",
                    dimension=dimension,
                    row_uid=self.row_uid(idx),
                    value=value,
                    proof_status=status,
                    assignment_id=assignment["assignment_id"] if available and assignment is not None else None,
                    artifact_id=assignment["artifact_id"] if available and assignment is not None else None,
                    evaluation_id=direct[0] if direct else None,
                    stage="q1"
                    if direct and direct[1] == "Q1"
                    else "ml"
                    if direct and direct[1] == "ML"
                    else "ai"
                    if direct
                    else assignment["stage"]
                    if available and assignment is not None
                    else None,
                    complete=False,
                )
        self.flush()
    def results(self, macros: list[str], submacros: list[str], origins: tuple[list[str], list[str]], total_rows: int) -> None:
        admitted = set(self.positions)
        for position in range(total_rows):
            if position not in admitted:
                row_uid = self.runtime.row_uid("synthese_od", position)
                self.write_records(
                    "resultat",
                    (
                        {
                            "execution_id": self.runtime.execution_id,
                            "row_uid": row_uid,
                            "result_uid": sha256(_audit_json([self.invocation_id, "final", row_uid])).hexdigest(),
                            "statut": "exclue",
                        },
                    ),
                )
        for idx, (macro, submacro) in enumerate(zip(macros, submacros, strict=True)):
            record: dict[str, Any] = {"execution_id": self.runtime.execution_id, "row_uid": self.row_uid(idx)}
            record["result_uid"] = sha256(_audit_json([self.invocation_id, "final", self.row_uid(idx)])).hexdigest()
            count = 0
            for dimension, value, origin, prefix in (
                ("macro", macro, origins[0][idx], "macro"),
                ("sous_macro", submacro, origins[1][idx], "sous_macro"),
            ):
                category = value if value not in ("", self.default_category) else None
                count += category is not None
                direct = self.direct_proofs.get((idx, dimension))
                assignment = self.assignments.get((idx, dimension))
                record[f"{prefix}_automatique"] = category
                record[f"{prefix}_origine"] = (
                    (
                        direct[1]
                        if direct
                        else "RULE"
                        if assignment
                        else "PREEXISTING"
                        if origin == "PREEXISTING"
                        else "UNRESOLVED_PROVENANCE"
                    )
                    if category is not None
                    else None
                )
                record[f"{prefix}_evaluation_id"] = direct[0] if category is not None and direct else None
                record[f"{prefix}_etape_id"] = (
                    ("q1" if direct[1] == "Q1" else "ml" if direct[1] == "ML" else "ai")
                    if direct
                    else assignment["stage"]
                    if assignment
                    else None
                )
                self.event(
                    "result_provenance",
                    row_uid=self.row_uid(idx),
                    result_uid=record["result_uid"],
                    dimension=dimension,
                    evaluation_id=direct[0] if category is not None and direct else None,
                    assignment_id=assignment["assignment_id"] if category is not None and assignment else None,
                    complete=False,
                )
            record["statut"] = "decidee" if count == 2 else "partielle" if count else "non_decidee"
            self.write_records("resultat", (record,))
        self.flush()
    def rule_resource(self, rule: dict[str, Any]) -> tuple[bytes, str, str]:
        """Content, reference and digest of the rule as evaluated now; a changed definition is stored again."""
        content = _audit_json({"schema_version": "audit-rule@1", "rule": rule})
        cached = self.last_rule_resource
        if cached is not None and cached[0] == content:
            return cached
        resource = (content, self.runtime.store.add_resource(content), sha256(content).hexdigest())
        self.last_rule_resource = resource
        return resource
    def candidate(self, rule: dict[str, Any], row: dict[str, Any], dimension: str, context: str, idx: int, stage: str) -> str | None:
        if dimension == "macro" and rule.get("submacro_only"):
            return _dimension_candidate(rule, row, dimension, context)
        events: list[dict[str, Any]] = []
        encoded_events: list[bytes] = []
        size = 2
        def observe(event: dict[str, Any]) -> None:
            nonlocal size
            try:
                encoded = _audit_json(event)
                size += len(encoded) + 1
                if size > self.runtime.store.limits.resource_bytes:
                    raise RuntimeError("audit rule trace byte budget exceeded")
                events.append(event)
                encoded_events.append(encoded)
            except BaseException as failure:
                raise _RuleObserverFailure(failure) from failure
        rank = self.ranks.get(stage, 0)
        self.ranks[stage] = rank + 1
        content, rule_ref, digest = self.rule_resource(rule)
        error = False
        try:
            value = _dimension_candidate(rule, row, dimension, context, observer=observe)
        except _RuleObserverFailure as failure:
            raise failure.error
        except (ExpressionError, ValueError, KeyError, TypeError):
            error = True
            self.record(
                rule, dimension, idx, stage, rank, uuid4().hex, rule_ref, content, events, None, error, self.operands(rule, row, dimension)
            )
            self.flush()
            raise
        if value is None or value == self.default_category:
            self.record_miss(rule, row, dimension, idx, stage, rank, rule_ref, digest, events, encoded_events)
            return value
        evaluation_id = uuid4().hex
        self.last_evaluation_id = evaluation_id
        self.record(
            rule, dimension, idx, stage, rank, evaluation_id, rule_ref, content, events, value, error, self.operands(rule, row, dimension)
        )
        return value
    def operands(self, rule: dict[str, Any], row: dict[str, Any], dimension: str) -> dict[str, dict[str, Any]]:
        return {
            column: {"present": column in row, "value": _cell_str(row.get(column))}
            for column in audit_rule_misses.rule_columns(rule, dimension)
        }
    def record_miss(
        self,
        rule: dict[str, Any],
        row: dict[str, Any],
        dimension: str,
        idx: int,
        stage: str,
        rank: int,
        rule_ref: str,
        digest: str,
        events: list[dict[str, Any]],
        encoded_events: list[bytes],
    ) -> None:
        """Keep an evaluation that proposed nothing as one compact item of the row, see ``app.domain.audit_rule_misses``."""
        try:
            stage_index = self.miss_stage_by_name[stage]
        except KeyError:
            stage_index = self.miss_stage_by_name[stage] = len(self.miss_stages)
            self.miss_stages.append(stage)
        rule_index = self.miss_rule_by_ref.get(rule_ref)
        if rule_index is None:
            rule_index = self.miss_rule_by_ref[rule_ref] = len(self.miss_rules)
            self.miss_rules.append(
                {
                    "rule_id": str(rule["rule_id"]),
                    "regle_version": "unknown",
                    "regle_empreinte": digest,
                    "rule_ref": rule_ref,
                    "columns": {
                        "macro": audit_rule_misses.rule_columns(rule, "macro"),
                        "sous_macro": audit_rule_misses.rule_columns(rule, "submacro"),
                    },
                }
            )
        trace_key = b"[" + b",".join(encoded_events) + b"]"
        trace_index = self.miss_trace_by_key.get(trace_key)
        if trace_index is None:
            trace_index = self.miss_trace_by_key[trace_key] = len(self.miss_traces)
            self.miss_traces.append(events)
        audit_dimension = "macro" if dimension == "macro" else "sous_macro"
        items = self.miss_items.get(idx)
        if items is None:
            items = self.miss_items[idx] = array("I")
        items.extend((stage_index, rank, rule_index, trace_index, 0 if audit_dimension == "macro" else 1))
        stage_operands = self.miss_operands.setdefault(idx, {}).setdefault(stage_index, {})
        for column in self.miss_rules[rule_index]["columns"][audit_dimension]:
            if column not in stage_operands:
                stage_operands[column] = {"present": column in row, "value": _cell_str(row.get(column))}
    def record(
        self,
        rule: dict[str, Any],
        dimension: str,
        idx: int,
        stage: str,
        rank: int,
        evaluation_id: str,
        rule_ref: str,
        content: bytes,
        events: list[dict[str, Any]],
        value: str | None,
        error: bool,
        operands: dict[str, Any],
    ) -> None:
        audit_dimension = "macro" if dimension == "macro" else "sous_macro"
        proposed = value is not None and value != self.default_category and not error
        self.write_records(
            "evaluation",
            (
                {
                    "execution_id": self.runtime.execution_id,
                    "evaluation_id": evaluation_id,
                    "row_uid": self.runtime.row_uid("synthese_od", self.positions[idx]),
                    "etape_id": stage,
                    "etape_rang": 2 if stage == "rules_pass2" else 1,
                    "etape_type": "regles",
                    "strategie": "manual_entries_categorization",
                    "strategie_version": "rule-invocation@1",
                    "rang": rank,
                    "dimension": audit_dimension,
                    "statut": "erreur" if error else "proposee" if proposed else "non_applicable",
                    "champs_proposes": [audit_dimension] if proposed else [],
                    "champs_attribues": [],
                    "macro_proposee": value if proposed and dimension == "macro" else None,
                    "sous_macro_proposee": value if proposed and dimension == "submacro" else None,
                    "raison": "invocation_error" if error else "candidate_before_reduction" if proposed else "no_candidate",
                    "contexte_ref": rule_ref,
                },
            ),
        )
        self.write_records(
            "evaluation_regle",
            (
                {
                    "execution_id": self.runtime.execution_id,
                    "evaluation_id": evaluation_id,
                    "regle_id": str(rule["rule_id"]),
                    "regle_version": "unknown",
                    "regle_empreinte": sha256(content).hexdigest(),
                    "passe": stage,
                    "dimension": audit_dimension,
                    "condition_ref": rule_ref,
                    "tests_executes_json": _audit_json({"schema_version": "rule-trace@1", "events": events}).decode(),
                    "valeurs_avant_json": _audit_json({"schema_version": "audit-rule-operands@1", "columns": operands}).decode(),
                },
            ),
        )
class _ColumnCache:
    """Colonnes normalisées par ``_cell_str`` (identique à ``row.get`` puis ``_cell_str``), factorisées une fois par passe.

    Une colonne absente donne ``""`` pour chaque ligne, comme le chemin ligne à ligne.
    """
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self._columns: dict[Any, tuple[np.ndarray, list[str]]] = {}
    def factorized(self, column: Any) -> tuple[np.ndarray, list[str]]:
        cached = self._columns.get(column)
        if cached is None:
            index: dict[str, int] = {}
            uniques: list[str] = []
            codes = np.empty(len(self._rows), dtype=np.intp)
            for position, row in enumerate(self._rows):
                text = _cell_str(row.get(column))
                code = index.get(text)
                if code is None:
                    code = index[text] = len(uniques)
                    uniques.append(text)
                codes[position] = code
            cached = self._columns[column] = (codes, uniques)
        return cached
def _legacy_conditions_mask(conditions: Any, columns: _ColumnCache, size: int) -> np.ndarray | None:
    """ET de conditions legacy évaluées par valeur distincte de colonne via ``_evaluate_condition``.

    Retourne ``None`` si une condition n'est pas strictement legacy ou si son évaluation échouerait
    (opérateur inconnu, clé manquante, type inattendu) : l'appelant retombe alors sur le chemin ligne
    à ligne, qui conserve l'ordre et les messages d'erreur d'origine.
    """
    mask = np.ones(size, dtype=bool)
    for cond in conditions:
        if "expression_version" in cond or "expression" in cond:
            return None
        codes, uniques = columns.factorized(cond["column"])
        op, expected = cond["op"], cond["value"]
        table = np.fromiter((_evaluate_condition(unique, op, expected) for unique in uniques), dtype=bool, count=len(uniques))
        mask &= table[codes]
    return mask
def _compile_vectorized_rule(
    rule: dict[str, Any],
    dimensions: tuple[str, ...],
    columns: _ColumnCache,
    eligible_flags: np.ndarray,
) -> dict[str, np.ndarray] | None:
    """Masques booléens par dimension (lignes éligibles où la règle produit une catégorie), ou ``None``.

    ``None`` pour toute règle hors du périmètre strictement legacy (AST, assignments, conditions
    inattendues) : elle reste évaluée ligne à ligne. Le masque de la dimension absente de ``dimensions``
    ou exclue (macro d'une règle ``submacro_only``) n'est pas produit.
    """
    try:
        active = [dimension for dimension in dimensions if not (dimension == "macro" and rule.get("submacro_only"))]
        if any(f"{dimension}_assignment_expression" in rule for dimension in active):
            return None
        size = len(eligible_flags)
        common = _legacy_conditions_mask(rule.get("conditions", []), columns, size)
        if common is None:
            return None
        common &= eligible_flags
        masks: dict[str, np.ndarray] = {}
        for dimension in active:
            extra = _legacy_conditions_mask(rule.get(f"{dimension}_conditions", []), columns, size)
            if extra is None:
                return None
            masks[dimension] = common & extra
        return masks
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
def _referenced_columns(ast: dict[str, Any]) -> tuple[str, ...]:
    """Colonnes lues par un AST (toutes branches comprises), triées : la valeur de la formule ne dépend que d'elles."""
    names: set[str] = set()
    pending = [ast]
    while pending:
        node = pending.pop()
        kind = node["type"]
        if kind == "column":
            names.add(node["value"])
        elif kind == "unary":
            pending.append(node["operand"])
        elif kind == "binary":
            pending.extend((node["left"], node["right"]))
        elif kind == "membership":
            pending.extend((node["value"], *node["items"]))
        elif kind == "call":
            pending.extend(node["args"])
    return tuple(sorted(names))
class _GroupedRows:
    """Lignes éligibles d'une passe, regroupées par combinaison distincte des valeurs lues par une formule.

    Deux cellules vont dans le même groupe si l'interpréteur les voit identiques : même valeur après
    ``_cell_value`` et même type (``1``, ``1.0`` et ``True`` restent distincts). Une cellule non hachable
    ou une colonne absente lève une exception : l'appelant retombe alors sur le ligne à ligne.
    """
    def __init__(self, rows: list[dict[str, Any]], positions: np.ndarray) -> None:
        self.rows = rows
        self.positions = positions
        self._codes: dict[str, np.ndarray] = {}
        self._groups: dict[tuple[str, ...], tuple[list[int], np.ndarray]] = {}
    def _column_codes(self, column: str) -> np.ndarray:
        codes = self._codes.get(column)
        if codes is None:
            index: dict[tuple[type, Any], int] = {}
            codes = np.empty(len(self.positions), dtype=np.int64)
            for slot, position in enumerate(self.positions.tolist()):
                value = _cell_value(self.rows[position][column])
                codes[slot] = index.setdefault((type(value), value), len(index))
            self._codes[column] = codes
        return codes
    def groups(self, columns: tuple[str, ...]) -> tuple[list[int], np.ndarray]:
        """Ligne représentante (première ligne) de chaque groupe, et groupe de chaque ligne éligible."""
        cached = self._groups.get(columns)
        if cached is None:
            combined = np.zeros(len(self.positions), dtype=np.int64)
            for column in columns:
                codes = self._column_codes(column)
                # Codes < nombre de lignes : le produit tient dans un int64.
                combined = np.unique(combined * (int(codes.max()) + 1) + codes, return_inverse=True)[1].reshape(-1)
            _, first, inverse = np.unique(combined, return_index=True, return_inverse=True)
            cached = self._groups[columns] = (self.positions[first].tolist(), inverse.reshape(-1))
        return cached
def _leaf_values(node: dict[str, Any], slots: np.ndarray, grouped: _GroupedRows, cache: _EvalCache) -> np.ndarray:
    """Valeurs d'un nœud sur les lignes éligibles ``slots`` : l'interpréteur l'évalue une fois par combinaison
    distincte des colonnes qu'il lit (sur une ligne quelconque de la combinaison, qui lui donne les mêmes cellules)."""
    representatives, inverse = grouped.groups(_referenced_columns(node))
    codes = inverse[slots]
    values = np.empty(len(representatives), dtype=object)
    for group in np.flatnonzero(np.bincount(codes, minlength=len(representatives))).tolist():
        values[group] = cache.evaluate(node, grouped.rows[representatives[group]])
    return values[codes]
def _node_truth(node: dict[str, Any], slots: np.ndarray, grouped: _GroupedRows, cache: _EvalCache) -> np.ndarray:
    """Booléen d'un nœud sur ``slots`` ; ``and``/``or`` n'évaluent leur droite que sur les lignes qui l'atteignent."""
    if not len(slots):
        return np.zeros(0, dtype=bool)
    kind = node["type"]
    if kind == "binary" and node["op"] in ("and", "or"):
        truth = _node_truth(node["left"], slots, grouped, cache)
        pending = truth if node["op"] == "and" else ~truth
        truth[pending] = _node_truth(node["right"], slots[pending], grouped, cache)
        return truth
    if kind == "unary" and node["op"] == "not":
        return ~_node_truth(node["operand"], slots, grouped, cache)
    values = _node_values(node, slots, grouped, cache)
    if set(map(type, values)) != {bool}:
        raise ExpressionError("Boolean required; no implicit conversion", node["position"], "evaluation")
    return values.astype(bool)
def _node_values(node: dict[str, Any], slots: np.ndarray, grouped: _GroupedRows, cache: _EvalCache) -> np.ndarray:
    """Valeurs d'un nœud sur ``slots`` (tableau d'objets), avec la paresse de l'interpréteur : chaque branche d'un
    ``if`` n'est évaluée que sur les lignes qui la prennent. Toute erreur est propagée."""
    if not len(slots):
        return np.empty(0, dtype=object)
    kind = node["type"]
    if kind == "call" and node["name"] == "if":
        condition, yes, no = node["args"]
        chosen = _node_truth(condition, slots, grouped, cache)
        values = np.empty(len(slots), dtype=object)
        values[chosen] = _node_values(yes, slots[chosen], grouped, cache)
        values[~chosen] = _node_values(no, slots[~chosen], grouped, cache)
        return values
    if (kind == "binary" and node["op"] in ("and", "or")) or (kind == "unary" and node["op"] == "not"):
        return np.array(_node_truth(node, slots, grouped, cache).tolist(), dtype=object)
    return _leaf_values(node, slots, grouped, cache)
def _assignment_values(rule: dict[str, Any], dimension: str, grouped: _GroupedRows, cache: _EvalCache) -> np.ndarray:
    """Valeur de l'affectation ``dimension`` de la règle pour chaque ligne éligible (tableau d'objets).

    La formule entière est d'abord validée, comme au ligne à ligne. ``if``/``and``/``or``/``not`` sont répartis
    entre les lignes ; les autres nœuds sont évalués par l'interpréteur une fois par combinaison distincte des
    colonnes qu'ils lisent, puis recopiés sur les lignes de la combinaison. Toute erreur est propagée.
    """
    ast = rule[f"{dimension}_assignment_expression"]
    if id(ast) not in cache.validated:
        validate_expression(ast)
        cache.validated.add(id(ast))
    values = _node_values(ast, np.arange(len(grouped.positions)), grouped, cache)
    if len(values) and set(map(type, values)) != {str}:
        raise ExpressionError("String expression required for category assignment", ast["position"], "evaluation")
    return values
def _vectorized_assignments(
    rule: dict[str, Any], dimensions: tuple[str, ...], grouped: _GroupedRows, cache: _EvalCache
) -> dict[str, np.ndarray] | None:
    """Affectations d'une règle du mapping évaluées par colonne, ou ``None`` pour le ligne à ligne.

    ``None`` si une dimension active n'a pas d'affectation, si une évaluation échoue (le ligne à ligne
    reproduit alors l'erreur à sa place exacte) ou si l'échantillon recalculé ligne à ligne diffère.
    """
    active = [dimension for dimension in dimensions if not (dimension == "macro" and rule.get("submacro_only"))]
    if not active or any(f"{dimension}_assignment_expression" not in rule for dimension in active):
        return None
    try:
        values = {dimension: _assignment_values(rule, dimension, grouped, cache) for dimension in active}
        size = len(grouped.positions)
        context = _RuleContext(rule["rule_id"])
        for slot in np.unique(np.linspace(0, size - 1, num=min(size, _SHADOW_SAMPLE)).astype(np.int64)).tolist():
            position = int(grouped.positions[slot])
            context.idx = position
            for dimension in active:
                if _dimension_candidate(rule, grouped.rows[position], dimension, context, cache=cache) != values[dimension][slot]:
                    _logger.warning(
                        "Categorization rule %s, row %d (%s): l'évaluation par colonne diffère, règle évaluée ligne à ligne",
                        rule["rule_id"],
                        position,
                        dimension,
                    )
                    return None
    except Exception:
        return None
    return values
def _evaluate_pass(
    df: pd.DataFrame,
    rules: list[dict[str, Any]],
    eligible_mask: list[bool],
    result_macro: list[str],
    result_submacro: list[str],
    result_rule_id: list[int | None],
    result_conflict: list[bool],
    result_macro_conflict: list[bool],
    result_submacro_conflict: list[bool],
    default_category: str,
    *,
    macro_only_pass: bool = False,
    hit_collector: RuleHitCollector | None = None,
    lookup_mask: list[bool] | None = None,
    audit_observer: _RuleAuditObserver | None = None,
    applied_categories: tuple[list[str], list[str]] | None = None,
) -> None:
    """Évalue tous les candidats avant unicité Key et lookup, sans mutation du contexte.

    **Logique « toutes les règles appliquées, puis dédup + unicité »** :

    Pour chaque ligne éligible, **toutes** les règles sont parcourues
    indépendamment.  Chaque règle qui matche produit une paire
    ``(Key, catégorie)``.  Les résultats sont dédupliqués :

    Tous les candidats sont dédupliqués par Key, sans réduction préalable
    par ligne. Un conflit conserve la valeur d'entrée et marque les cibles.
    Les masques de production et de lookup peuvent être distincts.

    **Évaluation unifiée** (DIFF-M3 intentionnel) :
    EasyMorph utilise 2 tables séparées (``Add_Macro_Category`` et
    ``Add_SubMacro_Category``) pour évaluer les dimensions macro et
    submacro.  Le Python unifie les 2 en une seule passe : chaque règle
    produit des résultats dans les sets ``line_macros`` et
    ``line_submacros`` séparés, ce qui est fonctionnellement équivalent
    aux 2 tables EasyMorph.  L'indépendance des dimensions est garantie
    par les ``macro_conditions``/``submacro_conditions`` qui reproduisent
    la séparation des formules, et par le fait que chaque dimension a ses
    propres sets et son propre contrôle d'unicité par Key.

    **Conditions asymétriques** (DIFF-C1 résolu) :
    Si une règle contient ``macro_conditions`` ou ``submacro_conditions``,
    ces conditions supplémentaires s'ajoutent aux ``conditions`` communes
    pour qualifier la macro ou la submacro respectivement.  Ceci permet
    de reproduire fidèlement les cas où les formules EasyMorph de macro
    et submacro ont des conditions différentes.

    Parameters
    ----------
    result_macro_conflict:
        Drapeau de conflit macro intra-ligne ou inter-lignes par ``Key``.
    result_submacro_conflict:
        Drapeau de conflit sous-macro intra-ligne ou inter-lignes par ``Key``.
    macro_only_pass:
        En passe 2, aucune sous-macro ni aucun conflit sous-macro n'est modifié.
        Une macro attribuée en passe 2 n'efface pas les conflits de passe 1.
    hit_collector:
        Optionnel. Reçoit, pour chaque règle ayant un hit sur une ligne
        éligible, la macro et la submacro produites (``None`` si la dimension
        n'a pas de hit). N'influence pas le résultat.
    """
    targets = eligible_mask if lookup_mask is None else lookup_mask
    keys = [str(key) for key in df["Key"].tolist()] if "Key" in df.columns else [str(idx) for idx in range(len(df))]
    dimensions = ("macro",) if macro_only_pass else ("macro", "submacro")
    audit_stage = "rules_pass2" if macro_only_pass else "rules_pass1"
    candidates: dict[str, dict[str, dict[str, int]]] = {dimension: {} for dimension in dimensions}
    rows = cast(list[dict[str, Any]], df.to_dict("records"))
    reporter = progress.current()
    step = f"data_transformation/{audit_stage}"
    reporter.start(step, total=len(rules) * sum(1 for flag in eligible_mask if flag), unit="evaluations", label=_PASS_LABELS[audit_stage])
    pending_evaluations = 0
    def bump(count: int) -> None:
        # Même suite de paquets que l'avancement ligne à ligne : un `advance` de _PROGRESS_BATCH à chaque seuil franchi.
        nonlocal pending_evaluations
        pending_evaluations += count
        while pending_evaluations >= _PROGRESS_BATCH:
            reporter.advance(step, _PROGRESS_BATCH)
            pending_evaluations -= _PROGRESS_BATCH
    def keep_candidate(dimension: str, idx: int, rid: int, value: str, produced: dict[str, str | None]) -> None:
        values = candidates[dimension].setdefault(keys[idx], {})
        values[value] = min(rid, values.get(value, rid))
        # Empty participates in uniqueness but cannot supply a lookup or hit.
        if value:
            produced[dimension] = value
    eval_cache = _EvalCache()
    # Chemin rapide : sans audit (qui doit tracer chaque échec de condition), les règles purement « legacy »
    # sont évaluées par colonne ; les autres (AST) restent évaluées ligne à ligne.
    columns = _ColumnCache(rows) if audit_observer is None and _VECTORIZED_RULES_ENABLED else None
    eligible_flags = np.fromiter(eligible_mask, dtype=bool, count=len(eligible_mask))
    eligible_count = int(eligible_flags.sum())
    # Formules du mapping (affectations complètes) : une évaluation par combinaison distincte des colonnes lues.
    eligible_positions = np.flatnonzero(eligible_flags)
    eligible_rows = eligible_positions.tolist()
    grouped = _GroupedRows(rows, eligible_positions) if columns is not None and eligible_count else None
    for rule in rules:
        rid = rule["rule_id"]
        masks = _compile_vectorized_rule(rule, dimensions, columns, eligible_flags) if columns is not None and eligible_count else None
        if masks is not None:
            bump(eligible_count)
            context = _RuleContext(rid)
            matched = np.zeros(len(rows), dtype=bool)
            for mask in masks.values():
                matched |= mask
            for idx in np.flatnonzero(matched).tolist():
                context.idx = idx
                produced: dict[str, str | None] = {"macro": None, "submacro": None}
                for dimension in dimensions:
                    dimension_mask = masks.get(dimension)
                    if dimension_mask is None or not dimension_mask[idx]:
                        continue
                    value = rule[f"{dimension}_category"]
                    if dimension == "submacro":
                        value = _resolve_dynamic_submacro(value, rows[idx], context=context, cache=eval_cache)
                    if value is None or value == default_category:
                        continue
                    keep_candidate(dimension, idx, rid, value, produced)
                if hit_collector is not None and any(value is not None for value in produced.values()):
                    hit_collector.record(2 if macro_only_pass else 1, idx, RuleHit(rule_id=rid, **produced))
            continue
        assignments = _vectorized_assignments(rule, dimensions, grouped, eval_cache) if grouped is not None else None
        if assignments is not None:
            bump(eligible_count)
            selected = np.zeros(eligible_count, dtype=bool)
            for column_values in assignments.values():
                selected |= column_values != default_category
            for slot in np.flatnonzero(selected).tolist():
                idx = eligible_rows[slot]
                produced = {"macro": None, "submacro": None}
                for dimension, column_values in assignments.items():
                    value = column_values[slot]
                    if value != default_category:
                        keep_candidate(dimension, idx, rid, value, produced)
                if hit_collector is not None and any(value is not None for value in produced.values()):
                    hit_collector.record(2 if macro_only_pass else 1, idx, RuleHit(rule_id=rid, **produced))
            continue
        row_context = _RuleContext(rid)
        for idx, row in enumerate(rows):
            if not eligible_mask[idx]:
                continue
            bump(1)
            produced = {"macro": None, "submacro": None}
            row_context.idx = idx
            for dimension in dimensions:
                value = (
                    _dimension_candidate(rule, row, dimension, row_context, cache=eval_cache)
                    if audit_observer is None
                    else audit_observer.candidate(
                        rule,
                        row,
                        dimension,
                        f"Categorization rule {rid}, row {idx}",
                        idx,
                        "rules_pass2" if macro_only_pass else "rules_pass1",
                    )
                )
                if value is None or value == default_category:
                    continue
                keep_candidate(dimension, idx, rid, value, produced)
                if audit_observer is not None:
                    audit_observer.contribution(audit_stage, "macro" if dimension == "macro" else "sous_macro", idx, keys[idx], value)
            if hit_collector is not None and any(value is not None for value in produced.values()):
                hit_collector.record(2 if macro_only_pass else 1, idx, RuleHit(rule_id=rid, **produced))
    if pending_evaluations:
        reporter.advance(step, pending_evaluations)
    reporter.finish(step)
    for dimension, results, conflicts in (
        ("macro", result_macro, result_macro_conflict),
        ("submacro", result_submacro, result_submacro_conflict),
    ):
        if dimension not in dimensions:
            continue
        for idx, key in enumerate(keys):
            if not targets[idx]:
                continue
            values = candidates[dimension].get(key, {})
            if len(values) > 1:
                conflicts[idx] = True
                result_conflict[idx] = True
            elif len(values) == 1:
                value, rid = next(iter(values.items()))
                if value:
                    results[idx] = value
                    if applied_categories is not None:
                        applied_categories[0 if dimension == "macro" else 1][idx] = value
                    if dimension == "macro":
                        result_rule_id[idx] = rid
            if audit_observer is not None:
                audit_observer.resolve(audit_stage, "macro" if dimension == "macro" else "sous_macro", idx, key, values)
    if audit_observer is not None:
        audit_observer.finish_reduction(audit_stage)
def _evaluate_submacro_completion(
    df: pd.DataFrame,
    pass1_rules: list[dict[str, Any]],
    completion_mask: list[bool],
    result_macro: list[str],
    result_submacro: list[str],
    result_conflict: list[bool],
    result_submacro_conflict: list[bool],
    default_category: str,
    hit_collector: RuleHitCollector,
    *,
    audit_observer: _RuleAuditObserver | None = None,
) -> list[int | None]:
    """Complète la sous-macro des lignes de complétion par les règles de passe 1.

    Seules les règles dont ``macro_category`` égale la macro déjà imposée à la
    ligne sont retenues. La macro n'est jamais modifiée. Une ligne qui
    produit 2+ sous-macros distinctes reste ``Missing`` (conflit). L'unicité
    par ``Key`` est vérifiée uniquement entre les lignes de complétion.

    Retourne, par ligne, l'identifiant de la règle ayant fourni la sous-macro
    (``None`` si non complétée).
    """
    n = len(df)
    pending = [idx for idx in range(n) if completion_mask[idx]]
    rule_ids: list[int | None] = [None] * n
    if not pending:
        return rule_ids
    line_submacros: list[dict[str, int]] = [{} for _ in range(n)]
    rows_as_dicts: list[dict[str, Any]] = [{str(col): value for col, value in row.items()} for row in df.to_dict("records")]
    eval_cache = _EvalCache()
    for rule in pass1_rules:
        if rule.get("submacro_only"):
            continue
        rid = rule["rule_id"]
        macro = rule["macro_category"]
        context = _RuleContext(rid, " (submacro completion)")
        for idx in pending:
            if result_macro[idx] != macro:
                continue
            row = rows_as_dicts[idx]
            context.idx = idx
            submacro = (
                _dimension_candidate(rule, row, "submacro", context, cache=eval_cache)
                if audit_observer is None
                else audit_observer.candidate(rule, row, "submacro", context(), idx, "rules_submacro_completion")
            )
            if submacro is None or not submacro.strip() or submacro == default_category:
                continue
            line_submacros[idx].setdefault(submacro, rid)
            if audit_observer is not None:
                audit_observer.contribution("rules_submacro_completion", "sous_macro", idx, str(idx), submacro)
            hit_collector.record(1, idx, RuleHit(rule_id=rid, macro=None, submacro=submacro))
    for idx in pending:
        submacros = line_submacros[idx]
        if len(submacros) == 1:
            submacro, rid = next(iter(submacros.items()))
            result_submacro[idx] = submacro
            rule_ids[idx] = rid
        elif len(submacros) > 1:
            result_conflict[idx] = True
            result_submacro_conflict[idx] = True
        if audit_observer is not None:
            audit_observer.resolve("rules_submacro_completion", "sous_macro", idx, str(idx), submacros)
    if audit_observer is not None:
        audit_observer.finish_reduction("rules_submacro_completion")
    if "Key" in df.columns:
        keys = [str(key) for key in df["Key"].tolist()]
        key_submacros: dict[str, set[str]] = {}
        for idx in pending:
            if result_submacro[idx] != default_category:
                key_submacros.setdefault(keys[idx], set()).add(result_submacro[idx])
        conflict_keys = {key for key, submacros in key_submacros.items() if len(submacros) > 1}
        for idx in pending:
            if keys[idx] in conflict_keys:
                result_submacro[idx] = default_category
                rule_ids[idx] = None
                result_conflict[idx] = True
                result_submacro_conflict[idx] = True
                if audit_observer is not None:
                    audit_observer.withdraw(idx, "sous_macro", "completion_key_conflict")
    if audit_observer is not None:
        audit_observer.flush()
    return rule_ids
def _clean_q1_value(value: Any) -> str:
    """Normalise une valeur Q-1 ; retourne "" si elle est non qualifiée."""
    text = _cell_str(value)
    if text.lower() in _Q1_SENTINEL_VALUES:
        return ""
    return text
def _q1_keys(df: pd.DataFrame, key_columns: list[str]) -> list[str]:
    """Joint les composants normalisés par ``|`` ; clé vide si l'un manque."""
    if not key_columns or not all(col in df.columns for col in key_columns):
        return [""] * len(df)
    keys = []
    for values in df[key_columns].itertuples(index=False, name=None):
        components = [_cell_str(value) for value in values]
        keys.append("|".join(components) if all(components) else "")
    return keys
def _build_q1_mapping(q1_df: pd.DataFrame | None, q1_key_columns: list[str] | None = None) -> dict[str, tuple[str, str]]:
    """Construit ``clé Q-1 -> (macro, submacro)`` depuis l'historique.

    La clé utilise ``AlternativeKey`` par défaut, ou ``q1_key_columns``.
    Ignore les lignes dont la macro ou la submacro n'est pas qualifiée.
    Une clé associée à plusieurs couples distincts est ambiguë : elle est
    exclue du mapping (aucune reprise automatique).
    """
    mapping, _ambiguous_keys = _build_q1_mapping_with_stats(q1_df, q1_key_columns)
    return mapping
def _build_q1_mapping_with_stats(
    q1_df: pd.DataFrame | None, q1_key_columns: list[str] | None = None
) -> tuple[dict[str, tuple[str, str]], frozenset[str]]:
    """Comme ``_build_q1_mapping`` et retourne les clés ambiguës exclues."""
    if q1_df is None or q1_df.empty:
        return {}, frozenset()
    key_columns = [Q1_KEY_COL] if q1_key_columns is None else q1_key_columns
    required = {*key_columns, Q1_MACRO_COL, Q1_SUBMACRO_COL}
    if not required.issubset(q1_df.columns):
        return {}, frozenset()
    candidates: dict[str, set[tuple[str, str]]] = {}
    for key_value, macro_value, submacro_value in zip(
        _q1_keys(q1_df, key_columns),
        q1_df[Q1_MACRO_COL].tolist(),
        q1_df[Q1_SUBMACRO_COL].tolist(),
        strict=True,
    ):
        key = _cell_str(key_value)
        macro = _clean_q1_value(macro_value)
        submacro = _clean_q1_value(submacro_value)
        if not key or not macro or not submacro:
            continue
        candidates.setdefault(key, set()).add((macro, submacro))
    mapping = {key: next(iter(pairs)) for key, pairs in candidates.items() if len(pairs) == 1}
    ambiguous_keys = frozenset(key for key, pairs in candidates.items() if len(pairs) > 1)
    return mapping, ambiguous_keys
def _apply_q1_resolution(
    df: pd.DataFrame,
    q1_mapping: dict[str, tuple[str, str]],
    default_category: str,
    eligible_mask: list[bool],
    q1_key_columns: list[str] | None = None,
) -> tuple[list[bool], list[str], list[str], list[str]]:
    """Reprend les qualifications Q-1 sur les lignes éligibles uniquement.

    Retourne ``(resolved_mask, macro, submacro, rationale)`` alignés sur ``df``.
    Une ligne exclue par ``eligible_mask`` n'est jamais reprise.
    """
    n = len(df)
    resolved = [False] * n
    macros = [default_category] * n
    submacros = [default_category] * n
    rationales = [""] * n
    key_columns = [Q1_KEY_COL] if q1_key_columns is None else q1_key_columns
    if not q1_mapping:
        return resolved, macros, submacros, rationales
    for idx, raw_key in enumerate(_q1_keys(df, key_columns)):
        key = _cell_str(raw_key)
        pair = q1_mapping.get(key)
        if pair is None or not eligible_mask[idx]:
            continue
        resolved[idx] = True
        macros[idx], submacros[idx] = pair
        rationales[idx] = f"Q-1 history reused via key {key}."
    return resolved, macros, submacros, rationales
def _build_q1_submacro_mapping(q1_df: pd.DataFrame | None, q1_key_columns: list[str] | None = None) -> dict[tuple[str, str], str]:
    """Construit ``(clé Q-1, macro) -> submacro`` depuis l'historique.

    La clé utilise ``AlternativeKey`` par défaut, ou ``q1_key_columns``.
    Utilisé uniquement pour compléter la sous-macro d'une macro déjà imposée.
    Un couple (clé, macro) associé à plusieurs sous-macros est ambigu : exclu.
    """
    key_columns = [Q1_KEY_COL] if q1_key_columns is None else q1_key_columns
    if q1_df is None or not _is_q1_history_available(q1_df, key_columns):
        return {}
    candidates: dict[tuple[str, str], set[str]] = {}
    for key_value, macro_value, submacro_value in zip(
        _q1_keys(q1_df, key_columns),
        q1_df[Q1_MACRO_COL].tolist(),
        q1_df[Q1_SUBMACRO_COL].tolist(),
        strict=True,
    ):
        key = _cell_str(key_value)
        macro = _clean_q1_value(macro_value)
        submacro = _clean_q1_value(submacro_value)
        if not key or not macro or not submacro:
            continue
        candidates.setdefault((key, macro), set()).add(submacro)
    return {pair: next(iter(subs)) for pair, subs in candidates.items() if len(subs) == 1}
def _apply_q1_submacro_completion(
    df: pd.DataFrame,
    mapping: dict[tuple[str, str], str],
    completion_mask: list[bool],
    result_macro: list[str],
    result_submacro: list[str],
    default_category: str,
    q1_key_columns: list[str] | None = None,
) -> list[bool]:
    """Reprend la sous-macro Q-1 sur les lignes de complétion ; la macro reste intacte."""
    resolved = [False] * len(df)
    key_columns = [Q1_KEY_COL] if q1_key_columns is None else q1_key_columns
    if not mapping:
        return resolved
    for idx, raw_key in enumerate(_q1_keys(df, key_columns)):
        if not completion_mask[idx]:
            continue
        submacro = mapping.get((_cell_str(raw_key), result_macro[idx]))
        if submacro is None or submacro == default_category:
            continue
        result_submacro[idx] = submacro
        resolved[idx] = True
    return resolved
def _is_q1_history_available(q1_df: pd.DataFrame, q1_key_columns: list[str] | None = None) -> bool:
    """Vérifie la structure Q-1, sans garantir un couple qualifié pour chaque clé."""
    key_columns = [Q1_KEY_COL] if q1_key_columns is None else q1_key_columns
    required = (*key_columns, Q1_MACRO_COL, Q1_SUBMACRO_COL)
    return bool(key_columns) and not q1_df.empty and all(col in q1_df.columns for col in required)
def _confidence_explanation(score: float, missing_components: list[str], active_conflicts: list[str]) -> tuple[str, str]:
    """Classe le score interne ; toute catégorie manquante ou conflit impose low."""
    if missing_components or active_conflicts:
        reasons = []
        if missing_components:
            reasons.append(f"missing categories: {', '.join(missing_components)}")
        if active_conflicts:
            reasons.append(f"active technical conflict flags: {', '.join(active_conflicts)}")
        return "low", "; ".join(reasons) + "."
    if score >= 0.85:
        return "high", "complete pair without conflict, score >= 0.85."
    if score >= 0.70:
        return "medium", "complete pair without conflict, 0.70 <= score < 0.85."
    return "low", "complete pair without conflict, score < 0.70."
@register("manual_entries_categorization.apply_rules", version="v1")
def apply_rules(
    sources: dict[str, pd.DataFrame],
    *,
    location_apac_entities: list[str] | None = None,
    default_category: str = _DEFAULT_CATEGORY,
    rules_path: str | None = None,
    categorization_rules: list[dict[str, Any]] | None = None,
    enable_ai_fallback: bool = True,
    enable_ai_submacro_completion: bool = True,
    ai_confidence_threshold: float = 0.01,
    ai_batch_size: int = 30,
    ai_llm_model: Any | None = None,
    reevaluate_preexisting: bool | None = None,
    q1_key_columns: list[str] | None = None,
    audit_context: Any | None = None,
    audit_output_link: Callable[[dict[str, Any]], None] | None = None,
    unaudited_link: dict[str, Any] | None = None,
    ml_context: Any | None = None,
    ml_campaign_id: str | None = None,
    ml_prediction_period: str | None = None,
    ml_prediction_date: str | None = None,
    steps: Any | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Catégorise chaque écriture manuelle selon les règles JSON.

    Pipeline en 2 passes reproduisant la logique EasyMorph
    (``IterateAndAppendResults`` → dedup → unicity) :

    **Pass 1** — Règles avec macro ET submacro (``macro_only=false``) :
      toutes les règles sont appliquées indépendamment à toutes les
       lignes éligibles (selon le mode choisi).
      Les résultats sont dédupliqués par (Key, catégorie), puis un
      contrôle d'unicité par ``Key`` est effectué **indépendamment**
      pour la macro et la submacro.

    **Pass 2** — Règles macro-only (``macro_only=true``) :
      mêmes règles d'évaluation, uniquement sur les lignes encore
      « Missing » après Pass 1.  La submacro n'est pas assignée.

    **Reprise Q-1** (après Pass 2) : voir la docstring du module.
    Les lignes reprises ont ``categorization_source="Q1"``, aucun conflit et
    ne sont pas soumises à l'arbitrage IA.

    Le défaut provient de ``Settings.manual_entries_reevaluate_preexisting=True``.
    Toutes les lignes FDI repartent de Missing/Missing. Un résultat complet sans
    conflit remplace le couple initial ; sinon le couple initial est repris pour
    les seules lignes ayant une macro initiale. Avec False, les macros initiales
    sont préservées et leurs sous-macros peuvent être complétées.

    Sources attendues :
      - synthese_od_q1         : (optionnelle) historique Q-1 dédié, colonnes
                                  Macro_Category_Q1, Submacro_Category_Q1 et
                                  colonnes de clé (AlternativeKey par défaut)
      - synthese_od            : détail OD (écritures manuelles)
      - mapping_categorization : mapping Excel (non utilisé directement ici,
                                 les règles sont dans le JSON versionné)

    Paramètres (dépaquetés depuis le JSON du contrôle) :
      - location_apac_entities  : accepté pour la configuration aval ; non utilisé ici
      - default_category        : catégorie par défaut si aucune règle ne matche
      - rules_path              : chemin alternatif vers le JSON de règles (tests)
      - categorization_rules    : règles inline depuis le document versionné
                                  (priorité sur rules_path ; seules les règles
                                   enabled=True sont évaluées)
      - q1_key_columns          : composants de clé présents et non vides des deux
                                  côtés, joints par | ; défaut ["AlternativeKey"],
                                  sans repli sur une autre clé
      - reevaluate_preexisting  : réévaluation indépendante des macros initiales
      - enable_ai_fallback      : active l'arbitrage des résidus et conflits
      - enable_ai_submacro_completion : active la complétion IA à macro imposée
                                  (nécessite enable_ai_fallback)
      - ai_confidence_threshold : seuil historique conservé pour les métriques ;
                                  ne supprime plus une proposition valide
      - ai_batch_size           : taille des lots transmis au service IA
      - ai_llm_model            : modèle transmis au service IA, optionnel
      - audit_context           : runtime latéral facultatif ; admissions et preuves
                                  des invocations, sans assertion de complétude
      - unaudited_link          : sans audit, identité de lecture (execution_id,
                                  capture_id, header_rows, actual_sheet) qui permet
                                  d'écrire le lien de ligne avec les row_uid recalculés
                                  via ``audit_output_link`` ; ignoré avec un audit_context

    Retourne un tuple (DataFrame catégorisé, fdi_stats) où fdi_stats contient :
      - total_rows   : nombre total de lignes dans la source synthese_od
      - fdi_rows     : nombre de lignes conservées dans le périmètre FDI avec
                       une ``Key``, y compris celles non soumises aux règles
      - not_fdi_rows : nombre de lignes hors périmètre FDI (toute valeur autre
                       que FDI normalisée, y compris vide, inconnue ou manquante) ;
                       nom historique conservé pour compatibilité API
      - blank_rows   : lignes FDI sans ``Key``, exclues du résultat
                       (total_rows = fdi_rows + not_fdi_rows + blank_rows)
      - amount_total : somme de ``Net_Amount_Base_Ccy`` des lignes traitées, ou
                       None si la colonne est absente (référence de rapprochement)
      - filtered     : True si le filtre a été appliqué (colonne présente)
      - campaign_summary : couverture, étapes, statistiques Q-1/IA et rule_activity

    ``categorization_confidence`` contient un niveau high/medium/low, pas le
    score numérique interne. Le rationale explicite ce niveau ; une catégorie
    manquante ou un conflit actif impose low, comme le repli sur le préexistant.

    **Filtre FDI** (divergence intentionnelle C1, validée) :
    Si la colonne ``FDI_SCOPE_COL`` (``Department``) est présente, seules les lignes dont
    la valeur est exactement ``FDI_VALUE`` après conversion en chaine, trim
    et passage en majuscules sont conservées dans le périmètre.
    Si la colonne est absente, toutes les lignes restent dans le périmètre FDI.
    L'éligibilité à la catégorisation dépend ensuite des catégories et du mode.

    Ce filtre est propre au pipeline Python et n'existe pas dans le workflow
    EasyMorph.  Cette divergence a été explicitement validée : elle n'est
    pas un oubli mais un choix de design pour exclure les écritures hors
    périmètre FDI avant la catégorisation.

    **Le DataFrame retourné ne contient que les lignes FDI.**  Les lignes
    hors FDI sont exclues du résultat. Les métriques hors FDI sont
    disponibles dans ``fdi_stats`` (second élément du tuple retourné).
    Ne pas réinjecter les lignes hors FDI dans le résultat : cela
    fausserait ``n_rows_out`` (engine.py), ``coverage_pct`` (controls.py)
    et le check ``result.empty`` qui dépendent de ``len(result)``.
    """
    reevaluate_preexisting = resolve_manual_entries_reevaluation(reevaluate_preexisting)
    # Étapes choisies (`categorization_steps`) : sans sélection, le comportement historique est inchangé.
    selection = categorization_steps.parse(steps)
    pass2_selected = selection is None or selection.rules_pass2
    q1_selected = selection is None or selection.q1
    ml_selected = selection is None or selection.ml
    keep_preexisting = selection is None or selection.preexisting
    if selection is not None:
        # Le workflow repart de Missing ; le repli sur le préexistant ne joue que si son étape est cochée.
        reevaluate_preexisting = True
        enable_ai_fallback = enable_ai_fallback and selection.ai
        ml_context = ml_context if ml_selected else None
    proposals: Pass2Proposals | None = None
    df_all = sources["synthese_od"].copy()
    total_rows = len(df_all)
    original_positions = list(range(total_rows)) if audit_context is not None else []
    # --- Filtre FDI ---
    if FDI_SCOPE_COL in df_all.columns:
        fdi_mask = df_all[FDI_SCOPE_COL].astype(str).str.strip().str.upper() == FDI_VALUE.strip().upper()
        df = df_all[fdi_mask].copy()
        if audit_context is not None:
            audit_context.record_admissions(
                "synthese_od",
                (position for position, kept in zip(original_positions, fdi_mask.tolist(), strict=True) if not kept),
                excluded=True,
                reason="not_fdi",
                filter_ref=audit_context.store.add_resource(
                    _audit_json(
                        {
                            "filter": "not_fdi@2",
                            "column": FDI_SCOPE_COL,
                            "included_value": FDI_VALUE,
                            "normalization": "astype(str).str.strip().str.upper()",
                        }
                    )
                ),
            )
            original_positions = [position for position, kept in zip(original_positions, fdi_mask.tolist(), strict=True) if kept]
        fdi_stats: dict[str, Any] = {
            "total_rows": total_rows,
            "fdi_rows": int(fdi_mask.sum()),
            "not_fdi_rows": int((~fdi_mask).sum()),
            "filtered": True,
        }
    else:
        df = df_all
        fdi_stats = {
            "total_rows": total_rows,
            "fdi_rows": total_rows,
            "not_fdi_rows": 0,
            "filtered": False,
        }
    # --- Lignes sans Key : exclues du résultat (la Key est la clé d'unicité des règles) ---
    # Q-1 lit df_all (table complète) et n'est pas affecté.
    blank_rows = 0
    if "Key" in df.columns:
        blank_key_mask = df["Key"].map(_cell_str) == ""
        blank_rows = int(blank_key_mask.sum())
        if audit_context is not None:
            audit_context.record_admissions(
                "synthese_od",
                (position for position, blank in zip(original_positions, blank_key_mask.tolist(), strict=True) if blank),
                excluded=True,
                reason="blank_key",
                filter_ref=audit_context.store.add_resource(
                    _audit_json({"filter": "blank_key@1", "column": "Key", "normalization": "_cell_str"})
                ),
            )
            original_positions = [
                position for position, blank in zip(original_positions, blank_key_mask.tolist(), strict=True) if not blank
            ]
        if blank_rows:
            df = df[~blank_key_mask].copy()
    fdi_stats["fdi_rows"] -= blank_rows
    fdi_stats["blank_rows"] = blank_rows
    fdi_stats["amount_total"] = _amount_total(df)
    audit_observer = None
    if audit_context is not None:
        audit_context.record_admissions("synthese_od", original_positions)
        audit_observer = _RuleAuditObserver(audit_context, original_positions, default_category)
        # Stage boundaries are buffered per row; an aborted run still persists the boundaries observed so far.
        audit_context.register_flush_on_abort(audit_observer.flush_row_stages)
    # Charger les règles — priorité : params inline > fichier séparé (fallback)
    if categorization_rules is not None:
        all_rules: list[dict[str, Any]] = sorted(
            [r for r in categorization_rules if r.get("enabled", True)],
            key=lambda r: r["rule_id"],
        )
    else:
        path = Path(rules_path) if rules_path else _RULES_PATH
        all_rules = _load_rules(path)
    # Séparer les règles en 2 groupes (logique EasyMorph)
    pass1_rules, pass2_rules = _split_rules(all_rules, default_category=default_category)
    # Pin before any rule is evaluated; never invent a campaign identifier.
    ml_summary: dict[str, Any] | None = None
    ml_assistance: dict[int, dict[str, Any]] = {}
    ml_traces: dict[int, dict[str, Any]] = {}
    arbitration_service: Any | None = None
    from app.config import settings
    if ml_context is None and ml_selected and settings.categorization_ml_enabled:
        try:
            campaign_id = ml_campaign_id or getattr(audit_context, "execution_id", None)
            if not isinstance(campaign_id, str) or not campaign_id:
                raise ValueError("Campaign identity unavailable")
            if settings.categorization_ml_storage != "local" or not settings.categorization_ml_root or not settings.is_dev_mode:
                raise ValueError("ML storage unavailable")
            from app.domain.categorization_ml_data import FEATURES, digest
            from app.services.ai.categorization_arbitration_service import OD_CONTEXT_COLUMNS, CategorizationArbitrationService
            from app.services.ai.categorization_ml_context import campaign_context
            from app.services.categorization_ml_registry import Registry
            arbitration_service = CategorizationArbitrationService(
                confidence_threshold=ai_confidence_threshold,
                batch_size=ai_batch_size,
                effective_rules=all_rules,
                defer_knowledge=True,
            )
            ml_context = campaign_context(
                campaign_id,
                arbitration_service.effective_ml_taxonomy(),
                FEATURES,
                Registry(settings.categorization_ml_root),
                rules_hash=digest(
                    {
                        "rules": all_rules,
                        "default_category": default_category,
                        "q1_key_columns": q1_key_columns,
                        "reevaluate_preexisting": reevaluate_preexisting,
                    }
                ),
                llm_context_columns=OD_CONTEXT_COLUMNS,
            )
        except Exception:
            _logger.exception("Categorization ML context unavailable; current workflow retained", exc_info=False)
            ml_summary = {"status": "unavailable", "error_code": "CONTEXT_UNAVAILABLE", "predictions": []}
            arbitration_service = None
    elif ml_context is None and ml_selected and settings.categorization_ml_mode != "off":
        # Frozen bundle on a mounted volume: shadow only, usable outside dev mode, no registry.
        try:
            from app.services.ai.categorization_arbitration_service import CategorizationArbitrationService as _TaxonomyService
            from app.services.categorization_ml_bundle import bundle_context
            use_bundle_taxonomy = settings.categorization_ml_use_bundle_taxonomy
            ml_context = bundle_context(
                settings.categorization_ml_bundle_path,
                None if use_bundle_taxonomy else _TaxonomyService(effective_rules=all_rules, defer_knowledge=True).effective_ml_taxonomy(),
                settings.categorization_ml_bundle_sha256 or None,
                mode=settings.categorization_ml_mode,
                threshold=settings.categorization_ml_confidence_threshold,
                use_bundle_taxonomy=use_bundle_taxonomy,
            )
        except Exception:
            _logger.exception("Categorization ML bundle unavailable; current workflow retained", exc_info=False)
            ml_summary = {"status": "unavailable", "error_code": "CONTEXT_UNAVAILABLE", "predictions": []}
    n = len(df)
    key_columns = [Q1_KEY_COL] if q1_key_columns is None else q1_key_columns
    stages: list[dict[str, Any]] = []
    macro_resolved_by = ["NONE"] * n
    submacro_resolved_by = ["NONE"] * n
    stage_started_at = datetime.now(UTC).isoformat()
    stage_started = time.monotonic()
    def finish_stage(identifier: str, origin: str, eligible: list[bool], reasons: list[str], details: dict[str, Any]) -> None:
        before = stages[-1]["snapshot"] if stages else ([default_category] * n, [default_category] * n)
        snapshot = (result_macro.copy(), result_submacro.copy())
        if selection is not None:
            details = {**details, "selected": selection.as_dict().get(identifier, True)}
        if proposals is not None:
            # Une étape vient de donner une macro à une ligne que la passe 2 proposait : elle la remplace.
            for idx in proposals.settle(result_macro, origin):
                macro_resolved_by[idx] = origin
                if audit_observer is not None:
                    audit_observer.withdraw(idx, "macro", "pass2_replacement")
            snapshot = (proposals.overlay(snapshot[0]), snapshot[1])
        for categories, previous, origins in (
            (snapshot[0], before[0], macro_resolved_by),
            (snapshot[1], before[1], submacro_resolved_by),
        ):
            for idx, (old, new) in enumerate(zip(previous, categories, strict=True)):
                if old == default_category and new != default_category:
                    origins[idx] = origin
                elif old != default_category and new == default_category:
                    origins[idx] = "DISCARDED"
        stages.append(
            {
                "id": identifier,
                "started_at": stage_started_at,
                "ended_at": datetime.now(UTC).isoformat(),
                "duration_s": time.monotonic() - stage_started,
                "eligible": eligible.copy(),
                "reasons": reasons,
                "snapshot": snapshot,
                "details": details,
            }
        )
        if audit_observer is not None:
            if identifier == "rules_pass1":
                entry_reasons = [
                    "reevaluation"
                    if reevaluate_preexisting
                    else "macro_missing"
                    if eligible_pass1[idx]
                    else "imposed_macro_completion"
                    if completion_candidates[idx]
                    else "preexisting_macro_preserved"
                    for idx in range(n)
                ]
                executed = [eligible[idx] and bool(pass1_rules) for idx in range(n)]
            elif identifier == "rules_pass2":
                entry_reasons = [
                    "macro_missing_after_pass1"
                    if eligible[idx]
                    else "outside_initial_scope"
                    if not eligible_pass1[idx]
                    else "macro_present_after_pass1"
                    for idx in range(n)
                ]
                executed = [eligible[idx] and bool(pass2_rules) for idx in range(n)]
            elif identifier == "q1":
                entry_reasons = [
                    "unreliable_macro_after_rules"
                    if q1_eligible[idx]
                    else "imposed_macro_completion"
                    if q1_completion[idx]
                    else "categories_preserved_or_complete"
                    for idx in range(n)
                ]
                executed = eligible.copy()
            elif identifier == "ml":
                entry_reasons = ["ml_residual" if eligible[idx] else "categories_preserved_or_complete" for idx in range(n)]
                executed = eligible.copy()
            elif identifier == "ai":
                entry_reasons = [
                    "ai_disabled"
                    if not enable_ai_fallback
                    else "submitted_submacro_completion"
                    if completion_eligible[idx]
                    else "submitted_residual_or_conflict"
                    if solicited[idx]
                    else "completion_disabled"
                    if completion_residual[idx] and not completion_active
                    else "no_submacro_catalogue"
                    if completion_residual[idx]
                    else "categories_preserved_or_complete"
                    for idx in range(n)
                ]
                executed = solicited.copy()
            else:
                entry_reasons = [
                    "workflow_incomplete_preexisting_fallback"
                    if reevaluate_preexisting and eligible[idx]
                    else "no_preexisting_fallback"
                    if reevaluate_preexisting
                    else "preexisting_preservation"
                    for idx in range(n)
                ]
                executed = eligible.copy()
            audit_observer.stage_boundary(
                identifier,
                snapshot[0],
                snapshot[1],
                eligible,
                reasons,
                entry_reasons,
                executed,
                result_macro_conflict,
                result_submacro_conflict,
            )
    # --- DIFF-M2+M5 : Préserver les catégorisations existantes ---
    # EasyMorph filtre `Entries_To_Categorize` sur Macro_Category="Missing".
    # En mode préservation, les macros déjà renseignées sont préservées,
    # comme le fait le LOOKUP EasyMorph avec
    # `if(isempty([Macro_Category(2)]), [Macro_Category], [Macro_Category(2)])`.
    _SRC_MACRO_COL = "Macro_Category"
    _SRC_SUBMACRO_COL = "Submacro_Category"
    has_existing_macro = _SRC_MACRO_COL in df.columns
    has_existing_submacro = _SRC_SUBMACRO_COL in df.columns
    # Initialiser les résultats à default_category (sera écrasé si match trouvé)
    result_macro: list[str] = [default_category] * n
    result_submacro: list[str] = [default_category] * n
    result_rule_id: list[int | None] = [None] * n
    result_conflict: list[bool] = [False] * n
    result_macro_conflict: list[bool] = [False] * n
    result_submacro_conflict: list[bool] = [False] * n
    rule_macros = [""] * n
    rule_submacros = [""] * n
    q1_applied_macros = [""] * n
    q1_applied_submacros = [""] * n
    ai_macros = [""] * n
    ai_submacros = [""] * n
    def capture_ai_proposal(arb: Any, *, completion: bool = False) -> None:
        if arb.technical_failure:
            return
        macro = "" if completion else _cell_str(arb.macro_category)
        submacro = _cell_str(arb.submacro_category)
        macro = "" if macro == default_category else macro
        submacro = "" if submacro == default_category else submacro
        # An empty/failed response does not supersede the last exploitable proposal.
        if macro or submacro:
            ai_macros[arb.row_id], ai_submacros[arb.row_id] = macro, submacro
    # Éligibilité par défaut : macro Missing, vide ou colonne absente
    # (DIFF-M2 : conformité avec le filtre EasyMorph `Entries_To_Categorize`)
    if has_existing_macro:
        existing_macros = df[_SRC_MACRO_COL].fillna("").astype(str).str.strip().tolist()
        eligible_pass1 = [(m == default_category or m == "") for m in existing_macros]
        # Pré-remplir les résultats avec les valeurs existantes (DIFF-M5)
        for idx in range(n):
            if not eligible_pass1[idx]:
                result_macro[idx] = existing_macros[idx]
    else:
        eligible_pass1 = [True] * n
    if has_existing_submacro:
        existing_submacros = df[_SRC_SUBMACRO_COL].fillna("").astype(str).str.strip().tolist()
        for idx in range(n):
            result_submacro[idx] = existing_submacros[idx] if existing_submacros[idx] else default_category
    # La réévaluation repart de Missing sans utiliser le couple initial
    # comme candidat ; celui-ci reste disponible pour le repli final.
    if reevaluate_preexisting:
        existing_macros = (
            [_cell_str(value) or default_category for value in df[_SRC_MACRO_COL]] if has_existing_macro else [default_category] * n
        )
        existing_submacros = (
            [_cell_str(value) or default_category for value in df[_SRC_SUBMACRO_COL]] if has_existing_submacro else [default_category] * n
        )
        eligible_pass1 = [True] * n
        result_macro = [default_category] * n
        result_submacro = [default_category] * n
    # Masque des lignes déjà catégorisées avant tout traitement (DIFF-M2).
    if audit_observer is not None:
        audit_observer.stage_states = {
            idx: {
                "macro": result_macro[idx] if result_macro[idx] not in ("", default_category) else None,
                "sous_macro": result_submacro[idx] if result_submacro[idx] not in ("", default_category) else None,
            }
            for idx in range(n)
        }
    # Sert à distinguer « préexistant » de « RULE » dans campaign_summary.
    preexisting = (
        [macro != default_category for macro in existing_macros]
        if reevaluate_preexisting
        else [not eligible for eligible in eligible_pass1]
    )
    if not reevaluate_preexisting:
        finish_stage(
            "preexisting",
            "PREEXISTING",
            preexisting,
            ["macro_without_submacro" if preexisting[idx] and result_submacro[idx] == default_category else "" for idx in range(n)],
            {"reconciliation_dimension": "pair"},
        )
    # Complétion des macros préservées, sans les soumettre à la passe principale.
    completion_candidates = [
        not reevaluate_preexisting and preexisting[idx] and result_submacro[idx] == default_category and result_macro[idx] != ""
        for idx in range(n)
    ]
    # --- Pass 1 : règles avec submacro (macro_only=false) ---
    hit_collector = RuleHitCollector()
    stage_started_at = datetime.now(UTC).isoformat()
    stage_started = time.monotonic()
    pass1_context = df.copy()
    if "Macro_Category" not in pass1_context.columns or reevaluate_preexisting:
        pass1_context["Macro_Category"] = result_macro
    if "Submacro_Category" not in pass1_context.columns or reevaluate_preexisting:
        pass1_context["Submacro_Category"] = result_submacro
    _evaluate_pass(
        pass1_context,
        pass1_rules,
        eligible_pass1,
        result_macro,
        result_submacro,
        result_rule_id,
        result_conflict,
        result_macro_conflict,
        result_submacro_conflict,
        default_category,
        hit_collector=hit_collector,
        applied_categories=(rule_macros, rule_submacros),
        **cast(dict[str, Any], {"audit_observer": audit_observer} if audit_observer is not None else {}),
    )
    completion_rule_mask = completion_candidates.copy()
    completion_rule_ids = _evaluate_submacro_completion(
        df,
        pass1_rules,
        completion_rule_mask,
        result_macro,
        result_submacro,
        result_conflict,
        result_submacro_conflict,
        default_category,
        hit_collector,
        **({"audit_observer": audit_observer} if audit_observer is not None else {}),
    )
    completion_rule_resolved = [completion_rule_ids[idx] is not None for idx in range(n)]
    for idx in range(n):
        if completion_rule_resolved[idx]:
            rule_submacros[idx] = result_submacro[idx]
    finish_stage(
        "rules_pass1",
        "RULES_1",
        [eligible_pass1[idx] or completion_rule_mask[idx] for idx in range(n)],
        [
            ("conflict" if result_conflict[idx] else "no_match")
            if (
                eligible_pass1[idx]
                and (result_macro[idx] == default_category or result_submacro[idx] == default_category or result_conflict[idx])
            )
            or (completion_rule_mask[idx] and result_submacro[idx] == default_category)
            else ""
            for idx in range(n)
        ],
        {"reconciliation_dimension": "pair", "rules_count": len(pass1_rules)},
    )
    # --- Pass 2 : règles macro-only, uniquement sur les lignes encore Missing ---
    # macro_only_pass=True → la submacro n'est PAS assignée (conforme à
    # EasyMorph qui n'a pas de table Add_SubMacro_Category en Pass 2).
    stage_started_at = datetime.now(UTC).isoformat()
    stage_started = time.monotonic()
    eligible_pass2 = [pass2_selected and eligible_pass1[idx] and result_macro[idx] == default_category for idx in range(n)]
    # Avec une sélection, la passe 2 écrit à part : Q-1, le ML et l'IA ne la voient pas et peuvent la remplacer.
    held = selection is not None
    p2_macro, p2_rule_id = (result_macro.copy(), result_rule_id.copy()) if held else (result_macro, result_rule_id)
    p2_conflict = result_conflict.copy() if held else result_conflict
    p2_macro_conflict = result_macro_conflict.copy() if held else result_macro_conflict
    if pass2_rules and pass2_selected:
        pass2_context = df.copy()
        pass2_context["Macro_Category"] = result_macro
        pass2_context["Submacro_Category"] = result_submacro
        _evaluate_pass(
            pass2_context,
            pass2_rules,
            eligible_pass2,
            p2_macro,
            result_submacro,
            p2_rule_id,
            p2_conflict,
            p2_macro_conflict,
            result_submacro_conflict,
            default_category,
            macro_only_pass=True,
            hit_collector=hit_collector,
            applied_categories=(rule_macros, rule_submacros),
            **cast(dict[str, Any], {"audit_observer": audit_observer} if audit_observer is not None else {}),
        )
    if held:
        proposals = Pass2Proposals(n, default_category)
        proposals.record(eligible_pass2, p2_macro, p2_rule_id, p2_conflict, p2_macro_conflict)
    finish_stage(
        "rules_pass2",
        "RULES_2",
        eligible_pass2,
        [
            ("conflict" if p2_conflict[idx] else "no_match") if eligible_pass2[idx] and p2_macro[idx] == default_category else ""
            for idx in range(n)
        ],
        {"reconciliation_dimension": "macro", "rules_count": len(pass2_rules)},
    )
    # Q1 only resolves residuals; a reliable macro is imposed on its submacro lookup.
    stage_started_at = datetime.now(UTC).isoformat()
    stage_started = time.monotonic()
    reliable_macro = [result_macro[idx] not in ("", default_category) and not result_macro_conflict[idx] for idx in range(n)]
    q1_eligible = [q1_selected and eligible_pass1[idx] and not reliable_macro[idx] for idx in range(n)]
    q1_completion = [
        q1_selected
        and (eligible_pass1[idx] or completion_candidates[idx])
        and reliable_macro[idx]
        and (result_submacro[idx] == default_category or result_submacro_conflict[idx])
        for idx in range(n)
    ]
    q1_df = sources.get(Q1_SOURCE_NAME, df_all)
    q1_history_available = _is_q1_history_available(q1_df, key_columns)
    # Étape décochée : l'historique n'est ni indexé ni capturé.
    q1_usable = q1_history_available and q1_selected
    if audit_observer is not None and q1_usable:
        audit_observer.capture_history(
            Q1_SOURCE_NAME if Q1_SOURCE_NAME in sources else "synthese_od",
            _q1_keys(q1_df, key_columns),
            q1_df[Q1_MACRO_COL].tolist(),
            q1_df[Q1_SUBMACRO_COL].tolist(),
        )
    q1_mapping, q1_ambiguous_keys = _build_q1_mapping_with_stats(q1_df, key_columns) if q1_usable else ({}, frozenset())
    q1_resolved, q1_macros, q1_submacros, q1_rationales = _apply_q1_resolution(df, q1_mapping, default_category, q1_eligible, key_columns)
    for idx in range(n):
        if q1_resolved[idx]:
            q1_applied_macros[idx], q1_applied_submacros[idx] = q1_macros[idx], q1_submacros[idx]
            result_macro[idx] = q1_macros[idx]
            result_submacro[idx] = q1_submacros[idx]
            result_conflict[idx] = result_macro_conflict[idx] = result_submacro_conflict[idx] = False
            result_rule_id[idx] = None
            macro_resolved_by[idx] = submacro_resolved_by[idx] = "Q1"
            if audit_observer is not None:
                audit_observer.withdraw(idx, "macro", "history_replacement")
                audit_observer.withdraw(idx, "sous_macro", "history_replacement")
    completion_q1_resolved = _apply_q1_submacro_completion(
        df,
        _build_q1_submacro_mapping(q1_df, key_columns) if q1_usable else {},
        q1_completion,
        result_macro,
        result_submacro,
        default_category,
        key_columns,
    )
    if audit_observer is not None:
        for idx, key in enumerate(_q1_keys(df, key_columns)):
            if q1_eligible[idx]:
                audit_observer.history(
                    idx, key, None, (q1_macros[idx], q1_submacros[idx]) if q1_resolved[idx] else None, q1_history_available
                )
            elif q1_completion[idx]:
                if completion_q1_resolved[idx]:
                    audit_observer.withdraw(idx, "sous_macro", "history_completion")
                audit_observer.history(
                    idx,
                    key,
                    result_macro[idx],
                    (result_macro[idx], result_submacro[idx]) if completion_q1_resolved[idx] else None,
                    q1_history_available,
                )
    for idx in range(n):
        if completion_q1_resolved[idx]:
            q1_applied_submacros[idx] = result_submacro[idx]
            result_submacro_conflict[idx] = False
            result_conflict[idx] = result_macro_conflict[idx]
            submacro_resolved_by[idx] = "Q1"
            if audit_observer is not None:
                audit_observer.assignments.pop((idx, "sous_macro"), None)
    q1_stage_eligible = [q1_eligible[idx] or q1_completion[idx] for idx in range(n)]
    q1_reasons = [""] * n
    for idx, raw_key in enumerate(_q1_keys(df, key_columns)):
        if not q1_stage_eligible[idx] or q1_resolved[idx] or completion_q1_resolved[idx]:
            continue
        key = _cell_str(raw_key)
        if not q1_history_available:
            q1_reasons[idx] = "history_unavailable"
        elif not key:
            q1_reasons[idx] = "key_missing"
        elif key in q1_ambiguous_keys:
            q1_reasons[idx] = "key_ambiguous"
        else:
            q1_reasons[idx] = "no_qualified_history"
    finish_stage("q1", "Q1", q1_stage_eligible, q1_reasons, {"reconciliation_dimension": "pair"})
    completion_residual = [
        (eligible_pass1[idx] or completion_candidates[idx])
        and result_macro[idx] not in ("", default_category)
        and not result_macro_conflict[idx]
        and (result_submacro[idx] == default_category or result_submacro_conflict[idx])
        for idx in range(n)
    ]
    ml_plan: dict[int, dict[str, Any]] = {}
    ml_imposed: dict[int, str] = {}
    ml_stage: tuple[bool, list[bool], list[str]] | None = None
    ml_threshold_used: float | None = getattr(ml_context, "_threshold", None)
    if ml_context is not None:
        mode = getattr(ml_context, "pin", {}).get("mode", getattr(ml_context, "mode", "off"))
        if mode != "off":
            try:
                from app.domain.categorization_ml_data import FEATURES
                ml_indices = [
                    idx
                    for idx in range(n)
                    if completion_residual[idx]
                    or (
                        eligible_pass1[idx]
                        and not q1_resolved[idx]
                        and (result_macro[idx] == default_category or result_submacro[idx] == default_category or result_conflict[idx])
                    )
                ]
                # Keep predictor inputs separate from positional output IDs and labels.
                ml_rows = []
                for idx in ml_indices:
                    row = df.iloc[idx]
                    ml_row = {col: _cell_str(row[col]) for col in FEATURES if col in df.columns}
                    for col in ("Document_Nb", "Entity_ShortName"):
                        if col in df.columns:
                            ml_row[col] = _cell_str(row[col])
                    ml_rows.append(ml_row)
                _logger.info(
                    "Categorization ML residual: %d rows in %d batch(es)",
                    len(ml_indices),
                    max(1, math.ceil(len(ml_indices) / _ML_BATCH_ROWS)),
                )
                ml_result = _contextualize_in_batches(
                    ml_context,
                    ml_rows,
                    ml_indices,
                    {idx: result_macro[idx] for idx in ml_indices if completion_residual[idx]},
                    prediction_period=ml_prediction_period,
                    prediction_date=ml_prediction_date,
                )
                ml_traces = {idx: ml_result["traces"][idx] for idx in ml_indices if idx in ml_result["traces"]}
                if mode == "assist":
                    ml_assistance = {idx: ml_result["contexts"][idx] for idx in ml_indices if idx in ml_result["contexts"]}
                elif mode == "decide":
                    ml_decision_active = True
                    ml_decisions = ml_result.get("decisions", {})
                    ml_imposed = {idx: result_macro[idx] for idx in ml_indices if completion_residual[idx]}
                    ml_stage_eligible = [False] * n
                    ml_stage_reasons = [""] * n
                    for idx in ml_indices:
                        ml_stage_eligible[idx] = True
                        decision = ml_decisions.get(idx)
                        trace = ml_traces.get(idx, {})
                        conflicted = result_conflict[idx] or result_macro_conflict[idx] or result_submacro_conflict[idx]
                        if conflicted:
                            ml_stage_reasons[idx] = "conflict_left_to_ai"
                        elif not _valid_ml_decision(decision):
                            ml_stage_reasons[idx] = "below_threshold" if trace.get("decision") == "below_threshold" else "no_prediction"
                        elif completion_residual[idx] and decision["macro"] != result_macro[idx]:
                            ml_stage_reasons[idx] = "imposed_macro_mismatch"
                        elif not completion_residual[idx] and result_macro[idx] != default_category:
                            ml_stage_reasons[idx] = "partial_state_left_to_ai"
                        else:
                            ml_plan[idx] = decision
                    for idx in ml_indices:
                        if idx in ml_plan:
                            continue
                        # Below the threshold (or not applied): the LLM receives the top 3 with its usual context.
                        assistance = ml_result["contexts"].get(idx) or _assistance_from_trace(ml_traces.get(idx, {}))
                        if assistance is not None:
                            ml_assistance[idx] = assistance
                    ml_stage = (ml_decision_active, ml_stage_eligible, ml_stage_reasons)
                ml_summary = ml_context.monitoring_summary()
                ml_summary["predictions"] = [{"row_id": idx, **trace} for idx, trace in ml_traces.items()]
            except Exception as exc:
                # Type and code only: messages and tracebacks may carry row data.
                error_code = getattr(exc, "error_code", "PREDICTION_UNAVAILABLE")
                _logger.exception(
                    "Categorization ML prediction unavailable (%s, %s); current workflow retained",
                    type(exc).__name__,
                    error_code,
                    exc_info=False,
                )
                ml_assistance = {}
                ml_plan = {}
                ml_stage = None
                ml_summary = {"status": "unavailable", "error_code": error_code, "predictions": []}
            if ml_stage is not None and ml_stage[0]:
                stage_started_at = datetime.now(UTC).isoformat()
                stage_started = time.monotonic()
                for idx, decision in ml_plan.items():
                    result_macro[idx] = decision["macro"]
                    result_submacro[idx] = decision["submacro"]
                    completion_residual[idx] = False
                if audit_observer is not None:
                    audit_observer.ml_ranked = True
                    model_id = str(getattr(ml_context, "pin", {}).get("model_id") or "unknown")
                    # `BundleContext` requires a finite threshold to reach "decide" mode (ml_stage[0] True);
                    # it is None only for off/shadow/assist, which never set ml_decision_active.
                    assert ml_threshold_used is not None, "decide mode reached without a recorded threshold"
                    for idx in ml_indices:
                        if ml_stage[2][idx] != "conflict_left_to_ai":
                            audit_observer.ml_decision(
                                idx,
                                ml_traces.get(idx, {}),
                                ml_plan.get(idx),
                                float(ml_threshold_used),
                                model_id,
                                getattr(ml_context, "model_sha256", None),
                                getattr(ml_context, "taxonomy_sha256", None),
                                imposed=ml_imposed.get(idx),
                            )
                finish_stage(
                    "ml",
                    "ML",
                    ml_stage[1],
                    ml_stage[2],
                    {
                        "reconciliation_dimension": "pair",
                        "threshold": ml_threshold_used,
                        "model_id": getattr(ml_context, "pin", {}).get("model_id"),
                    },
                )
                if ml_summary is not None:
                    ml_summary["applied"] = len(ml_plan)
    rule_partial_macros = result_macro.copy()
    rule_partial_ids = result_rule_id.copy()
    reconsideration_cause = [""] * n
    reconsidered = [False] * n
    rule_partial = [completion_residual[idx] and macro_resolved_by[idx] in ("RULES_1", "RULES_2") for idx in range(n)]
    # --- Colonnes de traçabilité IA / règle ---
    for idx in range(n):
        if completion_rule_ids[idx] is not None:
            result_rule_id[idx] = completion_rule_ids[idx]
    result_source: list[str] = [
        OUT_CATEGORIZATION_SOURCE_Q1
        if q1_resolved[idx] or completion_q1_resolved[idx]
        else ("RULE" if result_macro[idx] != default_category else "UNMATCHED")
        for idx in range(n)
    ]
    result_confidence: list[float] = [1.0 if q1_resolved[idx] or result_macro[idx] != default_category else 0.0 for idx in range(n)]
    for idx, decision in ml_plan.items():
        result_source[idx] = "ML"
        result_confidence[idx] = float(decision["score"])
    result_rationale: list[str] = [
        "" if q1_resolved[idx] else (f"Matched rule {result_rule_id[idx]}" if result_rule_id[idx] is not None else "") for idx in range(n)
    ]
    result_detail: list[str] = [q1_rationales[idx] if q1_resolved[idx] else "" for idx in range(n)]
    result_ai_rejection: list[str] = [""] * n
    # Conflits présents avant l'IA : une ligne reprise par l'IA avec un de ces
    # drapeaux est un « conflit initial résolu » (campaign_summary.ai).
    initial_conflict = [bool(result_conflict[idx] or result_macro_conflict[idx] or result_submacro_conflict[idx]) for idx in range(n)]
    solicited = [False] * n
    technical_failure = [False] * n
    ai_outcome = [""] * n
    ai_eligible = [
        eligible_pass1[idx]
        and idx not in ml_plan
        and (result_macro[idx] == default_category or result_submacro[idx] == default_category or initial_conflict[idx])
        for idx in range(n)
    ]
    ai_submission_reason = [
        (
            "conflict"
            if initial_conflict[idx]
            else "missing"
            if result_macro[idx] == default_category and result_submacro[idx] == default_category
            else "partial"
        )
        if ai_eligible[idx]
        else ""
        for idx in range(n)
    ]
    stage_started_at = datetime.now(UTC).isoformat()
    stage_started = time.monotonic()
    ai_stats: dict[str, Any] = {
        "enabled": enable_ai_fallback,
        "model": None,
        "threshold": ai_confidence_threshold,
        "batches": 0,
        "duration_s": 0.0,
    }
    # --- Étape optionnelle : Arbitrage IA pour les résidus Missing / conflits ---
    completion_eligible = [False] * n
    completion_active = enable_ai_fallback and enable_ai_submacro_completion
    completion_stats: dict[str, Any] = {
        "enabled": completion_active,
        "eligible": 0,
        "requested": 0,
        "accepted": 0,
        "skipped_no_catalogue": 0,
        "resolved_by_q1": sum(completion_q1_resolved),
        "resolved_by_rules": sum(1 for rid in completion_rule_ids if rid is not None),
    }
    if completion_active:
        ai_stats["submacro_completion"] = completion_stats
    if enable_ai_fallback:
        from app.services.ai.categorization_arbitration_service import (
            OD_CONTEXT_COLUMNS,
            CategorizationArbitrationService,
        )
        def build_service() -> Any:
            return CategorizationArbitrationService(
                confidence_threshold=ai_confidence_threshold,
                batch_size=ai_batch_size,
                effective_rules=all_rules,
                ml_assist=bool(ml_assistance),
            )
        if arbitration_service is not None and ml_assistance:
            arbitration_service.ml_assist = True
        completion_indices: list[int] = []
        if completion_active and any(completion_residual):
            if arbitration_service is None:
                arbitration_service = build_service()
            for idx in range(n):
                if not completion_residual[idx]:
                    continue
                if arbitration_service.submacro_catalogue(result_macro[idx]):
                    completion_indices.append(idx)
                else:
                    ai_stats["submacro_completion"]["skipped_no_catalogue"] += 1
                    if rule_partial[idx]:
                        reconsideration_cause[idx] = "completion_no_catalogue"
            for idx in completion_indices:
                completion_eligible[idx] = True
                ai_eligible[idx] = True
            ai_stats["submacro_completion"]["eligible"] = len(completion_indices)
        to_arbitrate_indices = [
            idx
            for idx in range(n)
            if eligible_pass1[idx]
            and not completion_residual[idx]
            and not q1_resolved[idx]
            and (
                result_macro[idx] == default_category
                or result_submacro[idx] == default_category
                or result_conflict[idx]
                or result_macro_conflict[idx]
                or result_submacro_conflict[idx]
            )
        ]
        if to_arbitrate_indices:
            _logger.info(
                "Manual entries categorization: %d lines remaining Missing/conflict to arbitrate via AI",
                len(to_arbitrate_indices),
            )
            entries_to_arbitrate: list[dict[str, Any]] = []
            for idx in to_arbitrate_indices:
                row_dict: dict[str, Any] = {"row_id": idx}
                row = df.iloc[idx]
                for col in OD_CONTEXT_COLUMNS:
                    if col in df.columns:
                        val = row[col]
                        if pd.notna(val):
                            row_dict[col] = str(val).strip()
                row_dict["macro_candidate"] = result_macro[idx]
                row_dict["submacro_candidate"] = result_submacro[idx]
                row_dict["rule_conflict"] = bool(result_conflict[idx])
                row_dict["macro_conflict"] = bool(result_macro_conflict[idx])
                row_dict["submacro_conflict"] = bool(result_submacro_conflict[idx])
                if idx in ml_assistance:
                    row_dict["assistance"] = ml_assistance[idx]
                entries_to_arbitrate.append(row_dict)
            if arbitration_service is None:
                arbitration_service = build_service()
            ai_stats["model"] = _llm_model_name(ai_llm_model)
            ai_stats["batches"] = math.ceil(len(entries_to_arbitrate) / ai_batch_size) if ai_batch_size > 0 else 0
            if reevaluate_preexisting:
                # Ligne soumise sans réponse retournée = échec technique (mode réévaluation).
                for idx in to_arbitrate_indices:
                    solicited[idx] = True
                    technical_failure[idx] = True
                    ai_outcome[idx] = "technical_failure"
                    result_source[idx] = "AI_UNRESOLVED"
            with progress.ai_step("data_transformation/ai_arbitration", "Arbitrage IA"):
                arbitration_results = arbitration_service.arbitrate_all(
                    entries_to_arbitrate,
                    llm_model=ai_llm_model,
                    **({"observer": audit_observer.ai_observer()} if audit_observer is not None else {}),
                )
            for arb in arbitration_results:
                capture_ai_proposal(arb)
                idx = arb.row_id
                solicited[idx] = True
                technical_failure[idx] = arb.technical_failure
                result_confidence[idx] = arb.confidence
                result_rationale[idx] = arb.rationale if arb.rationale is not None else ""
                if arb.macro_category != default_category and arb.submacro_category != default_category and not arb.technical_failure:
                    if audit_observer is not None:
                        audit_observer.withdraw(idx, "macro", "ai_replacement")
                        audit_observer.withdraw(idx, "sous_macro", "ai_replacement")
                    ai_outcome[idx] = "accepted"
                    result_macro[idx] = arb.macro_category
                    result_submacro[idx] = arb.submacro_category
                    result_source[idx] = "AI_FALLBACK"
                    macro_resolved_by[idx] = submacro_resolved_by[idx] = "AI"
                    result_conflict[idx] = False
                    result_macro_conflict[idx] = False
                    result_submacro_conflict[idx] = False
                else:
                    ai_outcome[idx] = (
                        "technical_failure"
                        if arb.technical_failure
                        else "rejected_incomplete"
                        if arb.macro_category == default_category or arb.submacro_category == default_category
                        else "rejected_below_threshold"
                    )
                    _logger.info(
                        "AI proposal not retained: row_id=%d mode=full reason=%s confidence=%g threshold=%g "
                        "macro_missing=%s submacro_missing=%s",
                        idx,
                        "nonfinite_confidence"
                        if ai_outcome[idx] == "rejected_below_threshold" and not math.isfinite(arb.confidence)
                        else ai_outcome[idx],
                        arb.confidence,
                        ai_confidence_threshold,
                        arb.macro_category == default_category,
                        arb.submacro_category == default_category,
                    )
                    # Capture the sanitized proposal before both categories are cleared.
                    if arb.macro_category == default_category or arb.submacro_category == default_category:
                        result_ai_rejection[idx] = "AI proposal not retained: proposed pair incomplete after response processing."
                    else:
                        result_ai_rejection[idx] = (
                            "Complete AI proposal rejected: "
                            f"score {arb.confidence:g} < configured acceptance threshold {ai_confidence_threshold:g}."
                        )
                    result_macro[idx] = default_category
                    result_submacro[idx] = default_category
                    if audit_observer is not None:
                        audit_observer.withdraw(idx, "macro", "ai_rejection")
                        audit_observer.withdraw(idx, "sous_macro", "ai_rejection")
                    result_source[idx] = "AI_UNRESOLVED"
                if audit_observer is not None:
                    audit_observer.ai_decision(
                        idx, ai_outcome[idx] == "accepted", arb.macro_category, arb.submacro_category, False, arb.technical_failure
                    )
        # --- DIFF-P1 : complétion IA de la sous-macro (macro imposée, jamais modifiée) ---
        if completion_indices:
            _logger.info(
                "Manual entries categorization: %d lines with macro but Missing submacro to complete via AI",
                len(completion_indices),
            )
            completion_entries: list[dict[str, Any]] = []
            ai_stats["submacro_completion"]["requested"] = len(completion_indices)
            for idx in completion_indices:
                completion_entry: dict[str, Any] = {"row_id": idx}
                completion_row = df.iloc[idx]
                for col in OD_CONTEXT_COLUMNS:
                    if col in df.columns and pd.notna(completion_row[col]):
                        completion_entry[col] = str(completion_row[col]).strip()
                completion_entry["imposed_macro"] = result_macro[idx]
                if idx in ml_assistance:
                    completion_entry["assistance"] = ml_assistance[idx]
                completion_entries.append(completion_entry)
            for idx in completion_indices:
                solicited[idx] = True
                technical_failure[idx] = True
                ai_outcome[idx] = "technical_failure"
                result_source[idx] = "AI_UNRESOLVED"
                # A conflicted submacro cannot survive a missing/rejected response.
                if result_submacro_conflict[idx]:
                    result_submacro[idx] = default_category
                    if audit_observer is not None:
                        audit_observer.withdraw(idx, "sous_macro", "ai_completion_conflict")
            if ai_stats["model"] is None:
                ai_stats["model"] = _llm_model_name(ai_llm_model)
            if ai_batch_size > 0:
                ai_stats["batches"] += math.ceil(len(completion_entries) / ai_batch_size)
            if arbitration_service is None:
                arbitration_service = build_service()
            with progress.ai_step("data_transformation/ai_completion", "Complétion IA des sous-macros"):
                completion_results = arbitration_service.arbitrate_all(
                    completion_entries,
                    llm_model=ai_llm_model,
                    mode="submacro_only",
                    **({"observer": audit_observer.ai_observer()} if audit_observer is not None else {}),
                )
            for arb in completion_results:
                capture_ai_proposal(arb, completion=True)
                idx = arb.row_id
                solicited[idx] = True
                technical_failure[idx] = arb.technical_failure
                result_confidence[idx] = arb.confidence
                result_rationale[idx] = arb.rationale if arb.rationale is not None else ""
                submacro_proposed = arb.submacro_category != default_category
                if submacro_proposed and not arb.technical_failure and arb.macro_category == result_macro[idx]:
                    if audit_observer is not None:
                        audit_observer.withdraw(idx, "sous_macro", "ai_completion")
                    ai_outcome[idx] = "accepted"
                    result_submacro[idx] = arb.submacro_category
                    result_source[idx] = "AI_FALLBACK"
                    submacro_resolved_by[idx] = "AI"
                    result_conflict[idx] = False
                    result_submacro_conflict[idx] = False
                    ai_stats["submacro_completion"]["accepted"] += 1
                else:
                    ai_outcome[idx] = (
                        "technical_failure"
                        if arb.technical_failure
                        else "rejected_incomplete"
                        if not submacro_proposed
                        else "rejected_below_threshold"
                    )
                    _logger.info(
                        "AI proposal not retained: row_id=%d mode=submacro_only reason=%s confidence=%g threshold=%g "
                        "macro_missing=%s submacro_missing=%s macro_matches_imposed=%s",
                        idx,
                        "technical_failure"
                        if arb.technical_failure
                        else "rejected_incomplete"
                        if not submacro_proposed
                        else "nonfinite_confidence"
                        if not math.isfinite(arb.confidence)
                        else "rejected_below_threshold"
                        if arb.confidence < ai_confidence_threshold
                        else "imposed_macro_mismatch",
                        arb.confidence,
                        ai_confidence_threshold,
                        arb.macro_category == default_category,
                        not submacro_proposed,
                        arb.macro_category == result_macro[idx],
                    )
                    if submacro_proposed:
                        result_ai_rejection[idx] = (
                            "AI submacro proposal not retained: "
                            f"score {arb.confidence:g} < configured acceptance threshold {ai_confidence_threshold:g}."
                        )
                    else:
                        result_ai_rejection[idx] = "AI submacro proposal not retained: no valid submacro proposed."
                    result_source[idx] = "AI_UNRESOLVED"
                    if rule_partial[idx]:
                        reconsideration_cause[idx] = "completion_technical_failure" if arb.technical_failure else "completion_inconclusive"
                if audit_observer is not None:
                    audit_observer.ai_decision(
                        idx, ai_outcome[idx] == "accepted", arb.macro_category, arb.submacro_category, True, arb.technical_failure
                    )
        # One global reconsideration only; never revise preserved human categories.
        reconsideration_indices = [idx for idx in range(n) if reconsideration_cause[idx]]
        if reconsideration_indices:
            reconsideration_entries: list[dict[str, Any]] = []
            for idx in reconsideration_indices:
                row = df.iloc[idx]
                entry: dict[str, Any] = {"row_id": idx}
                for col in OD_CONTEXT_COLUMNS:
                    if col in df.columns and pd.notna(row[col]):
                        entry[col] = str(row[col]).strip()
                entry.update(
                    macro_candidate=rule_partial_macros[idx],
                    submacro_candidate=default_category,
                    reconsideration_context={
                        "initial_macro": rule_partial_macros[idx],
                        "initial_rule_id": rule_partial_ids[idx],
                        "cause": reconsideration_cause[idx],
                    },
                    rule_conflict=bool(result_conflict[idx]),
                    macro_conflict=bool(result_macro_conflict[idx]),
                    submacro_conflict=bool(result_submacro_conflict[idx]),
                )
                if idx in ml_assistance:
                    entry["assistance"] = ml_assistance[idx]
                reconsideration_entries.append(entry)
                reconsidered[idx] = solicited[idx] = ai_eligible[idx] = True
            if arbitration_service is None:
                arbitration_service = build_service()
            ai_stats["model"] = _llm_model_name(ai_llm_model)
            if ai_batch_size > 0:
                ai_stats["batches"] += math.ceil(len(reconsideration_entries) / ai_batch_size)
            with progress.ai_step("data_transformation/ai_reconsideration", "Reconsidération IA"):
                reconsideration_results = arbitration_service.arbitrate_all(
                    reconsideration_entries,
                    llm_model=ai_llm_model,
                    **({"observer": audit_observer.ai_observer()} if audit_observer is not None else {}),
                )
            for arb in reconsideration_results:
                capture_ai_proposal(arb)
                idx = arb.row_id
                technical_failure[idx] = arb.technical_failure
                result_confidence[idx] = arb.confidence
                result_rationale[idx] = arb.rationale or ""
                accepted = (
                    not arb.technical_failure
                    and arb.macro_category not in ("", default_category)
                    and arb.submacro_category not in ("", default_category)
                )
                if accepted:
                    if audit_observer is not None:
                        audit_observer.withdraw(idx, "macro", "ai_global_reconsideration")
                        audit_observer.withdraw(idx, "sous_macro", "ai_global_reconsideration")
                    result_macro[idx] = arb.macro_category
                    result_submacro[idx] = arb.submacro_category
                    macro_resolved_by[idx] = submacro_resolved_by[idx] = "AI"
                    result_conflict[idx] = result_macro_conflict[idx] = result_submacro_conflict[idx] = False
                    result_source[idx] = "AI_FALLBACK"
                    ai_outcome[idx] = "accepted"
                    result_ai_rejection[idx] = ""
                else:
                    # Keep the known rule macro, not an invented business fallback.
                    result_source[idx] = "AI_UNRESOLVED"
                    ai_outcome[idx] = "technical_failure" if arb.technical_failure else "rejected_incomplete"
                    result_ai_rejection[idx] = (
                        "Global reconsideration technical failure."
                        if arb.technical_failure
                        else "Global reconsideration inconclusive: no valid complete pair."
                    )
                rule = next((rule for rule in all_rules if rule["rule_id"] == rule_partial_ids[idx]), {})
                rule_label = rule.get("name") or rule.get("label") or rule.get("macro_category") or "not provided"
                result_detail[idx] = (
                    f"Rule partial proposal: rule_id={rule_partial_ids[idx]}; rule_label={rule_label}; "
                    f"initial_macro={rule_partial_macros[idx]}; cause={reconsideration_cause[idx]}; "
                    f"global_outcome={ai_outcome[idx]}; final_proposal={result_macro[idx]} / {result_submacro[idx]}. "
                    "A verifier. Human review required: global pair reconsidered after rule completion."
                )
                if audit_observer is not None:
                    audit_observer.ai_decision(idx, accepted, arb.macro_category, arb.submacro_category, False, arb.technical_failure)
    ai_reasons = [
        (ai_outcome[idx] if ai_outcome[idx] != "accepted" else "") if solicited[idx] else "not_solicited" if ai_eligible[idx] else ""
        for idx in range(n)
    ]
    finish_stage("ai", "AI", ai_eligible, ai_reasons, {"reconciliation_dimension": "pair"})
    ai_stats["duration_s"] = stages[-1]["duration_s"]
    if proposals is not None:
        # Ce qui reste de la passe 2 après Q-1, le ML et l'IA entre dans les résultats ; le reste a été remplacé.
        for idx in proposals.apply(result_macro, result_rule_id, result_conflict, result_macro_conflict):
            result_source[idx], result_confidence[idx] = "RULE", 1.0
            result_rationale[idx] = f"Matched rule {result_rule_id[idx]}"
        next(stage for stage in stages if stage["id"] == "rules_pass2")["details"].update(proposals.summary())
    # Résultat du workflow avant tout repli sur l'initial, dans tous les modes.
    # En mode préservation, la valeur préexistante est pré-remplie dans result_* avec
    # l'origine PREEXISTING : elle n'a pas été calculée, donc computed_* reste Missing.
    df[OUT_COMPUTED_MACRO] = _computed_categories(result_macro, macro_resolved_by, default_category)
    df[OUT_COMPUTED_SUBMACRO] = _computed_categories(result_submacro, submacro_resolved_by, default_category)
    # Conserver la décision du workflow avant un éventuel repli sur l'initial.
    workflow_source = result_source.copy()
    preexisting_status: list[str] | None = None
    fallback = [False] * n
    if reevaluate_preexisting:
        workflow_macros = result_macro.copy()
        workflow_submacros = result_submacro.copy()
        preexisting_status = []
        stage_started_at = datetime.now(UTC).isoformat()
        stage_started = time.monotonic()
        for idx in range(n):
            complete = (
                result_macro[idx] not in ("", default_category)
                and result_submacro[idx] not in ("", default_category)
                and not result_conflict[idx]
                and not result_macro_conflict[idx]
                and not result_submacro_conflict[idx]
            )
            if not preexisting[idx]:
                status = "NO_PREEXISTING"
            elif complete:
                if (existing_macros[idx], existing_submacros[idx]) == (result_macro[idx], result_submacro[idx]):
                    status = "CONFIRMED"
                elif existing_macros[idx] == result_macro[idx] and existing_submacros[idx] == default_category:
                    status = "COMPLETED"
                else:
                    status = "DIVERGED"
            else:
                status = (
                    "WORKFLOW_EMPTY"
                    if result_macro[idx] == default_category and result_submacro[idx] == default_category
                    else "WORKFLOW_INCOMPLETE"
                )
                if not keep_preexisting:
                    preexisting_status.append(status)
                    continue
                fallback[idx] = True
                result_macro[idx] = existing_macros[idx]
                result_submacro[idx] = existing_submacros[idx]
                result_source[idx] = "PREEXISTING"
                if audit_observer is not None:
                    audit_observer.withdraw(idx, "macro", "preexisting_fallback")
                    audit_observer.withdraw(idx, "sous_macro", "preexisting_fallback")
                result_detail[idx] = " ".join(
                    part
                    for part in (
                        result_detail[idx],
                        (
                            "Workflow found no complete pair; pre-existing value kept. "
                            f"Workflow result: {workflow_macros[idx]} / {workflow_submacros[idx]} ({workflow_source[idx]})."
                        ),
                    )
                    if part
                )
            preexisting_status.append(status)
        finish_stage(
            "preexisting",
            "PREEXISTING",
            fallback,
            ["macro_without_submacro" if fallback[idx] and result_submacro[idx] == default_category else "" for idx in range(n)],
            {"reconciliation_dimension": "pair"},
        )
        for idx in range(n):
            if fallback[idx]:
                macro_resolved_by[idx] = "PREEXISTING"
                submacro_resolved_by[idx] = "PREEXISTING" if result_submacro[idx] != default_category else "NONE"
        df["preexisting_macro_category"] = existing_macros
        df["preexisting_submacro_category"] = existing_submacros
        df["workflow_macro_category"] = workflow_macros
        df["workflow_submacro_category"] = workflow_submacros
        df["workflow_source"] = workflow_source
        df["preexisting_status"] = preexisting_status
    # --- Construire le résultat ---
    df["preexisting_macro_category"] = (
        [_cell_str(value) or default_category for value in df[_SRC_MACRO_COL]] if has_existing_macro else [default_category] * n
    )
    df["preexisting_submacro_category"] = (
        [_cell_str(value) or default_category for value in df[_SRC_SUBMACRO_COL]] if has_existing_submacro else [default_category] * n
    )
    df["rule_macro"] = rule_macros
    df["rule_sub_macro"] = rule_submacros
    df["q1_macro"] = q1_applied_macros
    df["q1_sub_macro"] = q1_applied_submacros
    df["ai_macro"] = ai_macros
    df["ai_sub_macro"] = ai_submacros
    df["ai_solicited"] = solicited
    df["ai_outcome"] = ai_outcome
    if proposals is not None:
        df["pass2_macro"] = proposals.macro
        df["pass2_replaced_by"] = proposals.replaced_by
    df[OUT_MACRO] = result_macro
    df[OUT_SUBMACRO] = result_submacro
    df[OUT_RULE_ID] = pd.array(result_rule_id, dtype=pd.Int64Dtype())
    df[OUT_RULE_CONFLICT] = result_conflict
    df[OUT_MACRO_CONFLICT] = result_macro_conflict
    df[OUT_SUBMACRO_CONFLICT] = result_submacro_conflict
    df[OUT_CATEGORIZATION_SOURCE] = result_source
    # Le score numérique reste interne ; la sortie expose un niveau expliqué.
    confidence_labels: list[str] = []
    for idx, score in enumerate(result_confidence):
        missing_components = [
            name for name, category in (("macro", result_macro[idx]), ("submacro", result_submacro[idx])) if category == default_category
        ]
        active_conflicts = [
            name
            for name, active in (
                ("rule", result_conflict[idx]),
                ("macro", result_macro_conflict[idx]),
                ("submacro", result_submacro_conflict[idx]),
            )
            if active
        ]
        label, explanation = _confidence_explanation(score, missing_components, active_conflicts)
        if result_source[idx] == "ML":
            threshold_note = f" >= configured threshold {ml_threshold_used:g}" if ml_threshold_used is not None else ""
            explanation += f" Frozen ML model {ml_plan[idx].get('model_id') or 'unknown'}, uncalibrated score {score:g}{threshold_note}, without an AI call."
        elif q1_resolved[idx]:
            explanation = "Qualified, unambiguous Q-1 history reused after rules, without AI reevaluation."
        elif completion_q1_resolved[idx]:
            explanation += " Reliable macro kept. Submacro reused from qualified, unambiguous Q-1 history, without an AI call."
        elif completion_rule_resolved[idx]:
            explanation += f" Pre-existing macro kept. Submacro from rule {result_rule_id[idx]}, without an AI call."
        elif reconsidered[idx]:
            explanation += " " + (result_ai_rejection[idx] or "Valid global AI proposal retained independently of confidence.")
        elif completion_eligible[idx]:
            completion_note = (
                result_ai_rejection[idx] or "valid submacro proposed by AI and retained independently of confidence."
                if solicited[idx]
                else "AI not solicited for submacro completion."
            )
            explanation += " Reliable macro kept. " + completion_note
        elif fallback[idx]:
            label = "low"
            explanation += " Workflow found no complete pair; pre-existing value kept."
        elif not eligible_pass1[idx] and not reevaluate_preexisting:
            explanation += " Pre-existing categories kept without AI reevaluation."
        elif result_source[idx] in ("AI_FALLBACK", "AI_UNRESOLVED"):
            explanation += " " + (result_ai_rejection[idx] or "Valid AI proposal retained independently of confidence.")
        elif result_rule_id[idx] is not None:
            explanation += " Level based on the technical score assigned by the rules engine, not an AI assessment."
        elif active_conflicts:
            explanation += " AI not solicited for this row."
        else:
            explanation += " No complete categorization obtained; AI not solicited for this row."
        if fallback[idx]:
            label = "low"
            if "Workflow found no complete pair; pre-existing value kept." not in explanation:
                explanation += " Workflow found no complete pair; pre-existing value kept."
        if label == "low" and result_source[idx] == "AI_FALLBACK":
            explanation += " A verifier. Human review required: uncertain AI proposal retained."
        confidence_labels.append(label)
        history_note = Q1_UNAVAILABLE_NOTE if not q1_history_available and eligible_pass1[idx] else ""
        result_detail[idx] = " ".join(part for part in (result_detail[idx], f"Confidence {label}: {explanation}", history_note) if part)
    df[OUT_CATEGORIZATION_CONFIDENCE] = confidence_labels
    df[OUT_CATEGORIZATION_RATIONALE] = result_rationale
    df[OUT_CATEGORIZATION_CONFIDENCE_DETAIL] = result_detail
    review_required = [reconsidered[idx] or (result_source[idx] == "AI_FALLBACK" and confidence_labels[idx] == "low") for idx in range(n)]
    df["categorization_review_required"] = review_required
    ai_stage = next(stage for stage in stages if stage["id"] == "ai")
    ai_stage["details"]["review_required"] = {
        "count": sum(
            review_required[idx]
            and result_macro[idx] != default_category
            and result_submacro[idx] != default_category
            and not result_conflict[idx]
            and result_macro[idx] != "Others"
            for idx in range(n)
        ),
        "judged_status": "pending",
    }
    if df.empty:
        raise ValueError(
            "manual_entries_categorization.apply_rules a produit 0 ligne FDI. "
            f"La source synthese_od contenait {total_rows} ligne(s) au total, "
            f"dont {fdi_stats['not_fdi_rows']} exclue(s) (hors FDI) et {blank_rows} sans Key. "
            "Un résultat vide produirait un contrôle « tout ok » silencieux."
        )
    # Identité de sortie (key), distincte des clés métier Key et Q-1 :
    # colonnes disponibles parmi Key|Entity_ShortName|Counterparty_Activity_Code|row.
    # Le numéro de ligne garantit l'unicité même quand les colonnes métier sont vides.
    _KEY_PARTS = ("Key", "Entity_ShortName", "Counterparty_Activity_Code")
    present = [c for c in _KEY_PARTS if c in df.columns]
    row_idx = pd.Series(range(len(df)), index=df.index, dtype=str)
    if present:
        df[OUT_KEY] = df[present].fillna("").astype(str).agg("|".join, axis=1) + "|" + cast(Any, row_idx)
    else:
        df[OUT_KEY] = row_idx
    df[OUT_MACRO_RESOLVED_BY] = macro_resolved_by
    df[OUT_SUBMACRO_RESOLVED_BY] = submacro_resolved_by
    fdi_stats["campaign_summary"] = build_campaign_summary(
        _summary_frame(
            df,
            result_macro=result_macro,
            result_submacro=result_submacro,
            result_source=result_source,
            result_conflict=result_conflict,
            preexisting=preexisting,
            eligible=eligible_pass1,
            solicited=solicited,
            initial_conflict=initial_conflict,
            technical_failure=technical_failure,
            confidence=result_confidence,
            macro_resolved_by=macro_resolved_by,
            submacro_resolved_by=submacro_resolved_by,
            ai_outcome=ai_outcome,
            ai_eligible=ai_eligible,
            preexisting_status=preexisting_status,
            workflow_source=workflow_source if reevaluate_preexisting else None,
            ai_submission_reason=ai_submission_reason if reevaluate_preexisting else None,
        ),
        total_rows=total_rows,
        not_fdi_rows=fdi_stats["not_fdi_rows"],
        blank_rows=blank_rows,
        filtered=fdi_stats["filtered"],
        default_category=default_category,
        amounts=_amount_series(df),
        q1={
            "history_available": q1_history_available,
            "mapping_size": len(q1_mapping),
            "ambiguous_keys_excluded": len(q1_ambiguous_keys),
        },
        ai=ai_stats,
        steps=stages,
        **({"reevaluate_preexisting": True} if reevaluate_preexisting else {}),
    )
    if selection is not None:
        fdi_stats["campaign_summary"]["step_selection"] = selection.as_dict()
        counted = [("not_fdi", fdi_stats["not_fdi_rows"]), ("blank_key", blank_rows)]
        fdi_stats["campaign_summary"]["filters"] = filter_report.from_counts(total_rows, counted)
    fdi_stats["campaign_summary"]["rule_activity"] = compute_rule_activity(
        _rule_refs(pass1_rules, pass2_rules),
        hit_collector.hits_by_line(),
        rows_evaluated=int(sum(eligible_pass1[idx] or eligible_pass2[idx] or completion_rule_mask[idx] for idx in range(n))),
    )
    if ml_summary is not None:
        fdi_stats["campaign_summary"]["ml"] = ml_summary
        if ml_context is not None:
            try:
                persistence = ml_context.persist_observations(ml_summary)
                if isinstance(persistence, dict):
                    ml_summary["persistence_status"] = persistence.get("status", "unavailable")
                    if persistence.get("status") == "unavailable":
                        _logger.warning("Categorization ML observation persistence unavailable")
            except Exception:
                _logger.exception("Categorization ML observation persistence unavailable", exc_info=False)
                ml_summary["persistence_status"] = "unavailable"
    if audit_observer is not None:
        audit_observer.final_references(result_macro, result_submacro, (macro_resolved_by, submacro_resolved_by))
        audit_observer.results(result_macro, result_submacro, (macro_resolved_by, submacro_resolved_by), total_rows)
        audit_observer.flush_row_stages()
        from app.services.control_trace import make_output_link
        if audit_output_link is not None:
            try:
                audit_output_link(
                    make_output_link(
                        df,
                        audit_observer.runtime.execution_id,
                        audit_observer.invocation_id,
                        [audit_observer.row_uid(idx) for idx in range(len(df))],
                    )
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                _logger.warning("Categorization output audit link unavailable")
    elif unaudited_link is not None and audit_output_link is not None:
        from app.services.control_trace import make_output_link, unaudited_row_uids
        try:
            audit_output_link(
                make_output_link(
                    df,
                    unaudited_link["execution_id"],
                    uuid4().hex,
                    unaudited_row_uids(
                        df,
                        capture_id=unaudited_link["capture_id"],
                        header_rows=unaudited_link["header_rows"],
                        actual_sheet=unaudited_link["actual_sheet"],
                    ),
                )
            )
        except (OSError, ValueError, TypeError, RuntimeError, KeyError):
            _logger.warning("Categorization output link unavailable without audit")
    return df, fdi_stats
def _computed_categories(values: list[str], origins: list[str], default_category: str) -> list[str]:
    """Catégories produites par le workflow, sans les valeurs préexistantes conservées."""
    return [default_category if origin == "PREEXISTING" else value for value, origin in zip(values, origins, strict=True)]
def _rule_refs(pass1_rules: list[dict[str, Any]], pass2_rules: list[dict[str, Any]]) -> list[RuleRef]:
    """Règles actives sous forme de références, passe 1 puis passe 2."""
    refs = [
        RuleRef(
            rule_id=rule["rule_id"],
            pass_no=pass_no,
            macro_category=rule["macro_category"],
            submacro_category=rule["submacro_category"],
        )
        for pass_no, rules in ((1, pass1_rules), (2, pass2_rules))
        for rule in rules
    ]
    return refs
def _llm_model_name(llm_model: Any | None) -> str | None:
    """Nom lisible du modèle LLM, ou None si indisponible."""
    if llm_model is None:
        return None
    name = getattr(llm_model, "model_name", None) or getattr(llm_model, "model", None)
    return str(name) if name else type(llm_model).__name__
def _amount_total(df: pd.DataFrame) -> float | None:
    """Montant total des lignes traitées (valeurs non numériques ignorées), ou None si absent."""
    if AMOUNT_COL not in df.columns:
        return None
    return round(float(pd.to_numeric(df[AMOUNT_COL], errors="coerce").fillna(0.0).sum()), 2)
def _amount_series(df: pd.DataFrame) -> pd.Series | None:
    """Colonne montant de référence, ou None si absente du périmètre FDI."""
    return df[AMOUNT_COL] if AMOUNT_COL in df.columns else None
def _summary_frame(
    df: pd.DataFrame,
    *,
    result_macro: list[str],
    result_submacro: list[str],
    result_source: list[str],
    result_conflict: list[bool],
    preexisting: list[bool],
    eligible: list[bool],
    solicited: list[bool],
    initial_conflict: list[bool],
    technical_failure: list[bool],
    confidence: list[float],
    macro_resolved_by: list[str],
    submacro_resolved_by: list[str],
    ai_outcome: list[str],
    ai_eligible: list[bool],
    preexisting_status: list[str] | None = None,
    workflow_source: list[str] | None = None,
    ai_submission_reason: list[str] | None = None,
) -> pd.DataFrame:
    """Vue tabulaire des décisions finales, consommée par build_campaign_summary."""
    return pd.DataFrame(
        {
            COL_MACRO: result_macro,
            COL_SUBMACRO: result_submacro,
            COL_SOURCE: result_source,
            COL_RULE_CONFLICT: result_conflict,
            "preexisting": preexisting,
            "eligible": eligible,
            "solicited": solicited,
            "initial_conflict": initial_conflict,
            "technical_failure": technical_failure,
            "confidence": confidence,
            OUT_MACRO_RESOLVED_BY: macro_resolved_by,
            OUT_SUBMACRO_RESOLVED_BY: submacro_resolved_by,
            "ai_outcome": ai_outcome,
            "ai_eligible": ai_eligible,
            **(
                {"preexisting_status": preexisting_status, "workflow_source": workflow_source, "ai_submission_reason": ai_submission_reason}
                if preexisting_status is not None
                else {}
            ),
        },
        index=df.index,
    )
