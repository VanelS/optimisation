"""Reprise d'un run fusionné arrêté après l'enrichissement, côté API.

Seule responsabilité : traduire la demande de reprise (auteur, étapes choisies) pour l'orchestrateur et ses refus en
réponses HTTP. La route `POST /api/executions/{run_id}/continue` vérifie le périmètre puis délègue ici.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from app.api.schemas import ExecutionAccepted
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator.runner import PoolSubmissionError
from app.main_pipeline_control.step2_data_transformation.transform import categorization_steps


def continue_run(run_id: str, runner: Any, user: dict[str, Any], steps: dict[str, bool] | None) -> ExecutionAccepted:
    """Reprend le run avec les étapes choisies ; sans choix, la passe 1 seule.

    422 pour un choix invalide (étape inconnue, passe 1 décochée), 409 pour un refus de l'orchestrateur (run non
    arrêté, synthèse modifiée, étape indisponible), 503 si la reprise n'a pas pu partir : le run reste alors arrêté.
    """
    from app.api.reruns import launcher_name

    try:
        chosen = categorization_steps.parse(steps)
    except categorization_steps.StepSelectionError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    author = user.get("sub") or user.get("email")
    try:
        submitted = runner.resume(
            run_id,
            author_id=author.strip().lower() if isinstance(author, str) and author.strip() else None,
            launched_by=launcher_name(user),
            steps=chosen,
        )
    except fused_run.FusedRunError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except PoolSubmissionError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "POOL_SUBMISSION_FAILED", "message": str(error), "run_id": error.run_id},
        ) from error
    return ExecutionAccepted(**vars(submitted))
