"""Routes de consultation des logs d'activité.

Protégées par API Key (X-API-Key). Sans NXIXB_GP_API_KEY configurée, elles répondent 503,
sauf en mode développement.
Quatre routes :
  GET    /api/logs          → liste paginée, filtrable
  GET    /api/logs/stats    → statistiques par action et par jour
  GET    /api/logs/export   → export CSV
  DELETE /api/logs          → suppression par plage de dates
"""

import csv
import io
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Security, status
from fastapi.responses import StreamingResponse
from fastapi.security.api_key import APIKeyHeader

from app.api.schemas import LogsDeleteResponse, LogsResponse, LogsStatsResponse
from app.config import settings
from app.infrastructure.activity_logger import log_service

router = APIRouter(prefix="/logs", tags=["Logs d'activité"])

APP_NAME: str = settings.app_name
_API_KEY: str = settings.nxixb_gp_api_key

# ---------------------------------------------------------------------------
# Authentification par API Key — outil natif FastAPI
# ---------------------------------------------------------------------------

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


# Valeur de NXIXB_GP_API_KEY dans .env.example : connue de tous, elle ne vaut pas une clé.
_PLACEHOLDER_KEY = "[TO_CHANGE]"


def _require_api_key(api_key: str = Security(_api_key_header)) -> None:
    """Vérifie la clé API. Sans clé configurée, le journal reste fermé hors mode développement."""
    if not _API_KEY or _API_KEY.strip() == _PLACEHOLDER_KEY:
        if settings.is_dev_mode:
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Journal d'activité indisponible : NXIXB_GP_API_KEY n'est pas configurée.",
        )
    # Comparaison sur des octets : compare_digest refuse les chaînes qui sortent de l'ASCII. Un en-tête HTTP est lu en
    # latin-1 : le réencoder rend les octets reçus, comparés à la clé configurée telle qu'un client l'envoie (UTF-8).
    if not api_key or not secrets.compare_digest(api_key.encode("latin-1", "replace"), _API_KEY.encode("utf-8")):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="API key invalide ou absente")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _wrap(data: Any) -> dict:
    """Enveloppe la réponse sous la clé APP_NAME."""
    return {APP_NAME: data}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("", response_model=LogsResponse, status_code=status.HTTP_200_OK, summary="Consulter les logs")
def get_logs(
    action: str | None = Query(None, description="Filtrer par action (ex: RunCtrl012)"),
    email: str | None = Query(None, description="Filtrer par email (recherche partielle)"),
    from_date: str | None = Query(None, description="Date de début ISO (ex: 2025-01-01)"),
    to_date: str | None = Query(None, description="Date de fin ISO (ex: 2025-12-31)"),
    search: str | None = Query(None, description="Recherche libre sur email, full_name, description"),
    limit: int = Query(500, ge=1, le=2000),
    offset: int = Query(0, ge=0),
    _: None = Depends(_require_api_key),
) -> dict:
    actions = [action] if action else None
    result = log_service.get_logs(
        actions=actions,
        email=email,
        from_date=from_date,
        to_date=to_date,
        search=search,
        limit=limit,
        offset=offset,
    )
    return _wrap(result)


@router.get("/stats", response_model=LogsStatsResponse, status_code=status.HTTP_200_OK, summary="Statistiques des logs")
def get_logs_stats(_: None = Depends(_require_api_key)) -> dict:
    return _wrap(log_service.get_logs_stats())


@router.get("/export", status_code=status.HTTP_200_OK, summary="Export CSV des logs")
def export_logs(
    action: str | None = Query(None),
    email: str | None = Query(None),
    from_date: str | None = Query(None),
    to_date: str | None = Query(None),
    _: None = Depends(_require_api_key),
) -> StreamingResponse:
    actions = [action] if action else None
    result = log_service.get_logs(actions=actions, email=email, from_date=from_date, to_date=to_date, limit=10000)
    fieldnames = ["id", "email", "full_name", "action", "action_start_time", "action_end_time", "version", "description"]

    # Protection contre l'injection de formule côté tableur :
    # préfixer les cellules commençant par =, +, -, @ avec une apostrophe
    # pour empêcher l'exécution automatique dans Excel/Calc.
    _FORMULA_PREFIXES = ("=", "+", "-", "@")

    def _sanitize_row(row: dict) -> dict:
        sanitized = {}
        for key, val in row.items():
            if isinstance(val, str) and val and val[0] in _FORMULA_PREFIXES:
                sanitized[key] = f"'{val}"
            else:
                sanitized[key] = val
        return sanitized

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(_sanitize_row(log) for log in result["logs"])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={APP_NAME}_logs.csv"},
    )


@router.delete("", response_model=LogsDeleteResponse, status_code=status.HTTP_200_OK, summary="Supprimer des logs par plage de dates")
def delete_logs(
    from_date: str | None = Query(None),
    to_date: str | None = Query(None),
    _: None = Depends(_require_api_key),
) -> dict:
    count = log_service.delete_logs(from_date=from_date, to_date=to_date)
    return _wrap({"deleted": count})


@router.delete(
    "/purge", response_model=LogsDeleteResponse, status_code=status.HTTP_200_OK, summary="Purger les logs anciens (rotation TTL)"
)
def purge_old_logs(
    ttl_days: int = Query(90, ge=1, le=3650, description="Nombre de jours de rétention"),
    _: None = Depends(_require_api_key),
) -> dict:
    """Supprime les logs plus anciens que `ttl_days` jours.

    La valeur par défaut est 90 jours, surchargeable via la variable d'environnement
    ``LOG_TTL_DAYS`` ou directement via ce paramètre de requête.
    """
    count = log_service.purge_old_logs(ttl_days=ttl_days)
    return _wrap({"deleted": count})
