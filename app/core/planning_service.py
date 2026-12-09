"""Service d'avancement et de synchronisation des statuts de planning."""

import logging
from pathlib import Path
from typing import Any

from app.api.schemas import Planning
from app.core import repository
from app.core.planning_progress import (
    DEFAULT_STEP_TRIGGERS,
    CampaignFacts,
    ExecutionFact,
    compute_auto_status,
)

logger = logging.getLogger(__name__)


def count_unjudged_ko(
    db_path: Path,
    untracked_dir: Path | None,
    latest_exec: dict[str, Any] | None,
    period_key: str | None = None,
) -> int:
    """Compte les KO non encore jugés pour la dernière exécution terminée avec succès.

    Lit le parquet traité pour vérifier l'ensemble des KO réels et les croise avec
    les dispositions actives de la table SQLite valides pour la période.
    """
    if not latest_exec or latest_exec.get("status") != "succeeded":
        return 0

    control_id = str(latest_exec["control_id"])
    run_id = str(latest_exec["run_id"])
    if not untracked_dir:
        return int(latest_exec.get("n_new_ko") or 0)

    run_dir = untracked_dir / "runs" / control_id / run_id
    if not run_dir.exists():
        # Fallback format direct untracked/runs/run_id
        run_dir = untracked_dir / "runs" / run_id
    if not run_dir.exists():
        return int(latest_exec.get("n_new_ko") or 0)

    try:
        import pandas as pd

        from app import config_control as cc

        matches = sorted(run_dir.glob("*_step4_process_control_*.parquet"))
        if not matches:
            return int(latest_exec.get("n_new_ko") or 0)

        df = pd.read_parquet(matches[-1])
        if cc.COL_CONTROL_STATUS not in df.columns:
            return 0

        ko_df = df[df[cc.COL_CONTROL_STATUS] == "ko"]
        if ko_df.empty:
            return 0

        # Dispositions actives indexées par (identity_key, rule_name), filtrées par period_key
        active_disp = {
            (str(row["identity_key"]), str(row["rule_name"]))
            for row in repository.list_dispositions(db_path, control_id, period_key=period_key)
        }

        unjudged = 0
        for _, r in ko_df.iterrows():
            key = str(r.get(cc.COL_IDENTITY_KEY, ""))
            rule = str(r.get(cc.COL_CONTROL_RULE, ""))
            if (key, rule) not in active_disp:
                unjudged += 1
        return unjudged
    except Exception as exc:  # noqa: BLE001
        logger.warning("Erreur lors du calcul précis des KO non jugés: %s", exc)
        return int(latest_exec.get("n_new_ko") or 0)


def collect_campaign_facts(
    db_path: Path,
    untracked_dir: Path | None,
    control_id: str,
    campaign_date: str,
) -> CampaignFacts:
    """Collecte l'ensemble des faits pour une campagne."""
    latest = repository.get_latest_execution_for_campaign(db_path, control_id, campaign_date)
    latest_fact = None
    has_submitted = False
    has_submission_error = False

    if latest:
        has_submitted = True
        has_submission_error = bool(latest.get("submission_error"))
        latest_fact = ExecutionFact(
            run_id=str(latest["run_id"]),
            status=str(latest["status"]),
            submission_error=latest.get("submission_error"),
            error=latest.get("error"),
        )

    unjudged_ko = count_unjudged_ko(db_path, untracked_dir, latest)
    active_to_follow = repository.count_active_to_follow_dispositions(db_path, control_id)

    latest_send = repository.get_latest_send_for_campaign(db_path, control_id, campaign_date)
    latest_send_status = str(latest_send["status"]) if latest_send else None

    return CampaignFacts(
        latest_execution=latest_fact,
        has_submitted_execution=has_submitted,
        has_submission_error=has_submission_error,
        unjudged_ko_count=unjudged_ko,
        active_to_follow_count=active_to_follow,
        latest_send_status=latest_send_status,
    )


def refresh_campaign(
    db_path: Path,
    untracked_dir: Path | None,
    control_id: str,
    campaign_date: str,
    planning: Planning | None,
) -> None:
    """Recalcule et stocke les statuts auto pour toutes les étapes d'un planning.

    Cette fonction est strictement idempotente et ne propage aucune exception
    lorsqu'elle est invoquée depuis des hooks d'action.
    """
    if not planning or not planning.steps:
        return

    facts = collect_campaign_facts(db_path, untracked_dir, control_id, campaign_date)

    for step in planning.steps:
        trigger = step.trigger or DEFAULT_STEP_TRIGGERS.get(step.id)
        if not trigger:
            continue
        auto_st, reason = compute_auto_status(trigger, facts)
        repository.upsert_planning_step_auto_state(
            db_path,
            control_id=control_id,
            campaign_date=campaign_date,
            step_id=step.id,
            auto_status=auto_st,
            auto_reason=reason,
        )


def safe_refresh_campaign(
    db_path: Path,
    untracked_dir: Path | None,
    control_id: str,
    campaign_date: str,
    planning: Planning | None,
) -> None:
    """Version sécurisée de refresh_campaign pour les hooks (n'interrompt jamais l'action métier)."""
    try:
        refresh_campaign(db_path, untracked_dir, control_id, campaign_date, planning)
    except Exception as exc:
        logger.exception("Erreur silencieuse lors du refresh_campaign pour %s (date=%s): %s", control_id, campaign_date, exc)
