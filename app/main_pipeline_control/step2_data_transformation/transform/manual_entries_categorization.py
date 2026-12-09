"""Transformation « Manual Entries Categorization » : historique, règles et IA.

Applique les règles de catégorisation du fichier
``data/controls/manual_entries_categorization/categorization_rules.json``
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
- Filtre FDI : si la colonne ``STATS Recategorization MC`` est
  présente, seules les lignes non-``Not FDI`` sont soumises aux
  règles.  Ce filtre est propre au pipeline Python et n'existe pas
  dans le workflow EasyMorph.
- DIFF-P1 : complétion IA de la sous-macro. Une ligne dont la
  macro est fiable et la sous-macro reste ``Missing`` après les règles et Q-1
  règles peut être soumise à un appel dédié (``mode="submacro_only"``),
  si l'IA est activée et sa macro a un catalogue fermé
  de sous-macros.  La macro est imposée et n'est jamais modifiée, même en
  cas de rejet ou d'échec : seule la sous-macro reste ``Missing``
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
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

import pandas as pd
import pyarrow.parquet as pq

from app.config import resolve_manual_entries_reevaluation
from app.main_pipeline_control.step2_data_transformation.transform.categorization_summary import (
    COL_MACRO,
    COL_RULE_CONFLICT,
    COL_SOURCE,
    COL_SUBMACRO,
    build_campaign_summary,
)
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import (
    ExpressionError,
    evaluate_expression,
)
from app.main_pipeline_control.step2_data_transformation.transform.registry import register
from app.main_pipeline_control.step2_data_transformation.transform.rule_activity import (
    RuleHit,
    RuleHitCollector,
    RuleRef,
    compute_rule_activity,
)

# ──────────────────────────────────────────────────────────────────────────────
# Constantes
# ──────────────────────────────────────────────────────────────────────────────
_logger = logging.getLogger(__name__)

_DEFAULT_CATEGORY = "Missing"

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

# Filtre FDI : seules les lignes dont la colonne ci-dessous n'est pas
# égale à NOT_FDI_VALUE sont soumises aux règles de catégorisation.
# Si la colonne est absente (ancienne version du fichier), toutes les
# lignes sont traitées (comportement rétrocompatible).
# Note : ce filtre est propre au pipeline Python et n'existe pas dans
# le fichier EasyMorph d'origine.
STATS_RECAT_COL = "STATS Recategorization MC"
NOT_FDI_VALUE = "Not FDI"

# Reprise de l'historique Q-1 sur le résidu des deux passes de règles.
# Par défaut, AlternativeKey (PCI + Account_Typology + Section + Accounting_Ccy)
# est stable d'une clôture à l'autre, contrairement à Key (contient Document_Nb).
# q1_key_columns permet de choisir une autre clé, sans repli sur AlternativeKey.
Q1_SOURCE_NAME = "synthese_od_q1"
Q1_KEY_COL = "AlternativeKey"
Q1_MACRO_COL = "Macro_Category_Q1"
Q1_SUBMACRO_COL = "Submacro_Category_Q1"
OUT_CATEGORIZATION_SOURCE_Q1 = "Q1"
Q1_UNAVAILABLE_NOTE = "History unavailable."

# Montant de référence pour la couverture en valeur (synthèse de campagne).
AMOUNT_COL = "Net_Amount_Base_Ccy"
_Q1_SENTINEL_VALUES = frozenset({"", "nan", "none", "0x17", "missing"})


# ──────────────────────────────────────────────────────────────────────────────
# Chargement des règles
# ──────────────────────────────────────────────────────────────────────────────


def _load_rules(rules_path: Path) -> list[dict[str, Any]]:
    """Charge et trie les règles par rule_id croissant."""
    with open(rules_path, encoding="utf-8") as fh:
        data = json.load(fh)
    rules = data["rules"]
    return sorted(rules, key=lambda r: r["rule_id"])


# ──────────────────────────────────────────────────────────────────────────────
# Évaluation d'une condition
# ──────────────────────────────────────────────────────────────────────────────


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


def _rule_matches(
    row: pd.Series | dict[str, Any],
    conditions: list[dict[str, Any]],
    *,
    context: str = "",
    observer: Callable[[dict[str, Any]], None] | None = None,
) -> bool:
    """Vérifie que TOUTES les conditions d'une règle sont satisfaites."""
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

                matched = evaluate_expression(ast, row) if observer is None else evaluate_expression(ast, row, observer=observe_expression)
                if type(matched) is not bool:
                    raise ExpressionError("Boolean expression required for condition", ast["position"], "evaluation")
            except ExpressionError as error:
                if not context:
                    raise
                raise ExpressionError(f"{context}: {error.message}", error.position, error.kind) from error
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


# ──────────────────────────────────────────────────────────────────────────────
# Résolution des sous-macros dynamiques
# ──────────────────────────────────────────────────────────────────────────────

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


def _resolve_dynamic_submacro(
    template: str,
    row: pd.Series | dict[str, Any],
    *,
    context: str = "",
    observer: Callable[[dict[str, Any]], None] | None = None,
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
            if not template.endswith("}"):
                raise ExpressionError("Unterminated expression_v1 template", 0)
            try:
                ast = json.loads(template[len("{expression_v1:") : -1])
            except (ValueError, RecursionError) as error:
                raise ExpressionError("Invalid expression_v1 JSON", 0) from error
            value = evaluate_expression(ast, row) if observer is None else evaluate_expression(ast, row, observer=observer)
            if type(value) is not str:
                raise ExpressionError("String expression required for submacro", ast["position"], "evaluation")
            return value
        except ExpressionError as error:
            if not context:
                raise
            raise ExpressionError(f"{context}: {error.message}", error.position, error.kind) from error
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


# ──────────────────────────────────────────────────────────────────────────────
# Point d'entrée
# ──────────────────────────────────────────────────────────────────────────────


def _split_rules(
    rules: list[dict[str, Any]],
    default_category: str = _DEFAULT_CATEGORY,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Sépare les règles en deux groupes (logique EasyMorph 2 passes).

    - **pass1_rules** : règles ayant macro ET submacro (``macro_only`` absent ou False).
    - **pass2_rules** : règles macro-only (``macro_only=True``).

    Chaque groupe est trié par ``rule_id`` croissant.

    Un avertissement signale les règles ``macro_only`` portant une sous-macro
    non vide et différente de ``default_category`` : cette valeur est ignorée.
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
    context: str,
    *,
    observer: Callable[[dict[str, Any]], None] | None = None,
) -> str | None:
    """Evaluate a full assignment when present, otherwise preserve legacy semantics."""
    if dimension == "macro" and rule.get("submacro_only"):
        return None
    expression_field = f"{dimension}_assignment_expression"
    if expression_field in rule:
        try:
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
            raise ExpressionError(f"{context} ({dimension}): {error.message}", error.position, error.kind) from error
    conditions = rule.get("conditions", []) + rule.get(f"{dimension}_conditions", [])
    if not _rule_matches(row, conditions, context=context, **({"observer": observer} if observer is not None else {})):
        return None
    value = rule[f"{dimension}_category"]
    return (
        _resolve_dynamic_submacro(value, row, context=context, **({"observer": observer} if observer is not None else {}))
        if dimension == "submacro"
        else value
    )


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
        from uuid import uuid4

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
        self.history_snapshot: str | None = None
        self.service_observer: Any | None = None
        self.last_rule_resource: tuple[bytes, str] | None = None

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
        from uuid import uuid4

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
                    "etape_rang": 3 if kind == "historique" else 4,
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
            }
            row["previous_ref"] = previous_ref
            previous_ref = self.runtime.store.add_resource(_audit_json(row))
            if key and all(pair):
                self.history_pairs.setdefault(key, set()).add(pair)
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
            if payload["outcome"] in {"invoke_error", "parse_error", "unexpected_error"}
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
                    ("q1" if direct[1] == "Q1" else "ai") if direct else assignment["stage"] if assignment else None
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

    def candidate(self, rule: dict[str, Any], row: dict[str, Any], dimension: str, context: str, idx: int, stage: str) -> str | None:
        from uuid import uuid4

        if dimension == "macro" and rule.get("submacro_only"):
            return _dimension_candidate(rule, row, dimension, context)
        events: list[dict[str, Any]] = []
        size = 2

        def observe(event: dict[str, Any]) -> None:
            nonlocal size
            try:
                size += len(_audit_json(event)) + 1
                if size > self.runtime.store.limits.resource_bytes:
                    raise RuntimeError("audit rule trace byte budget exceeded")
                events.append(event)
            except BaseException as failure:
                raise _RuleObserverFailure(failure) from failure

        rank = self.ranks.get(stage, 0)
        self.ranks[stage] = rank + 1
        evaluation_id = uuid4().hex
        self.last_evaluation_id = evaluation_id
        content = _audit_json({"schema_version": "audit-rule@1", "rule": rule})
        if self.last_rule_resource is not None and self.last_rule_resource[0] == content:
            rule_ref = self.last_rule_resource[1]
        else:
            rule_ref = self.runtime.store.add_resource(content)
            self.last_rule_resource = (content, rule_ref)
        error = False
        try:
            value = _dimension_candidate(rule, row, dimension, context, observer=observe)
        except _RuleObserverFailure as failure:
            raise failure.error
        except (ExpressionError, ValueError, KeyError, TypeError):
            error = True
            self.record(rule, dimension, idx, stage, rank, evaluation_id, rule_ref, content, events, None, error)
            self.flush()
            raise
        self.record(rule, dimension, idx, stage, rank, evaluation_id, rule_ref, content, events, value, error)
        return value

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
                },
            ),
        )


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
    for rule in rules:
        rid = rule["rule_id"]
        for idx, row in enumerate(rows):
            if not eligible_mask[idx]:
                continue
            produced: dict[str, str | None] = {"macro": None, "submacro": None}
            for dimension in dimensions:
                context = f"Categorization rule {rid}, row {idx}"
                value = (
                    _dimension_candidate(rule, row, dimension, context)
                    if audit_observer is None
                    else audit_observer.candidate(rule, row, dimension, context, idx, "rules_pass2" if macro_only_pass else "rules_pass1")
                )
                if value is None or value == default_category:
                    continue
                values = candidates[dimension].setdefault(keys[idx], {})
                values[value] = min(rid, values.get(value, rid))
                if audit_observer is not None:
                    audit_observer.contribution(audit_stage, "macro" if dimension == "macro" else "sous_macro", idx, keys[idx], value)
                # Empty participates in uniqueness but cannot supply a lookup or hit.
                if value:
                    produced[dimension] = value
            if hit_collector is not None and any(value is not None for value in produced.values()):
                hit_collector.record(2 if macro_only_pass else 1, idx, RuleHit(rule_id=rid, **produced))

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

    for rule in pass1_rules:
        if rule.get("submacro_only"):
            continue
        rid = rule["rule_id"]
        macro = rule["macro_category"]
        for idx in pending:
            if result_macro[idx] != macro:
                continue
            row = rows_as_dicts[idx]
            context = f"Categorization rule {rid}, row {idx} (submacro completion)"
            submacro = (
                _dimension_candidate(rule, row, "submacro", context)
                if audit_observer is None
                else audit_observer.candidate(rule, row, "submacro", context, idx, "rules_submacro_completion")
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
    ai_confidence_threshold: float = 0.70,
    ai_batch_size: int = 30,
    ai_llm_model: Any | None = None,
    reevaluate_preexisting: bool | None = None,
    q1_key_columns: list[str] | None = None,
    audit_context: Any | None = None,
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
      - synthese_od_q1          : (optionnelle) historique Q-1 dédié, colonnes
                                  Macro_Category_Q1, Submacro_Category_Q1 et
                                  colonnes de clé (AlternativeKey par défaut)
      - synthese_od             : détail OD (écritures manuelles)
      - mapping_categorization  : mapping Excel (non utilisé directement ici,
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
      - ai_confidence_threshold : seuil d'acceptation des propositions IA
      - ai_batch_size           : taille des lots transmis au service IA
      - ai_llm_model            : modèle transmis au service IA, optionnel
      - audit_context           : runtime latéral facultatif ; admissions et preuves
                                  des invocations, sans assertion de complétude

    Retourne un tuple (DataFrame catégorisé, fdi_stats) où fdi_stats contient :
      - total_rows   : nombre total de lignes dans la source synthese_od
      - fdi_rows     : nombre de lignes conservées dans le périmètre FDI avec
                       une ``Key``, y compris celles non soumises aux règles
      - not_fdi_rows : nombre de lignes exclues (valeur « Not FDI »)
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
    Si la colonne ``STATS_RECAT_COL`` est présente, seules les lignes dont
    la valeur est différente de ``NOT_FDI_VALUE`` sont soumises aux règles.
    Si la colonne est absente, toutes les lignes restent dans le périmètre FDI.
    L'éligibilité à la catégorisation dépend ensuite des catégories et du mode.

    Ce filtre est propre au pipeline Python et n'existe pas dans le workflow
    EasyMorph.  Cette divergence a été explicitement validée : elle n'est
    pas un oubli mais un choix de design pour exclure les écritures hors
    périmètre FDI avant la catégorisation.

    **Le DataFrame retourné ne contient que les lignes FDI.**  Les lignes
    « Not FDI » sont exclues du résultat.  Les métriques Not FDI sont
    disponibles dans ``fdi_stats`` (second élément du tuple retourné).
    Ne pas réinjecter les lignes Not FDI dans le résultat : cela
    fausserait ``n_rows_out`` (engine.py), ``coverage_pct`` (controls.py)
    et le check ``result.empty`` qui dépendent de ``len(result)``.
    """
    reevaluate_preexisting = resolve_manual_entries_reevaluation(reevaluate_preexisting)
    df_all = sources["synthese_od"].copy()
    total_rows = len(df_all)
    original_positions = list(range(total_rows)) if audit_context is not None else []

    # --- Filtre FDI ---
    if STATS_RECAT_COL in df_all.columns:
        fdi_mask = df_all[STATS_RECAT_COL].astype(str).str.strip() != NOT_FDI_VALUE
        df = df_all[fdi_mask].copy()
        if audit_context is not None:
            audit_context.record_admissions(
                "synthese_od",
                (position for position, kept in zip(original_positions, fdi_mask.tolist(), strict=True) if not kept),
                excluded=True,
                reason="not_fdi",
                filter_ref=audit_context.store.add_resource(
                    _audit_json({"filter": "not_fdi@1", "column": STATS_RECAT_COL, "excluded_value": NOT_FDI_VALUE})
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
    eligible_pass2 = [eligible_pass1[idx] and result_macro[idx] == default_category for idx in range(n)]
    pass2_context = df.copy()
    pass2_context["Macro_Category"] = result_macro
    pass2_context["Submacro_Category"] = result_submacro
    if pass2_rules:
        _evaluate_pass(
            pass2_context,
            pass2_rules,
            eligible_pass2,
            result_macro,
            result_submacro,
            result_rule_id,
            result_conflict,
            result_macro_conflict,
            result_submacro_conflict,
            default_category,
            macro_only_pass=True,
            hit_collector=hit_collector,
            **cast(dict[str, Any], {"audit_observer": audit_observer} if audit_observer is not None else {}),
        )
    finish_stage(
        "rules_pass2",
        "RULES_2",
        eligible_pass2,
        [
            ("conflict" if result_conflict[idx] else "no_match") if eligible_pass2[idx] and result_macro[idx] == default_category else ""
            for idx in range(n)
        ],
        {"reconciliation_dimension": "macro", "rules_count": len(pass2_rules)},
    )

    # Q1 only resolves residuals; a reliable macro is imposed on its submacro lookup.
    stage_started_at = datetime.now(UTC).isoformat()
    stage_started = time.monotonic()
    reliable_macro = [result_macro[idx] not in ("", default_category) and not result_macro_conflict[idx] for idx in range(n)]
    q1_eligible = [eligible_pass1[idx] and not reliable_macro[idx] for idx in range(n)]
    q1_completion = [
        (eligible_pass1[idx] or completion_candidates[idx])
        and reliable_macro[idx]
        and (result_submacro[idx] == default_category or result_submacro_conflict[idx])
        for idx in range(n)
    ]
    q1_df = sources.get(Q1_SOURCE_NAME, df_all)
    q1_history_available = _is_q1_history_available(q1_df, key_columns)
    if audit_observer is not None and q1_history_available:
        audit_observer.capture_history(
            Q1_SOURCE_NAME if Q1_SOURCE_NAME in sources else "synthese_od",
            _q1_keys(q1_df, key_columns),
            q1_df[Q1_MACRO_COL].tolist(),
            q1_df[Q1_SUBMACRO_COL].tolist(),
        )
    q1_mapping, q1_ambiguous_keys = _build_q1_mapping_with_stats(q1_df, key_columns) if q1_history_available else ({}, frozenset())
    q1_resolved, q1_macros, q1_submacros, q1_rationales = _apply_q1_resolution(df, q1_mapping, default_category, q1_eligible, key_columns)
    for idx in range(n):
        if q1_resolved[idx]:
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
        _build_q1_submacro_mapping(q1_df, key_columns) if q1_history_available else {},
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
        eligible_pass1[idx] and (result_macro[idx] == default_category or result_submacro[idx] == default_category or initial_conflict[idx])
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
            )

        arbitration_service: Any | None = None
        completion_indices: list[int] = []
        if completion_active and any(completion_residual):
            arbitration_service = build_service()
            for idx in range(n):
                if not completion_residual[idx]:
                    continue
                if arbitration_service.submacro_catalogue(result_macro[idx]):
                    completion_indices.append(idx)
                else:
                    ai_stats["submacro_completion"]["skipped_no_catalogue"] += 1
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
            arbitration_results = arbitration_service.arbitrate_all(
                entries_to_arbitrate,
                llm_model=ai_llm_model,
                **({"observer": audit_observer.ai_observer()} if audit_observer is not None else {}),
            )

            for arb in arbitration_results:
                idx = arb.row_id
                solicited[idx] = True
                technical_failure[idx] = arb.technical_failure
                result_confidence[idx] = arb.confidence
                result_rationale[idx] = arb.rationale if arb.rationale is not None else ""
                if (
                    arb.macro_category != default_category
                    and arb.submacro_category != default_category
                    and arb.confidence >= ai_confidence_threshold
                ):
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
            completion_results = arbitration_service.arbitrate_all(
                completion_entries,
                llm_model=ai_llm_model,
                mode="submacro_only",
                **({"observer": audit_observer.ai_observer()} if audit_observer is not None else {}),
            )

            for arb in completion_results:
                idx = arb.row_id
                solicited[idx] = True
                technical_failure[idx] = arb.technical_failure
                result_confidence[idx] = arb.confidence
                result_rationale[idx] = arb.rationale if arb.rationale is not None else ""
                submacro_proposed = arb.submacro_category != default_category
                if submacro_proposed and arb.confidence >= ai_confidence_threshold and arb.macro_category == result_macro[idx]:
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
                    if submacro_proposed:
                        result_ai_rejection[idx] = (
                            "AI submacro proposal not retained: "
                            f"score {arb.confidence:g} < configured acceptance threshold {ai_confidence_threshold:g}."
                        )
                    else:
                        result_ai_rejection[idx] = "AI submacro proposal not retained: no valid submacro proposed."
                    result_source[idx] = "AI_UNRESOLVED"
                if audit_observer is not None:
                    audit_observer.ai_decision(
                        idx, ai_outcome[idx] == "accepted", arb.macro_category, arb.submacro_category, True, arb.technical_failure
                    )
    ai_reasons = [
        (ai_outcome[idx] if ai_outcome[idx] != "accepted" else "") if solicited[idx] else "not_solicited" if ai_eligible[idx] else ""
        for idx in range(n)
    ]
    finish_stage("ai", "AI", ai_eligible, ai_reasons, {"reconciliation_dimension": "pair"})
    ai_stats["duration_s"] = stages[-1]["duration_s"]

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
    df["ai_solicited"] = solicited
    df["ai_outcome"] = ai_outcome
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
        if q1_resolved[idx]:
            explanation = "Qualified, unambiguous Q-1 history reused after rules, without AI reevaluation."
        elif completion_q1_resolved[idx]:
            explanation += " Reliable macro kept. Submacro reused from qualified, unambiguous Q-1 history, without an AI call."
        elif completion_rule_resolved[idx]:
            explanation += f" Pre-existing macro kept. Submacro from rule {result_rule_id[idx]}, without an AI call."
        elif completion_eligible[idx]:
            completion_note = (
                result_ai_rejection[idx] or "Submacro proposed by AI and retained using the configured acceptance threshold."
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
            explanation += " " + (result_ai_rejection[idx] or "AI proposal retained using the configured acceptance threshold.")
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
        confidence_labels.append(label)
        history_note = Q1_UNAVAILABLE_NOTE if not q1_history_available and eligible_pass1[idx] else ""
        result_detail[idx] = " ".join(part for part in (result_detail[idx], f"Confidence {label}: {explanation}", history_note) if part)
    df[OUT_CATEGORIZATION_CONFIDENCE] = confidence_labels
    df[OUT_CATEGORIZATION_RATIONALE] = result_rationale
    df[OUT_CATEGORIZATION_CONFIDENCE_DETAIL] = result_detail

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

    if df.empty:
        raise ValueError(
            "manual_entries_categorization.apply_rules a produit 0 ligne FDI. "
            f"La source synthese_od contenait {total_rows} ligne(s) au total, "
            f"dont {fdi_stats['not_fdi_rows']} exclue(s) (Not FDI) et {blank_rows} sans Key. "
            "Un résultat vide produirait un contrôle « tout ok » silencieux."
        )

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
    fdi_stats["campaign_summary"]["rule_activity"] = compute_rule_activity(
        _rule_refs(pass1_rules, pass2_rules),
        hit_collector.hits_by_line(),
        rows_evaluated=int(sum(eligible_pass1[idx] or eligible_pass2[idx] or completion_rule_mask[idx] for idx in range(n))),
    )

    if audit_observer is not None:
        audit_observer.final_references(result_macro, result_submacro, (macro_resolved_by, submacro_resolved_by))
        audit_observer.results(result_macro, result_submacro, (macro_resolved_by, submacro_resolved_by), total_rows)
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
