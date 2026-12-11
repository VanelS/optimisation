"""Routes de jugement des anomalies.

Le point de tout le mécanisme tient en une phrase : *une anomalie jugée en juillet
ne doit pas ressortir « nouvelle » en août*. C'est `n_new_ko` — le chiffre que le
contrôleur regarde — qui en dépend, et il est calculé par le juge, jamais ici.

La clé d'une disposition est (contrôle, **identité MÉTIER**, règle) et jamais
`_source_row` : un numéro de ligne désigne une position. Une filiale insérée en
position 3 décale tout ce qui suit, et toutes les dispositions enregistrées
cesseraient de correspondre (§5.4e).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from ulid import ULID

from app.api.deps import AppContext, context
from app.api.schemas import DispositionRequest, DispositionResponse
from app.core import repository
from app.core.database import get_connection
from app.core.scope import Scope, ensure_in_scope, get_scope, get_user_responsible_controls, is_run_in_scope
from app.services.auth.security import get_current_user
from app.services.history_store import append_event

router = APIRouter(tags=["dispositions"], dependencies=[Depends(get_current_user)])

Context = Annotated[AppContext, Depends(context)]


@router.post(
    "/api/executions/{run_id}/rows/{identity_key}/disposition",
    response_model=DispositionResponse,
    status_code=status.HTTP_201_CREATED,
)
def judge_row(
    run_id: str,
    identity_key: str,
    payload: DispositionRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
) -> DispositionResponse:
    """Juge une anomalie depuis une exécution.

    La version du contrôle et le run sont FIGÉS au moment du jugement : sans eux, on
    ne saurait pas sur quelle définition de règle le jugement portait, et une
    disposition posée sur `v002` s'appliquerait en silence à un `v003` dont la règle
    a changé de sens.
    """
    execution = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(execution, scope, ctx.controls_root)
    assert execution is not None

    from app.services.occurrence_service import OccurrenceService

    occ_service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)

    period_key = None
    if execution.get("occurrence_id"):
        occ = occ_service.get_occurrence(execution["occurrence_id"])
        if occ:
            period_key = occ.get("period_key")
    if not period_key and execution.get("control_date"):
        period_key = str(execution["control_date"])[:7]

    valid_from, valid_until = occ_service.compute_disposition_validity(str(execution["control_id"]), period_key)

    try:
        created = repository.create_disposition(
            ctx.db_path,
            repository.NewDisposition(
                disposition_id=str(ULID()),
                control_id=str(execution["control_id"]),
                identity_key=identity_key,
                rule_name=payload.rule_name,
                judgment=payload.judgment,
                reason=payload.reason,
                author=payload.author,
                control_version=str(execution["control_version"]),
                run_id=run_id,
                valid_from_period=valid_from,
                valid_until_period=valid_until,
                reason_category=payload.reason_category,
            ),
        )
        if execution.get("occurrence_id"):
            occ_service.refresh(execution["occurrence_id"])
    except repository.DispositionConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=str(execution["control_id"]),
        action_type="disposition_created",
        description="Disposition créée",
        result="succeeded",
        user=user,
        operation_id=f"{created['disposition_id']}:created",
        run_id=run_id,
        control_version=str(execution["control_version"]),
        # La décision et son motif se lisent dans le suivi du contrôle, section par section.
        metadata={
            "identity_key": identity_key,
            "rule_name": payload.rule_name,
            "judgment": payload.judgment,
            "reason": payload.reason,
            "reason_category": payload.reason_category,
        },
    )
    conn.commit()
    return DispositionResponse(**created)


@router.get("/api/controls/{control_id}/dispositions", response_model=list[DispositionResponse], status_code=status.HTTP_200_OK)
def list_dispositions(
    control_id: str, ctx: Context, include_revoked: bool = False, scope: Scope = Depends(get_scope)
) -> list[DispositionResponse]:
    """Les dispositions d'un contrôle — actives par défaut."""
    disps = repository.list_dispositions(ctx.db_path, control_id, include_revoked=include_revoked)
    if scope.all:
        return [DispositionResponse(**row) for row in disps]

    user_controls = get_user_responsible_controls(ctx.controls_root, scope)
    is_responsible_for_control = control_id in user_controls

    filtered = []
    for d in disps:
        origin_run_id = d.get("run_id_at_disposition")
        if origin_run_id:
            run = repository.get_execution(ctx.db_path, origin_run_id)
            if run and is_run_in_scope(run, scope, ctx.controls_root) or is_responsible_for_control:
                filtered.append(DispositionResponse(**d))
        elif is_responsible_for_control:
            filtered.append(DispositionResponse(**d))
    return filtered


@router.delete("/api/dispositions/{disposition_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke(disposition_id: str, ctx: Context, user: Annotated[dict, Depends(get_current_user)], scope: Scope = Depends(get_scope)) -> None:
    """Révoque un jugement. Ne SUPPRIME pas : `revoked_at` garde la trace.

    Un DELETE ferait disparaître l'information exactement au moment où quelqu'un
    demanderait pourquoi une anomalie est réapparue.
    """
    existing = repository.get_disposition(ctx.db_path, disposition_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"disposition {disposition_id} inconnue",
        )

    # Vérification stricte du périmètre pour les contrôleurs
    if not scope.all:
        origin_run_id = existing.get("run_id_at_disposition")
        in_scope = False
        if origin_run_id:
            run = repository.get_execution(ctx.db_path, origin_run_id)
            if run and is_run_in_scope(run, scope, ctx.controls_root):
                in_scope = True

        if not in_scope:
            # Vérifier si l'utilisateur est responsable planning du contrôle
            ctrl_id = str(existing.get("control_id") or "")
            responsible_ctrls = get_user_responsible_controls(ctx.controls_root, scope)
            if ctrl_id in responsible_ctrls:
                in_scope = True

        if not in_scope:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Disposition hors périmètre ou introuvable.",
            )

    if not repository.revoke_disposition(ctx.db_path, disposition_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"disposition {disposition_id} inconnue ou déjà révoquée",
        )
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=str(existing["control_id"]),
        action_type="disposition_revoked",
        description="Disposition révoquée",
        result="succeeded",
        user=user,
        operation_id=f"{disposition_id}:revoked",
        run_id=existing.get("run_id_at_disposition"),
        control_version=str(existing["control_version_at_disposition"]),
    )
    conn.commit()
    if existing:
        conn = get_connection(ctx.db_path)
        append_event(
            conn,
            control_id=str(existing["control_id"]),
            action_type="disposition_revoked",
            description="Disposition révoquée",
            result="succeeded",
            user=user,
            operation_id=f"{disposition_id}:revoked",
            run_id=str(existing["run_id_at_disposition"]),
            control_version=str(existing["control_version_at_disposition"]),
        )
        conn.commit()
