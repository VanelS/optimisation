"""Routes des templates de rapport : upload durci et catalogue.
L'upload applique les sept vérifications de §8.2 dans l'ordre, et rend les
placeholders détectés — c'est la seule façon pour l'utilisateur de voir ce que son
template attend avant de lancer un contrôle dessus.
"""
from typing import Annotated, Any
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from app import config
from app.api.deps import AppContext, context
from app.api.schemas import TemplateResponse
from app.core.utils_io import InvalidIdentifierError, PathOutsideScopeError
from app.main_pipeline_control.step4_action.postprocess import templates as template_store
from app.main_pipeline_control.step4_action.postprocess.render import DangerousTemplateError
from app.services.auth.security import get_current_user
router = APIRouter(prefix="/api/templates", tags=["templates"], dependencies=[Depends(get_current_user)])
Context = Annotated[AppContext, Depends(context)]
@router.get("", status_code=status.HTTP_200_OK)
def list_templates(ctx: Context) -> list[dict[str, Any]]:
    """Catalogue : identifiants, versions, champion."""
    return template_store.describe_templates(ctx.templates_root)
@router.post("", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
async def upload_template(
    ctx: Context,
    template_id: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
) -> TemplateResponse:
    """Upload multipart. Tout refus cite le fragment ou la limite fautive.
    Le fichier est lu ENTIÈREMENT en mémoire avant vérification, et c'est voulu :
    l'écrire d'abord pour l'analyser ensuite reviendrait à poser un fichier hostile
    sur le disque en attendant de savoir s'il est acceptable. Le plafond de taille
    (§8.2 étape 3) est ce qui rend cette lecture bornée.
    """
    content = await file.read()
    try:
        record = template_store.store_template(
            ctx.templates_root,
            template_id,
            file.filename or "",
            content,
            max_size_mb=config.get_template_max_size_mb(),
            max_unzipped_mb=config.get_template_max_unzipped_mb(),
        )
    except (
        template_store.TemplateRefusedError,
        DangerousTemplateError,
        InvalidIdentifierError,
        PathOutsideScopeError,
    ) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    return TemplateResponse(
        template_id=record.template_id,
        version=record.version,
        report_format=record.report_format,  # type: ignore[arg-type]
        sha256=record.sha256,
        placeholders=record.placeholders,
    )
