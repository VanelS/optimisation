# app/infrastructure/activity_decorator.py
import functools
import inspect
import os
from collections.abc import Callable
from typing import Any

from app.infrastructure.activity_logger import _APP_NAME, _APP_VERSION, LogAction, log_service


def _get_app_name() -> str:
    """Résolu à chaque appel — jamais figé à l'import."""
    return os.getenv("APP_NAME", "HERMES")


def _get_app_version() -> str:
    """Résolu à chaque appel — jamais figé à l'import."""
    return os.getenv("VERSION", "0.1.0")


def _enrich_description(desc: dict) -> dict:
    """Injecte APP_NAME et VERSION dans chaque description loggée."""
    return {
        "app_name": _APP_NAME,  # ✅ valeur de activity_logger
        "version": _APP_VERSION,  # ✅ valeur de activity_logger
        **desc,
    }


def log_action(
    action: LogAction,
    initial_description: Callable[..., dict] | dict | None = None,
    success_description: Callable[[Any], dict] | None = None,
    error_description: Callable[[Exception], dict] | None = None,
):
    """
    Décorateur universel de logging d'activité.
    Supporte les fonctions sync ET async sans créer de event loop.
    Injecte automatiquement APP_NAME et VERSION dans chaque description.
    """

    def decorator(func: Callable) -> Callable:
        def _build_initial_desc(*args, **kwargs) -> dict:
            raw = (
                initial_description(*args, **kwargs)
                if callable(initial_description)
                else dict(initial_description)
                if initial_description
                else {"status": "Ongoing"}
            )
            return _enrich_description(raw)

        def _build_success_desc(result, init_desc: dict) -> dict:
            final = success_description(result) if success_description else {"status": "Success"}
            return _enrich_description({**init_desc, **final})

        def _build_error_desc(exc: Exception, init_desc: dict) -> dict:
            err = (
                error_description(exc)
                if error_description
                else {
                    "status": "Failed",
                    "error_type": type(exc).__name__,
                    "error": getattr(exc, "detail", str(exc)),
                }
            )
            return _enrich_description({**init_desc, **err})

        def _open_log(*args, **kwargs) -> tuple[int | None, dict]:
            user = _extract_user(kwargs)
            email = _get_email(user)
            full_name = _get_full_name(user)
            init_desc = _build_initial_desc(*args, **kwargs)
            log_id = log_service.add_log(
                email=email,
                full_name=full_name,
                action=action,
                description=init_desc,
            )
            return log_id, init_desc

        # ----------------------------------------------------------------
        # Wrapper ASYNC
        # ----------------------------------------------------------------
        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                log_id, init_desc = _open_log(*args, **kwargs)
                try:
                    result = await func(*args, **kwargs)
                    log_service.end_action_by_id(
                        log_id,
                        _build_success_desc(result, init_desc),
                    )
                    return result
                except Exception as exc:
                    log_service.end_action_by_id(
                        log_id,
                        _build_error_desc(exc, init_desc),
                    )
                    raise

            return async_wrapper

        # ----------------------------------------------------------------
        # Wrapper SYNC
        # ----------------------------------------------------------------
        else:

            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                log_id, init_desc = _open_log(*args, **kwargs)
                try:
                    result = func(*args, **kwargs)
                    log_service.end_action_by_id(
                        log_id,
                        _build_success_desc(result, init_desc),
                    )
                    return result
                except Exception as exc:
                    log_service.end_action_by_id(
                        log_id,
                        _build_error_desc(exc, init_desc),
                    )
                    raise

            return sync_wrapper

    return decorator


# ---------------------------------------------------------------------------
# Helpers extraction user
# ---------------------------------------------------------------------------


def _extract_user(kwargs: dict):
    for key in ("current_user", "user", "me"):
        if key in kwargs:
            return kwargs[key]
    ctx = kwargs.get("ctx")
    if ctx is not None:
        for attr in ("current_user", "user"):
            user = getattr(ctx, attr, None)
            if user is not None:
                return user
    return None


def _get_email(user) -> str:
    if user is None:
        return "unknown"
    if isinstance(user, dict):
        return user.get("email", "unknown")
    return getattr(user, "email", "unknown")


def _get_full_name(user) -> str | None:
    _KEYS = ("full_name", "name", "preferred_username", "display_name")
    if user is None:
        return None
    if isinstance(user, dict):
        for key in _KEYS:
            val = user.get(key)
            if val:
                return str(val)
        return None
    for attr in _KEYS:
        val = getattr(user, attr, None)
        if val:
            return str(val)
    return None
