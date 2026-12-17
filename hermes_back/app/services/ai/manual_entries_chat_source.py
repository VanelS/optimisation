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
import threading
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

import pandas as pd

from app import config_control as cc
from app.core import categorization_workflow as workflow_store
from app.core import repository
from app.core.scope import Scope, is_run_in_scope
from app.core.utils_io import confine, validate_identifier
from app.domain.audit_queries import AuditQueryError
from app.services import categorization_evaluation_source as evaluation_source
from app.services import categorization_evaluations as evaluations
from app.services.ai import manual_entries_knowledge as knowledge_files
from app.services.ai.manual_entries_chat_tools import CATEGORIZATION_CONTROL_ID, ENTRY_CONTROL_IDS, EntriesToolContext, ToolInputError
from app.services.ai.manual_entries_knowledge import KnowledgeBase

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


# Champs d'évaluation montrés au chat ; l'identité des opérateurs n'en fait jamais partie, les noms des
# personnes qui ont agi seulement pour les profils qui voient tout le périmètre (comme le suivi de validation).
_EVALUATION_FIELDS = (
    "status",
    "initial_macro",
    "initial_submacro",
    "business_macro",
    "business_submacro",
    "comment_code",
    "comment_label",
    "reason",
    "ticket_link",
    "datr_macro",
    "datr_submacro",
    "datr_reason",
    "datr_comment_code",
    "datr_ticket_link",
    "datr_updated_at",
    "final_macro",
    "final_submacro",
    "final_comment",
    "validated_at",
    "effective_macro",
    "effective_submacro",
    "categories_modified",
    "macro_origin",
    "submacro_origin",
    "created_at",
    "updated_at",
)
_EVALUATION_NAME_FIELDS = ("author", "datr_author", "validated_by")
_EVENT_FIELDS = ("kind", "actor_profile", "created_at", "detail")
_EVENT_NAME_FIELDS = ("actor", "actor_name")


def _source_position(found: Mapping[str, Any], row: pd.Series) -> tuple[str, str | None, int] | None:
    """Source, feuille et ordinal d'enregistrement de l'écriture, comme les compte la population d'évaluation."""
    name, sheet, physical = (row.get(column) for column in (cc.COL_SOURCE_NAME, cc.COL_SOURCE_SHEET, cc.COL_SOURCE_ROW))
    if not isinstance(name, str) or not name or physical is None or pd.isna(physical):
        return None
    try:
        ordinal = int(physical) - evaluation_source._header_rows(found)
    except (AuditQueryError, TypeError, ValueError):
        return None
    sheet_text = sheet if isinstance(sheet, str) and sheet else None
    return (name, sheet_text, ordinal) if ordinal >= 1 else None


def _entry_actions(ctx: AppContext, found: Mapping[str, Any], scope: Scope, row: pd.Series) -> Mapping[str, Any]:
    """Évaluation (CC&C, DATR, valeur finale) et chronologie des actions d'une écriture, en lecture seule."""
    run_id = str(found["run_id"])
    position = _source_position(found, row)
    if position is None:
        return {"available": False, "reason": "la position de l'écriture dans le fichier source n'est pas connue de cette exécution"}
    try:
        root = confine(ctx.untracked_dir, "runs", CATEGORIZATION_CONTROL_ID, run_id)
        selection = evaluation_source.select_mode(found, root, run_id)
        occurrence = evaluations.find_occurrence(
            ctx.db_path,
            root,
            selection.reference,
            run_id,
            source_name=position[0],
            source_sheet=position[1],
            record_ordinal=position[2],
            found=found,
        )
        if occurrence is None:
            return {"available": False, "reason": "l'écriture ne fait pas partie de la population évaluable de cette exécution"}
        row_uid = str(occurrence["row_uid"])
        events = workflow_store.list_events(ctx.db_path, run_id, row_uid)
        workflow = workflow_store.get_state(ctx.db_path, run_id, row_uid)
    except (AuditQueryError, ValueError, OSError, KeyError, TypeError) as exc:
        logger.info("Actions d'une écriture indisponibles pour le chat (run=%s) : %s", run_id, type(exc).__name__)
        return {"available": False, "reason": "la source d'évaluation de cette exécution est absente ou incomplète"}
    evaluation_fields = _EVALUATION_FIELDS + (_EVALUATION_NAME_FIELDS if scope.all else ())
    event_fields = _EVENT_FIELDS + (_EVENT_NAME_FIELDS if scope.all else ())
    return {
        "available": True,
        "names_visible": scope.all,
        "workflow_state": (workflow or {}).get("workflow_state") or "a_traiter",
        "evaluation": {name: occurrence.get(name) for name in evaluation_fields if name in occurrence},
        "events": [{name: event.get(name) for name in event_fields if name in event} for event in events],
    }


def _categorize(run_id: str, rules: tuple[Mapping[str, Any], ...] | None, rows: pd.DataFrame, mode: str) -> list[Mapping[str, Any]]:
    """Propositions du service d'arbitrage du pipeline (même prompt, même base de connaissances, mêmes règles).

    Les écritures sont présentées comme le fait le pipeline : colonnes de contexte OD, catégorie trouvée par les
    règles comme candidate (mode ``full``) ou macro imposée (mode ``submacro_only``). Rien n'est écrit ; l'appel au
    modèle est bloquant : appeler depuis un endpoint synchrone.
    """
    from app.services.ai import categorization_arbitration_service as arbitration

    if mode not in ("full", "submacro_only"):
        raise ToolInputError("mode de classification inconnu")
    arbitration_mode = cast(Literal["full", "submacro_only"], mode)
    entries: list[dict[str, Any]] = []
    for position, (_, row) in enumerate(rows.iterrows()):
        entry: dict[str, Any] = {"row_id": position}
        for column in arbitration.OD_CONTEXT_COLUMNS:
            if column in row.index and pd.notna(row[column]) and str(row[column]).strip():
                entry[column] = str(row[column]).strip()
        if mode == "submacro_only":
            entry["imposed_macro"] = str(row.get("macro_category") or "").strip()
        else:
            entry["macro_candidate"] = str(row.get("rule_macro") or "Missing").strip() or "Missing"
            entry["submacro_candidate"] = str(row.get("rule_sub_macro") or "Missing").strip() or "Missing"
            for flag in ("rule_conflict", "macro_conflict", "submacro_conflict"):
                entry[flag] = str(row.get(flag)).strip().casefold() == "true"
        entries.append(entry)
    try:
        service = arbitration.CategorizationArbitrationService(
            effective_rules=[dict(rule) for rule in rules] if rules is not None else None
        )
        results = service.arbitrate_all(entries, mode=arbitration_mode)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Fichiers de connaissance absents, modèle non configuré... : le message d'origine peut contenir des chemins.
        logger.warning("Classification à la demande indisponible (run=%s) : %s", run_id, type(exc).__name__)
        raise ToolInputError("classification indisponible : base de connaissances ou modèle IA non configuré sur ce serveur") from None
    by_row = {result.row_id: result for result in results}
    proposals: list[Mapping[str, Any]] = []
    for position in range(len(entries)):
        result = by_row.get(position)
        if result is None:
            proposals.append({"macro": "Missing", "submacro": "Missing", "confidence": 0.0, "rationale": "", "technical_failure": True})
            continue
        proposals.append(
            {
                "macro": result.macro_category,
                "submacro": result.submacro_category,
                "confidence": result.confidence,
                "rationale": result.rationale,
                "technical_failure": result.technical_failure,
            }
        )
    # Trace sans donnée d'écriture : combien d'écritures, quel mode, combien de propositions complètes.
    complete = sum(1 for item in proposals if not item["technical_failure"] and "Missing" not in (item["macro"], item["submacro"]))
    logger.info(
        "Classification à la demande (run=%s, mode=%s) : %d écritures, %d propositions complètes", run_id, mode, len(entries), complete
    )
    return proposals


# Même dossier que les fichiers de connaissance lus par l'arbitrage IA (categorization_arbitration_service).
KNOWLEDGE_DIRECTORY = Path(__file__).resolve().parents[3] / "data" / "controls" / "manual_entries_categorization"
_KNOWLEDGE_CACHE: dict[tuple[str, tuple[tuple[str, float, int], ...]], KnowledgeBase] = {}
_KNOWLEDGE_LOCK = threading.Lock()


def _knowledge(directory: Path) -> KnowledgeBase:
    """Base de connaissances relue seulement quand un de ses fichiers a changé (date et taille)."""
    signature = []
    for name in (knowledge_files.KNOWLEDGE_FILE, knowledge_files.EVENT_GLOSSARY_FILE, knowledge_files.ACRONYMS_FILE):
        try:
            stat = (directory / name).stat()
            signature.append((name, stat.st_mtime, stat.st_size))
        except OSError:
            signature.append((name, 0.0, -1))
    key = (str(directory), tuple(signature))
    with _KNOWLEDGE_LOCK:
        cached = _KNOWLEDGE_CACHE.get(key)
    if cached is not None:
        return cached
    loaded = knowledge_files.load_knowledge(directory)
    with _KNOWLEDGE_LOCK:
        _KNOWLEDGE_CACHE.clear()  # une seule version gardée : les fichiers changent rarement
        _KNOWLEDGE_CACHE[key] = loaded
    return loaded


_ML_MODEL_IN_DETAIL = re.compile(r"Frozen ML model ([0-9A-Za-z_-]+)")


def _run_model_id(found: Mapping[str, Any], row: pd.Series) -> str | None:
    """Modèle ML utilisé par l'exécution : résumé de campagne, sinon détail de confiance de l'écriture."""
    metrics = found.get("transform_metrics")
    summary = metrics.get("campaign_summary") if isinstance(metrics, Mapping) else None
    ml = summary.get("ml") if isinstance(summary, Mapping) else None
    if isinstance(ml, Mapping) and isinstance(ml.get("model_id"), str) and ml["model_id"]:
        return str(ml["model_id"])
    match = _ML_MODEL_IN_DETAIL.search(str(row.get("categorization_confidence_detail") or ""))
    return match.group(1) if match and match.group(1) != "unknown" else None


def _cell_text(value: Any) -> str:
    """Même normalisation que les features données au modèle par le pipeline (``_cell_str``)."""
    if value is None or value is pd.NA or value is pd.NaT or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).strip()


def _explain_ml(found: Mapping[str, Any], rules: tuple[Mapping[str, Any], ...] | None, row: pd.Series) -> Mapping[str, Any]:
    """Explication SHAP de la prédiction du modèle figé déployé, s'il est bien celui qu'a utilisé l'exécution."""
    from app import config
    from app.domain.categorization_ml_data import FEATURES
    from app.domain.categorization_ml_explain import explain
    from app.services import categorization_ml_bundle as bundle

    settings = config.settings
    if settings.categorization_ml_mode == "off" or not settings.categorization_ml_bundle_path:
        return {"available": False, "reason": "aucun modèle ML figé n'est configuré sur ce serveur"}
    run_model = _run_model_id(found, row)
    if run_model is None and str(row.get("categorization_source") or "") == "ML":
        return {
            "available": False,
            "reason": "l'exécution n'a pas noté le modèle ML qu'elle a utilisé : impossible de vérifier que c'est le modèle déployé",
        }
    try:
        deployed = bundle.file_sha256(settings.categorization_ml_bundle_path)[:12]
        if run_model is not None and run_model != deployed:
            return {
                "available": False,
                "reason": (
                    f"le modèle déployé ({deployed}) n'est pas celui utilisé par l'exécution ({run_model}) : "
                    "l'expliquer donnerait une explication fausse"
                ),
            }
        use_bundle_taxonomy = settings.categorization_ml_use_bundle_taxonomy or rules is None
        taxonomy = None
        if not use_bundle_taxonomy:
            from app.services.ai.categorization_arbitration_service import CategorizationArbitrationService

            taxonomy = CategorizationArbitrationService(
                effective_rules=[dict(rule) for rule in rules or ()], defer_knowledge=True
            ).effective_ml_taxonomy()
        model = bundle.load_bundle(
            settings.categorization_ml_bundle_path,
            taxonomy,
            settings.categorization_ml_bundle_sha256 or None,
            use_bundle_taxonomy=use_bundle_taxonomy,
        )
        features = {column: _cell_text(row.get(column)) for column in FEATURES if column in row.index}
        resolved_macro, resolved_submacro = str(row.get("macro_resolved_by") or ""), str(row.get("submacro_resolved_by") or "")
        imposed = _cell_text(row.get("macro_category")) if resolved_submacro == "ML" and resolved_macro != "ML" else None
        explanation = explain(model, features, imposed_macro=imposed or None)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        logger.info("Explication ML indisponible pour le chat (run=%s) : %s", found.get("run_id"), type(exc).__name__)
        return {"available": False, "reason": "le modèle ML n'a pas pu être chargé ou appliqué à cette écriture"}
    return {
        "available": True,
        "model_id": deployed,
        "run_model_id": run_model,
        "imposed_macro": imposed or None,
        "explanation": explanation,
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

    categorization = found["control_id"] == CATEGORIZATION_CONTROL_ID
    rules, rules_source = _effective_rules(found) if categorization else (None, None)
    return EntriesToolContext(
        df=df,
        run_id=str(found["run_id"]),
        control_id=str(found["control_id"]),
        control_date=found.get("control_date") or None,
        validation=(lambda: _validation(ctx, found, scope)) if categorization else None,
        comparison=comparison,
        rules=rules,
        rules_source=rules_source,
        actions=(lambda row: _entry_actions(ctx, found, scope, row)) if categorization else None,
        categorize=(lambda rows, mode: _categorize(str(found["run_id"]), rules, rows, mode)) if categorization else None,
        explain_ml=(lambda row: _explain_ml(found, rules, row)) if categorization else None,
        knowledge=_knowledge(KNOWLEDGE_DIRECTORY),
    )
