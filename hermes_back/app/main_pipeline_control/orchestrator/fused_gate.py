"""Porte d'un run fusionné : l'arrêt après l'enrichissement et le choix des étapes de la catégorisation.

Seule responsabilité : dire pourquoi le run s'arrête, quelles étapes peuvent y être choisies, valider le choix et le
tracer. Le run s'arrête toujours après l'enrichissement : pour montrer ses KO de cohérence s'il y en a (`ko`), et dans
tous les cas pour que quelqu'un choisisse les étapes à jouer (`choice`). Sans choix, seule la passe 1 tourne.

Tout tient dans le bloc `fusion` des métriques du run : `fusion.gate` (raison, KO, étapes possibles), puis à la
reprise `fusion.steps` (sélection, auteur, date) et, s'il y avait des KO, `fusion.accepted`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from loguru import logger

from app.config import settings
from app.core.database import get_connection
from app.core.utils_io import now_iso
from app.main_pipeline_control.orchestrator.fused_run import FusedRunError
from app.main_pipeline_control.step2_data_transformation.transform import categorization_steps
from app.main_pipeline_control.step2_data_transformation.transform.categorization_steps import StepSelection
from app.services.history_store import append_event

REASON_KO = "ko"
REASON_CHOICE = "choice"
#: Libellé de l'arrêt dans l'historique du run, par raison.
HALT_MESSAGES = {
    REASON_KO: "Exécution arrêtée : enrichissement incomplet",
    REASON_CHOICE: "Exécution en attente : choix des étapes de catégorisation",
}


def reason(result: Mapping[str, Any]) -> str:
    """`ko` si l'enrichissement a des KO de cohérence, `choice` sinon. Les statuts `pending` ne comptent pas."""
    return REASON_KO if int((result.get("status_counts") or {}).get("ko") or 0) > 0 else REASON_CHOICE


def _rule_columns(node: Any) -> set[str]:
    """Colonnes que lisent des règles de catégorisation : conditions simples (`column`) et arbres d'expression."""
    if isinstance(node, Mapping):
        found = set().union(*(_rule_columns(value) for value in node.values()))
        if isinstance(node.get("column"), str):
            found.add(node["column"])
        if node.get("type") == "column" and isinstance(node.get("value"), str):
            found.add(node["value"])
        return found
    if isinstance(node, list | tuple):
        return set().union(*(_rule_columns(item) for item in node))
    return set()


def escalated(result: Mapping[str, Any], options: Mapping[str, Any]) -> list[str]:
    """Contrôles « à vérifier » qui redeviennent bloquants : ils ont des écritures et une règle lit leur colonne.

    Un contrôle n'est « à vérifier » que si la donnée manquante ne peut pas changer la catégorisation ; dès qu'une
    règle de ce run lit sa colonne, ce n'est plus vrai. Seules les règles enregistrées dans le contrôle sont
    connues ici : avec un fichier de mapping, rien n'est relevé.
    """
    read = _rule_columns(options.get("categorization_rules") or [])
    checks = (result.get("transform_metrics") or {}).get("coherence_checks") or []
    return [
        check["key"]
        for check in checks
        if check.get("status") == "pending" and check.get("n_rows") and read & set(check.get("columns") or ())
    ]


def gate(result: Mapping[str, Any], frozen_sources: Iterable[str], options: Mapping[str, Any]) -> dict[str, Any]:
    """Bloc `fusion.gate` écrit à l'arrêt : la raison, le nombre de KO et les étapes qui peuvent être choisies.

    Une étape ne peut pas être choisie quand elle ne pourrait pas tourner : Q-1 sans son historique déposé au
    lancement, ML sans modèle qui décide sur ce serveur, IA coupée pour ce run. La raison est `ko` s'il y a des
    KO jugés ou un contrôle « à vérifier » redevenu bloquant (`escalated`).
    """
    available = {step: True for step in categorization_steps.ORDER}
    available[categorization_steps.Q1] = categorization_steps.Q1_SOURCE in set(frozen_sources)
    available[categorization_steps.ML] = bool(settings.categorization_ml_enabled or settings.categorization_ml_mode == "decide")
    available[categorization_steps.AI] = bool(settings.categorization_ai_enabled) and options.get("enable_ai_fallback", True) is not False
    ko = int((result.get("status_counts") or {}).get("ko") or 0)
    raised = escalated(result, options)
    return {"reason": REASON_KO if raised else reason(result), "ko": ko, "escalated": raised, "available": available}


def selection(found: Mapping[str, Any] | None, requested: Any) -> StepSelection:
    """Sélection demandée à la reprise, validée contre la porte ; sans demande, la passe 1 seule.

    Refuse (`FusedRunError`, le run reste arrêté) une sélection invalide ou une étape que la porte ne permet pas.
    """
    try:
        chosen = categorization_steps.parse(requested) or categorization_steps.DEFAULT
    except categorization_steps.StepSelectionError as error:
        raise FusedRunError(str(error)) from None
    available = (found or {}).get("available") or {}
    refused = [step for step, checked in chosen.as_dict().items() if checked and available.get(step) is False]
    if refused:
        raise FusedRunError(f"Étape indisponible pour cette exécution : {', '.join(refused)}.")
    return chosen


def acceptance(accepted: dict[str, Any], found: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Bloc `fusion.accepted`, ou None quand il n'y avait rien à accepter (ni KO, ni contrôle redevenu bloquant)."""
    raised = list((found or {}).get("escalated") or [])
    if not accepted["ko"] and not raised:
        return None
    return accepted | ({"escalated": raised} if raised else {})


def choice(chosen: StepSelection, *, author_id: str | None, launched_by: str | None) -> dict[str, Any]:
    """Bloc `fusion.steps` : les étapes choisies, par qui et quand."""
    return {"selection": chosen.as_dict(), "by": author_id, "by_name": launched_by, "at": now_iso()}


def chosen_steps(fusion: Mapping[str, Any] | None) -> dict[str, bool] | None:
    """Sélection enregistrée à la reprise, ou None pour un run qui n'en a pas."""
    recorded = ((fusion or {}).get("steps") or {}).get("selection")
    return dict(recorded) if isinstance(recorded, dict) else None


def record(
    db_path: Path,
    run_id: str,
    *,
    control_id: str,
    control_version: str,
    parent_run_id: str | None,
    accepted: Mapping[str, Any] | None,
    chosen: Mapping[str, Any],
    author_id: str | None,
    launched_by: str | None,
) -> None:
    """Historique de la reprise : le choix des étapes, et l'acceptation des KO s'il y en avait.

    La reprise est déjà partie et les métriques portent les deux décisions : une trace qui échoue ne l'arrête pas.
    """
    played = [step for step, checked in chosen["selection"].items() if checked]
    events = [("categorization_steps_chosen", f"Étapes de catégorisation choisies : {', '.join(played)}", {"steps": played})]
    if accepted is not None:
        details = {key: accepted[key] for key in ("ko", "escalated") if key in accepted}
        events.append(("enrichment_gaps_accepted", "Écarts d'enrichissement acceptés : l'exécution continue", details))
    try:
        conn = get_connection(db_path)
        for position, (action_type, description, metadata) in enumerate(events):
            append_event(
                conn,
                control_id=control_id,
                action_type=action_type,
                description=description,
                result="succeeded",
                user={"sub": author_id, "full_name": launched_by} if author_id or launched_by else None,
                system=not (author_id or launched_by),
                operation_id=f"{run_id}:continue" if position else f"{run_id}:steps",
                run_id=run_id,
                parent_run_id=parent_run_id,
                control_version=control_version,
                metadata=metadata,
            )
        conn.commit()
    except Exception as error:  # noqa: BLE001 - la reprise ne doit pas échouer sur sa trace
        logger.error("exécution {} : reprise non tracée dans l'historique ({})", run_id, error)
