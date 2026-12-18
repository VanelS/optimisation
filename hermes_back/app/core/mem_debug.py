"""Utilitaire de suivi mémoire pour le debug OOM.
Lit /proc/self/status sur Linux (OpenShift) pour obtenir VmRSS et VmPeak
sans dépendance externe. Tombe sur psutil si disponible, sinon renvoie -1.
Usage :
    from app.core.mem_debug import log_mem
    log_mem("avant write_excel")
    ...
    log_mem("après write_excel")
"""
import gc
import os
from pathlib import Path
from loguru import logger
_PROC_STATUS = Path("/proc/self/status")
def _read_proc_status() -> dict[str, int]:
    """Parse /proc/self/status pour les métriques mémoire (en Mo)."""
    result: dict[str, int] = {}
    try:
        text = _PROC_STATUS.read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith(("VmRSS:", "VmPeak:", "VmSize:", "VmSwap:", "RssAnon:", "RssFile:")):
                parts = line.split()
                key = parts[0].rstrip(":")
                value_kb = int(parts[1])
                result[key] = value_kb // 1024  # Ko → Mo
    except (OSError, ValueError, IndexError):
        pass
    return result
def _read_psutil() -> dict[str, int]:
    """Fallback via psutil si /proc n'est pas disponible."""
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        proc = psutil.Process(os.getpid())
        info = proc.memory_info()
        return {
            "rss": info.rss // (1024 * 1024),
            "vms": info.vms // (1024 * 1024),
        }
    except Exception:
        return {}
def get_mem_mb() -> dict[str, int]:
    """Renvoie les métriques mémoire du processus courant en Mo."""
    metrics = _read_proc_status()
    if not metrics:
        metrics = _read_psutil()
    return metrics
def mem_debug_enabled() -> bool:
    """Debug mode only (LOG_LEVEL=DEBUG): the measurements walk whole DataFrames and force garbage collections,
    which costs seconds on every run."""
    from app import config  # pylint: disable=import-outside-toplevel

    return str(config.settings.log_level).strip().upper() == "DEBUG"


def log_mem(label: str, *, collect: bool = False) -> dict[str, int]:
    """Log les métriques mémoire avec un label descriptif.
    Si `collect=True`, force un gc.collect() avant la mesure pour
    distinguer la mémoire réellement retenue de celle en attente de GC.
    Hors mode debug : rien n'est mesuré, rend {}.
    """
    if not mem_debug_enabled():
        return {}
    if collect:
        gc.collect()
    metrics = get_mem_mb()
    if metrics:
        parts = " | ".join(f"{k}={v} Mo" for k, v in sorted(metrics.items()))
        logger.warning(f"[MEM_DEBUG] {label} → {parts}")
    else:
        logger.warning(f"[MEM_DEBUG] {label} → (mesure indisponible)")
    return metrics
def log_dataframe_mem(label: str, df: "object") -> None:
    """Log la taille mémoire d'un DataFrame pandas (mode debug seulement)."""
    if not mem_debug_enabled():
        return
    try:
        import pandas as pd  # pylint: disable=import-outside-toplevel
        if isinstance(df, pd.DataFrame):
            deep = df.memory_usage(deep=True).sum() / (1024 * 1024)
            shallow = df.memory_usage(deep=False).sum() / (1024 * 1024)
            logger.warning(
                f"[MEM_DEBUG] DataFrame {label} — {len(df)} lignes × {len(df.columns)} cols | shallow={shallow:.1f} Mo | deep={deep:.1f} Mo"
            )
    except Exception as exc:
        logger.warning(f"[MEM_DEBUG] DataFrame {label} — mesure échouée: {exc}")

