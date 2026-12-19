"""Module pur de calcul des statuts automatiques du planning.
Aucune I/O ni dépendance externe : calcul direct d'un statut et d'une raison
à partir d'un trigger et d'un dictionnaire de faits observés.
"""
from dataclasses import dataclass
from typing import Literal
StepStatus = Literal["pending", "in_progress", "done", "blocked"]
StepTrigger = Literal["data_collection", "execution", "anomaly_review", "remediation", "validation", "closure"]
DEFAULT_STEP_TRIGGERS: dict[str, StepTrigger] = {
    "step-default-1": "data_collection",
    "step-default-2": "execution",
    "step-default-3": "anomaly_review",
    "step-default-4": "remediation",
    "step-default-5": "validation",
    "step-default-6": "closure",
}
@dataclass(frozen=True)
class ExecutionFact:
    run_id: str
    status: str  # queued | running | succeeded | failed | halted
    submission_error: str | None = None
    error: str | None = None
@dataclass(frozen=True)
class CampaignFacts:
    """Faits observés pour une campagne d'un contrôle."""
    # Dernière exécution de la campagne (ou None)
    latest_execution: ExecutionFact | None = None
    # Au moins une exécution soumise avec succès
    has_submitted_execution: bool = False
    # Exécution en échec lors de la soumission
    has_submission_error: bool = False
    # Nombre d'anomalies (KO) non encore jugées
    unjudged_ko_count: int = 0
    # Nombre de dispositions ‘to_follow’ actives
    active_to_follow_count: int = 0
    # Dernier envoi enregistré (status: "succeeded" | "failed" | None)
    latest_send_status: str | None = None
def compute_auto_status(
    trigger: StepTrigger | None,
    facts: CampaignFacts,
) -> tuple[StepStatus, str]:
    """Calcule le statut automatique et le motif associé selon la table de vérité.
    Table de vérité :
    - data_collection :
        blocked     : submission_error
        done        : une exécution soumise avec succès (has_submitted_execution)
        in_progress : exécution en cours / en file (queued ou running)
        pending     : aucune exécution
    - execution :
        blocked     : dernière exécution failed
        done        : dernière exécution succeeded
        in_progress : exécution queued ou running, ou arrêtée à l'enrichissement (halted : elle attend une décision)
        pending     : aucune exécution
    - anomaly_review :
        pending     : exécution non terminée (pas d'exécution ou en cours ou en échec)
        done        : exécution réussie et KO non jugés == 0
        in_progress : exécution réussie et KO non jugés > 0
    - remediation :
        pending     : exécution non réussie ou revue non terminée (unjudged_ko_count > 0)
        in_progress : revue terminée et dispositions to_follow actives > 0
        done        : revue terminée et aucune to_follow (active_to_follow_count == 0)
    - validation :
        pending     : en v1, validation manuelle (toujours en attente d'une validation explicite)
    - closure :
        blocked     : dernier envoi en échec ('failed')
        done        : un envoi réussi ('succeeded')
        pending     : pas d'envoi ou aucun envoi complété
    """
    if trigger is None:
        return "pending", "Aucun déclencheur automatique"
    if trigger == "data_collection":
        if facts.has_submission_error or (facts.latest_execution and facts.latest_execution.submission_error):
            return "blocked", "Échec lors de la soumission de l'exécution"
        if facts.has_submitted_execution or (
            facts.latest_execution and facts.latest_execution.status in ("queued", "running", "succeeded", "failed", "halted")
        ):
            return "done", "Données collectées et exécution soumise"
        return "pending", "En attente de collecte des données"
    if trigger == "execution":
        if facts.latest_execution is None:
            return "pending", "Aucune exécution enregistrée"
        st = facts.latest_execution.status
        run_id = facts.latest_execution.run_id
        if st in ("queued", "running"):
            return "in_progress", f"Exécution en cours ({run_id})"
        if st == "succeeded":
            return "done", f"Exécution terminée avec succès ({run_id})"
        if st == "failed":
            return "blocked", f"Dernière exécution en échec ({run_id})"
        if st == "halted":
            return "in_progress", f"Exécution arrêtée à l'enrichissement ({run_id})"
        return "pending", f"Exécution {run_id} ({st})"
    if trigger == "anomaly_review":
        if facts.latest_execution is None or facts.latest_execution.status != "succeeded":
            return "pending", "En attente de succès de l'exécution"
        if facts.unjudged_ko_count > 0:
            return "in_progress", f"{facts.unjudged_ko_count} anomalie(s) non jugée(s)"
        return "done", "Toutes les anomalies ont été traitées"
    if trigger == "remediation":
        if facts.latest_execution is None or facts.latest_execution.status != "succeeded":
            return "pending", "En attente de fin d'exécution"
        if facts.unjudged_ko_count > 0:
            return "pending", "En attente de la fin de l'analyse des anomalies"
        if facts.active_to_follow_count > 0:
            return "in_progress", f"{facts.active_to_follow_count} plan(s) de remédiation à suivre"
        return "done", "Aucun plan de remédiation en attente"
    if trigger == "validation":
        return "pending", "Validation manuelle requise"
    if trigger == "closure":
        if facts.latest_send_status == "failed":
            return "blocked", "Échec lors de l'envoi / publication"
        if facts.latest_send_status == "succeeded":
            return "done", "Rapport envoyé et contrôle clôturé"
        return "pending", "En attente d'envoi du rapport"
    return "pending", f"Déclencheur {trigger} non pris en charge"

