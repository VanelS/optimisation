"""L'application FastAPI. UNIQUE point de montage des routes.

L'API est authentifiée via SSO MyCompany (OAuth2/OIDC) : toutes les routes métier
exigent un cookie JWT valide (`access_token`) posé par `/openid` après
authentification. Seules `/api/health` et les routes SSO (`/login`, `/openid`,
`/me`, `/logout`) sont publiques par nature.

Les routes `/api/logs` sont protégées par API Key (`X-API-Key`). Si
`NXIXB_GP_API_KEY` n'est pas définie dans l'environnement, elles répondent 503,
sauf en mode développement.

En mode développement (`IS_DEV_MODE=True`), l'authentification est court-circuitée
et un utilisateur fictif admin est injecté — ne jamais activer en production. Dans
ce mode, seuls les clients locaux sont servis (`app/api/dev_mode_guard.py`).
"""

# ---------------------------------------------------------------------------
# Logging — configuré EN PREMIER, avant tout autre import applicatif.
# Loguru est le sink unique ; stdlib logging est redirigé vers lui via
# _InterceptHandler pour capturer uvicorn, SQLAlchemy et LangGraph.
# ---------------------------------------------------------------------------
import logging
import sys

from loguru import logger

from app.config import settings


class _InterceptHandler(logging.Handler):
    """Redirige stdlib logging → loguru.

    Sans ça, uvicorn, SQLAlchemy et LangGraph écrivent via stdlib et
    leurs messages n'apparaissent pas dans le fichier loguru.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno  # type: ignore[assignment]
        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back  # type: ignore[assignment]
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def _setup_logging() -> None:
    """Configure loguru comme sink unique pour toute l'application."""
    log_level = settings.log_level

    # Chemin du fichier de log : ancré sur data_dir_path (jamais sur le cwd).
    _log_file = settings.data_dir_path / "db" / "app.log"
    _log_file.parent.mkdir(parents=True, exist_ok=True)

    logger.remove()  # virer le handler stderr par défaut

    # stderr — capturé par le runtime conteneur (OpenShift, Docker…)
    logger.add(
        sys.stderr,
        level=log_level,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{line}</cyan> | {message}"
        ),
        colorize=False,  # OpenShift n'interprète pas les codes ANSI
    )

    # Fichier rotatif — le seul moyen de relire les logs après coup
    logger.add(
        _log_file,
        level="DEBUG",  # toujours DEBUG sur fichier, indépendant de LOG_LEVEL
        rotation="10 MB",
        retention="7 days",
        encoding="utf-8",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{line} | {message}",
    )

    # Brancher stdlib → loguru (uvicorn, SQLAlchemy, LangGraph…)
    logging.basicConfig(handlers=[_InterceptHandler()], level=logging.DEBUG, force=True)

    # Taire les loggers trop bavards
    for _noisy in ("httpx", "httpcore", "urllib3", "multipart"):
        logging.getLogger(_noisy).setLevel(logging.WARNING)

    logger.info(
        "Loguru configuré — niveau={} fichier={}",
        log_level,
        _log_file,
    )


# Appel immédiat — avant que quoi que ce soit d'autre soit importé
_setup_logging()

# ---------------------------------------------------------------------------
# Imports applicatifs — APRÈS _setup_logging()
# ---------------------------------------------------------------------------
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app import config
from app.api import (
    admin,
    ai_sql,
    assistant,
    auth,
    categorization_ml,
    categorization_ml_data,
    closing,
    controls,
    dashboard,
    databases,
    datasets,
    dispositions,
    evidence,
    executions,
    inputs,
    logs,
    occurrences,
    schedules,
    sources,
    templates,
    user_profiles,
    workbooks,
)
from app.api.deps import AppContext
from app.api.dev_mode_guard import DevModeLocalOnlyMiddleware
from app.api.schemas import HealthResponse
from app.api.security_headers import SecurityHeadersMiddleware
from app.core import tracking
from app.core.database import checkpoint as legacy_checkpoint
from app.core.database import init_db, initialize_raw_db
from app.core.errors import ConflictError, HermesError, NotFoundError
from app.core.utils_io import InvalidIdentifierError, PathOutsideScopeError
from app.infrastructure.activity_logger import init_logs_table

# ---------------------------------------------------------------------------
# Helpers de démarrage
# ---------------------------------------------------------------------------


def _validate_all_controls(controls_root) -> None:
    """Valide tous les JSON champion au démarrage — mode dégradé (WARNING, pas d'exception)."""
    from pathlib import Path

    from pydantic import ValidationError as PydanticValidationError

    from app.core.control_store import iter_champion_paths
    from app.main_pipeline_control.models.control_params import ControlParams

    errors: list[str] = []
    for path in iter_champion_paths(Path(controls_root)):
        try:
            ControlParams.model_validate_json(path.read_text(encoding="utf-8"))
        except PydanticValidationError as exc:
            errors.append(f"  {path.parent.name}: {exc.error_count()} erreur(s)")
        except Exception as exc:
            errors.append(f"  {path.parent.name}: lecture impossible — {exc}")

    if errors:
        # Loguru : accolades pour les placeholders, pas %s
        logger.warning(
            "{} contrôle(s) invalide(s) au démarrage :\n{}",
            len(errors),
            "\n".join(errors),
        )
    else:
        logger.info("Tous les contrôles JSON sont valides.")


class OriginValidationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin and origin not in settings.cors_origins:
                return JSONResponse(status_code=403, content={"detail": "Origin not allowed"})
            # Une écriture portée par le cookie de session vient d'un navigateur, qui envoie toujours Origin. Sans cet
            # en-tête, seul un appel sans session passe (clé d'API, outil en ligne de commande).
            if not origin and not settings.is_dev_mode and request.cookies.get(settings.session_cookie_name):
                return JSONResponse(status_code=403, content={"detail": "Origin required"})
        return await call_next(request)


# ---------------------------------------------------------------------------
# Factory principale
# ---------------------------------------------------------------------------


def create_app(app_context: AppContext | None = None) -> FastAPI:
    """Construit l'application. `app_context` sert les tests, qui pointent des
    répertoires jetables sans toucher aux variables d'environnement."""
    ctx = app_context or AppContext.from_config()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Balaye les exécutions interrompues AU DÉMARRAGE, arrête le pool à la fin.

        Le pool vit dans le processus : un redémarrage perd ce qui tournait. Les
        laisser en `running` ferait attendre indéfiniment un résultat qui n'arrivera
        jamais — les repasser en `failed` avec un motif explicite est la seule chose
        honnête (§11.1a).
        """
        ctx.ensure_directories()
        initialize_raw_db(ctx.db_path)
        assistant.service.purge_snapshots(ctx)
        swept = await asyncio.to_thread(ctx.runner.sweep_interrupted)
        if swept:
            logger.warning("{} exécution(s) marquée(s) « interrompue »", swept)

        # Initialisation SQLAlchemy (classeurs, bases, datasets, SQL généré)
        init_db()
        from app.core.database import SessionLocal
        from app.services.auth.session_service import SessionService

        with SessionLocal() as db:
            purged = SessionService().purge_expired(db)
        if purged:
            logger.info("{} session(s)/brouillon(s) expiré(s) purgé(s) au démarrage", purged)
        # Initialisation de la table de logs SQLite natif
        init_logs_table()

        # Rotation automatique des logs anciens (LOG_TTL_DAYS, défaut 90j)
        from app.infrastructure.activity_logger import log_service as _log_svc

        _log_svc.purge_old_logs()

        # Validation des JSON de contrôles au démarrage (fail-fast, mode dégradé)
        _validate_all_controls(ctx.controls_root)

        # Génération / rafraîchissement quotidien des occurrences au démarrage
        try:
            from app.jobs.daily_occurrences import run_daily_job

            run_daily_job(ctx)
        except Exception as exc:
            logger.warning("Échec initialisation des occurrences au démarrage: {}", exc)

        stop_purge = asyncio.Event()

        async def purge_loop() -> None:
            while not stop_purge.is_set():
                try:
                    await asyncio.wait_for(stop_purge.wait(), timeout=3600)
                except TimeoutError:
                    with SessionLocal() as db:
                        count = SessionService().purge_expired(db)
                    if count:
                        logger.info("{} session(s)/brouillon(s) expiré(s) purgé(s)", count)

        purge_task = asyncio.create_task(purge_loop())

        try:
            yield
        finally:
            stop_purge.set()
            await purge_task
            ctx.runner.shutdown(wait=False)
            legacy_checkpoint()
            application.state.context = None

    # La documentation interactive décrit toutes les routes : elle n'est servie qu'en mode développement.
    documented = settings.is_dev_mode
    application = FastAPI(
        title="HERMES",
        version=config.VERSION,
        description="Contrôle de données financières — API authentifiée via SSO MyCompany (OAuth2/OIDC)",
        lifespan=lifespan,
        debug=settings.debug,
        docs_url="/docs" if documented else None,
        redoc_url="/redoc" if documented else None,
        openapi_url="/openapi.json" if documented else None,
    )
    application.state.context = ctx
    # Middleware order: last-added = outermost (wraps everything below it).
    # SessionMiddleware must be innermost so its error responses are wrapped by CORS.
    # Stack from outermost to innermost:
    # SecurityHeaders → DevModeLocalOnly (development mode only) → CORS → OriginValidation → Session → app
    application.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="hermes_starlette_session",
        max_age=600,  # 10 min — suffit pour le round-trip OAuth state
        same_site="lax",
        https_only=not settings.is_dev_mode,
    )
    application.add_middleware(OriginValidationMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=config.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    if settings.is_dev_mode:
        # Tout client est administrateur dans ce mode : seuls les clients locaux sont servis, où que le serveur écoute.
        application.add_middleware(
            DevModeLocalOnlyMiddleware,
            trusted=settings.dev_mode_trusted_networks,
            trusted_hosts=settings.dev_mode_trusted_host_names,
        )
        if settings.dev_mode_trusted_networks or settings.dev_mode_trusted_host_names:
            logger.warning(
                "MODE DÉVELOPPEMENT ouvert au-delà de la machine : clients {} — hôtes {}. Chacun est administrateur sans connexion.",
                [str(network) for network in settings.dev_mode_trusted_networks],
                list(settings.dev_mode_trusted_host_names),
            )
    # Outermost: the refusals of the middlewares above carry the headers too. The interactive documentation loads its
    # own scripts, so it is left out of the content policy (it only exists in development mode).
    application.add_middleware(SecurityHeadersMiddleware, hsts=not settings.is_dev_mode, csp_exempt_paths=("/docs", "/redoc"))
    # ---------------------------------------------------------------------------
    # Routes
    # ---------------------------------------------------------------------------

    @application.get("/api/health", response_model=HealthResponse, status_code=status.HTTP_200_OK, tags=["service"])
    def health() -> HealthResponse:
        """Version et état du suivi.

        Le suivi est rendu tel qu'il est RÉELLEMENT, avertissements compris : un
        backend qui répond « ok » alors que MLflow n'écrit nulle part est exactement
        le mode d'échec que la façade de suivi rend bruyant.
        """
        warnings = list(tracking.warnings)
        if warnings and not settings.is_dev_mode:
            # Route publique : le détail d'un avertissement (adresses, chemins) reste dans les journaux du serveur.
            warnings = ["Suivi MLflow en avertissement : détail dans les journaux du serveur."]
        return HealthResponse(
            name=config.NAME,
            version=config.VERSION,
            mlflow_tracking=config.get_mlflow_tracking_active(),
            mlflow_traces=config.get_mlflow_traces_active(),
            # Route publique : hors mode développement, elle ne dit pas où MLflow range ses données.
            mlflow_tracking_uri=config.get_mlflow_tracking_uri() if settings.is_dev_mode else "",
            warnings=warnings,
        )

    # ---------------------------------------------------------------------------
    # Exception handlers — HermesError → HTTP
    # ---------------------------------------------------------------------------

    @application.exception_handler(NotFoundError)
    async def _not_found_handler(request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})

    @application.exception_handler(ConflictError)
    async def _conflict_handler(request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @application.exception_handler(InvalidIdentifierError)
    @application.exception_handler(PathOutsideScopeError)
    async def _refused_identifier_handler(request, exc: ValueError) -> JSONResponse:
        """Un identifiant ou un chemin que le magasin refuse est une erreur du client, pas une panne du serveur."""
        return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"detail": str(exc)})

    @application.exception_handler(HermesError)
    async def _hermes_error_handler(request, exc: HermesError) -> JSONResponse:
        logger.error("Erreur applicative non gérée : {}", exc, exc_info=True)
        return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content={"detail": str(exc)})

    # ---------------------------------------------------------------------------
    # Routers — pipeline de contrôle
    # ---------------------------------------------------------------------------

    for router in (
        controls.router,
        executions.router,
        inputs.router,
        templates.router,
        dispositions.router,
        evidence.router,
        dashboard.router,
        closing.router,
        schedules.router,
        occurrences.router,
        user_profiles.router,
        admin.router,
        # Before categorization_ml, whose GET /{kind} would shadow /campaigns and /taxonomy/...
        categorization_ml_data.router,
        categorization_ml.router,
    ):
        application.include_router(router)

    # Routers — auth, logs, ingestion, IA, ctrl012
    application.include_router(auth.router, prefix="/api")
    from app.api import session

    application.include_router(session.router, prefix="/api")
    application.include_router(logs.router, prefix="/api")
    application.include_router(workbooks.router, prefix="/api")
    application.include_router(databases.router, prefix="/api")
    application.include_router(datasets.router, prefix="/api")

    application.include_router(ai_sql.router, prefix="/api")
    application.include_router(assistant.router)
    application.include_router(sources.router, prefix="/api")

    return application


# ---------------------------------------------------------------------------
# Singleton applicatif — utilisé par uvicorn et le shim app/main.py
# ---------------------------------------------------------------------------
app = create_app()
