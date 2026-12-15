"""Résolution des données interrogées par les outils du chatbot des écritures manuelles.

Fait le lien entre une exécution autorisée et ``manual_entries_chat_tools`` (module pur) :
parquet jugé du run, suivi de validation et exécution d'une autre période. Accès disque et
SQLite bloquants : à appeler depuis un endpoint synchrone uniquement.

Autorisation : le périmètre de l'utilisateur est vérifié pour l'exécution de la conversation
et, à nouveau, pour toute exécution de comparaison. Une exécution hors périmètre, d'un autre
contrôle ou inexistante produit le même message : son existence n'est pas révélée.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd

from app.core import categorization_workflow as workflow_store
from app.core import repository
from app.core.scope import Scope, is_run_in_scope
from app.core.utils_io import confine, validate_identifier
from app.domain.audit_queries import AuditQueryError
from app.services import categorization_evaluation_source as evaluation_source
from app.services import categorization_evaluations as evaluations
from app.services.ai.manual_entries_chat_tools import CATEGORIZATION_CONTROL_ID, ENTRY_CONTROL_IDS, EntriesToolContext, ToolInputError

if TYPE_CHECKING:
    from app.api.deps import AppContext

logger = logging.getLogger(__name__)

_PROCESSED_STEP = "processed"
_SUCCEEDED = "succeeded"
_PERIOD_PATTERN = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])(-[0-9]{2})?$")
_MAX_CANDIDATE_RUNS = 200
_UNKNOWN_RUN = "Exécution introuvable ou hors périmètre pour ce contrôle."


def _processed_parquet(ctx: AppContext, found: Mapping[str, Any]) -> Path | None:
    """Le parquet jugé du run, trouvé par motif comme pour section_setting ; None s'il a été purgé."""
    control_id = validate_identifier(str(found["control_id"]), field="control_id")
    directory = confine(ctx.untracked_dir, "runs", control_id, str(found["run_id"]))
    matches = sorted(directory.glob(f"*_{_PROCESSED_STEP}_*.parquet"))
    return matches[-1] if matches else None


def _validation(ctx: AppContext, found: Mapping[str, Any], scope: Scope) -> Mapping[str, Any]:
    """Suivi de validation, lu par les services qui alimentent déjà l'écran d'évaluation."""
    run_id = str(found["run_id"])
    try:
        root = confine(ctx.untracked_dir, "runs", CATEGORIZATION_CONTROL_ID, run_id)
        selection = evaluation_source.select_mode(found, root, run_id)
        summary = evaluations.summary(ctx.db_path, root, selection.reference, run_id, found)
    except (AuditQueryError, ValueError, OSError, KeyError, TypeError) as exc:
        logger.info("Suivi de validation indisponible pour le chat (run=%s) : %s", run_id, type(exc).__name__)
        return {"available": False, "reason": "la source d'évaluation de cette exécution est absente ou incomplète"}
    by_actor: list[dict[str, Any]] | None = None
    if scope.all:
        # Le détail nominatif des valideurs reste réservé aux profils qui voient tout le périmètre.
        decisions = Counter(
            str(state.get("decided_by_name") or state.get("decided_by"))
            for state in workflow_store.get_states(ctx.db_path, run_id).values()
            if state.get("workflow_state") == "validee" and (state.get("decided_by_name") or state.get("decided_by"))
        )
        by_actor = [{"name": name, "count": count} for name, count in sorted(decisions.items(), key=lambda item: (-item[1], item[0]))]
    return {
        "available": True,
        "total": summary["total"],
        "counts": summary["counts"],
        "modified_rate": summary["modified_rate"],
        "analysis": workflow_store.get_analysis(ctx.db_path, run_id),
        "by_actor": by_actor,
    }


def _effective_rules(found: Mapping[str, Any]) -> tuple[tuple[Mapping[str, Any], ...] | None, str | None]:
    """Règles réellement appliquées par le run, figées dans sa capture d'exécution ; ``(None, None)`` sans capture.

    Ce sont les règles exposées par l'API des exécutions (``effective_rules`` du manifeste public), jamais
    celles de la version courante du contrôle, qui ont pu changer depuis.
    """
    metrics = found.get("transform_metrics")
    manifest = metrics.get("execution_manifest") if isinstance(metrics, Mapping) else None
    rules = manifest.get("effective_rules") if isinstance(manifest, Mapping) else None
    if not isinstance(manifest, Mapping) or not isinstance(rules, list):
        return None, None
    source = manifest.get("rules_source")
    return tuple(rule for rule in rules if isinstance(rule, Mapping)), source if source in ("mapping", "inline") else None


def _comparable(ctx: AppContext, found: Mapping[str, Any], candidate: Mapping[str, Any] | None, scope: Scope) -> bool:
    return (
        candidate is not None
        and candidate.get("run_id") != found["run_id"]
        and candidate.get("control_id") == found["control_id"]
        and candidate.get("status") == _SUCCEEDED
        and is_run_in_scope(dict(candidate), scope, ctx.controls_root, db_path=ctx.db_path)
    )


def _comparison_run(ctx: AppContext, found: Mapping[str, Any], scope: Scope, reference: Mapping[str, Any]) -> Mapping[str, Any]:
    """Exécution réussie, du même contrôle et dans le périmètre, désignée par ``run_id`` ou ``periode`` ; à défaut la période précédente."""
    if "run_id" in reference:
        wanted = str(reference["run_id"]).strip()
        try:
            # Les identifiants du runner sont des ULID en majuscules : on valide la forme sans en changer la casse.
            validate_identifier(wanted.lower(), field="run_id")
        except ValueError:
            raise ToolInputError(_UNKNOWN_RUN) from None
        candidate = repository.get_execution(ctx.db_path, wanted)
        if candidate is None or not _comparable(ctx, found, candidate, scope):
            raise ToolInputError(_UNKNOWN_RUN)
        return candidate
    candidates = [
        run
        for run in repository.list_executions(
            ctx.db_path, control_id=str(found["control_id"]), status=_SUCCEEDED, limit=_MAX_CANDIDATE_RUNS
        )
        if run.get("control_date") and _comparable(ctx, found, run, scope)
    ]
    if "periode" in reference:
        period = str(reference["periode"]).strip()
        if not _PERIOD_PATTERN.match(period):
            raise ToolInputError("periode attend le format AAAA-MM ou AAAA-MM-JJ")
        # list_executions trie du plus récent au plus ancien : la première exécution de la période est la dernière lancée.
        matching = [run for run in candidates if str(run["control_date"]).startswith(period)]
        if not matching:
            raise ToolInputError(f"Aucune exécution réussie et accessible pour la période {period}.")
        return matching[0]
    current = found.get("control_date")
    if not current:
        raise ToolInputError("Cette exécution n'a pas de date de contrôle : indique la période à comparer avec « periode ».")
    earlier = [run for run in candidates if str(run["control_date"]) < str(current)]
    if not earlier:
        raise ToolInputError("Aucune exécution réussie et accessible d'une période antérieure pour ce contrôle.")
    latest_period = max(str(run["control_date"]) for run in earlier)
    return next(run for run in earlier if str(run["control_date"]) == latest_period)


def build_entries_tool_context(ctx: AppContext, run_id: str, scope: Scope) -> EntriesToolContext | None:
    """Contexte des outils pour ``run_id``, ou None quand les outils ne s'appliquent pas.

    None couvre : exécution inconnue, autre contrôle, exécution non réussie, hors périmètre, ou parquet purgé.
    Le chat retombe alors sur son mode sans outil, comme avant.
    """
    found = repository.get_execution(ctx.db_path, run_id)
    if found is None or found.get("control_id") not in ENTRY_CONTROL_IDS or found.get("status") != _SUCCEEDED:
        return None
    if not is_run_in_scope(found, scope, ctx.controls_root, db_path=ctx.db_path):
        return None
    parquet_path = _processed_parquet(ctx, found)
    if parquet_path is None:
        return None
    df = pd.read_parquet(parquet_path)

    def comparison(reference: Mapping[str, Any]) -> tuple[Mapping[str, Any], pd.DataFrame]:
        other = _comparison_run(ctx, found, scope, reference)
        other_path = _processed_parquet(ctx, other)
        if other_path is None:
            raise ToolInputError(f"Les données de l'exécution {other['run_id']} ne sont plus disponibles (fichiers purgés).")
        return {"run_id": other["run_id"], "control_date": other.get("control_date")}, pd.read_parquet(other_path)

    rules, rules_source = _effective_rules(found) if found["control_id"] == CATEGORIZATION_CONTROL_ID else (None, None)
    return EntriesToolContext(
        df=df,
        run_id=str(found["run_id"]),
        control_id=str(found["control_id"]),
        control_date=found.get("control_date") or None,
        validation=(lambda: _validation(ctx, found, scope)) if found["control_id"] == CATEGORIZATION_CONTROL_ID else None,
        comparison=comparison,
        rules=rules,
        rules_source=rules_source,
    )
