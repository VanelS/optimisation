"""Progression d'un run : ce qui est fait, ce qui tourne, ce qui reste.
Un run est un graphe de 4 nœuds, mais le travail long (catégorisation, arbitrage IA)
se passe À L'INTÉRIEUR d'un nœud : `current_node` seul laisse l'écran muet pendant des
heures. Ce module persiste, dans `execution_steps`, une ligne par étape (nœud ou
sous-étape) avec son statut, son compteur `done/total` et un signal de vie.
Contraintes de conception :
- **Coût borné** : `advance()` incrémente un compteur en mémoire et n'écrit en base
  qu'au plus une fois par `min_interval_s`. Les boucles chaudes (218 000 lignes et
  plus) appellent `advance()` par paquets, jamais par ligne.
- **Jamais bloquant pour le run** : toute erreur du suivi est avalée (journalisée une
  seule fois). Un contrôle financier n'échoue pas à cause de son suivi.
- **Thread du worker** : la connexion SQLite vient de `database.get_connection`, une
  par thread. Le reporter ne partage aucune connexion et ne touche jamais la boucle
  asyncio ; il est porté par un `ContextVar` posé par le runner.
- **Honnêteté** : `eta_s` ne vaut que pour l'étape feuille en cours et seulement si son
  total est connu ; sinon `None`. Pas de pourcentage global du run, il serait faux.
"""
import os
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from loguru import logger
from app.core import database
from app.core.utils_io import now_iso
NODE_LABELS: Final = {
    "data_ingestion": "Ingestion",
    "data_transformation": "Transformation",
    "process_control": "Contrôle",
    "action": "Action",
}
DEFAULT_MIN_INTERVAL_S: Final = 2.0
DEFAULT_STALL_AFTER_S: Final = 900.0
def stall_threshold_s() -> float:
    """Seuil au-delà duquel un run sans signal de vie est dit figé (HERMES_STALL_AFTER_S)."""
    try:
        return max(1.0, float(os.environ.get("HERMES_STALL_AFTER_S", DEFAULT_STALL_AFTER_S)))
    except ValueError:
        return DEFAULT_STALL_AFTER_S
class _NullReporter:
    """Reporter par défaut : tout appel est sans effet (tests, CLI, appels hors run)."""
    def plan(self, steps: Sequence[tuple[str, str]]) -> None:
        return None
    def start(self, step: str, *, total: int | None = None, unit: str | None = None, label: str | None = None) -> None:
        return None
    def set_total(self, step: str, total: int) -> None:
        return None
    def advance(self, step: str, n: int = 1) -> None:
        return None
    def finish(self, step: str) -> None:
        return None
    def fail(self, step: str, message: str | None = None) -> None:
        return None
    def heartbeat(self) -> None:
        return None
    def scope(self, prefix: str | None) -> None:
        return None
NULL_REPORTER: Final = _NullReporter()
_current: ContextVar[Any] = ContextVar("hermes_progress_reporter", default=NULL_REPORTER)
def current() -> Any:
    """Le reporter du run en cours dans ce contexte, ou `NULL_REPORTER`."""
    return _current.get()
@contextmanager
def use(reporter: Any) -> Iterator[None]:
    """Installe `reporter` pour le contexte courant, puis restaure le précédent."""
    token = _current.set(reporter)
    try:
        yield
    finally:
        _current.reset(token)
_ai_step: ContextVar[tuple[str, str] | None] = ContextVar("hermes_progress_ai_step", default=None)
def current_ai_step() -> tuple[str, str] | None:
    """(clé, libellé) de l'étape IA ouverte par l'appelant, ou `None`."""
    return _ai_step.get()
@contextmanager
def ai_step(key: str, label: str) -> Iterator[None]:
    """Désigne l'étape de suivi des lots IA, sans changer la signature des appels."""
    token = _ai_step.set((key, label))
    try:
        yield
    finally:
        _ai_step.reset(token)
class _StepState:
    __slots__ = ("done", "last_write", "total")
    def __init__(self, total: int | None) -> None:
        self.done = 0
        self.total = total
        self.last_write = float("-inf")
class ProgressReporter:
    """Écrit la progression d'UN run dans `execution_steps`. Un reporter par run."""
    def __init__(
        self,
        db_path: Path,
        run_id: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        min_interval_s: float = DEFAULT_MIN_INTERVAL_S,
    ) -> None:
        self._db_path = db_path
        self._run_id = run_id
        self._clock = clock
        self._min_interval_s = min_interval_s
        self._steps: dict[str, _StepState] = {}
        self._ordinal = 0
        self._last_beat = float("-inf")
        self._warned = False
        self._lock = threading.Lock()
        self._prefix: str | None = None
    # -- écriture ---------------------------------------------------------------
    def _write(self, query: str, params: tuple[Any, ...]) -> None:
        try:
            database.execute(self._db_path, query, params)
        except Exception as error:  # noqa: BLE001 - le suivi ne doit jamais casser le run
            if not self._warned:
                self._warned = True
                logger.warning("suivi de progression indisponible pour le run {} : {}", self._run_id, error)
    def _next_ordinal(self) -> int:
        ordinal = self._ordinal
        self._ordinal += 1
        return ordinal
    def _key(self, step: str) -> str:
        """Clé d'étape écrite en base : `step` sous le préfixe de phase courant (`scope`)."""
        return f"{self._prefix}/{step}" if self._prefix else step
    def _ensure(self, step: str, label: str | None) -> None:
        """Crée la ligne si elle manque (INSERT OR IGNORE), sans écraser une étape planifiée."""
        parent = step.rsplit("/", 1)[0] if "/" in step else None
        bare = step[len(self._prefix) + 1 :] if self._prefix and step.startswith(f"{self._prefix}/") else step
        self._write(
            "INSERT OR IGNORE INTO execution_steps (run_id, step_key, parent_key, ordinal, label, status, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (self._run_id, step, parent, self._next_ordinal(), label or NODE_LABELS.get(bare, bare), now_iso()),
        )
    # -- API publique ---------------------------------------------------------
    def scope(self, prefix: str | None) -> None:
        """Préfixe appliqué aux clés d'étape des appels suivants ; `None` l'enlève.

        Un run en plusieurs phases (`orchestrator/fused_run.py`) range les étapes de chaque phase sous la sienne
        (`enrichment/data_ingestion`) sans que les nœuds changent leurs clés.
        """
        with self._lock:
            self._prefix = prefix or None
    def plan(self, steps: Sequence[tuple[str, str]]) -> None:
        """Déclare, dans l'ordre, les étapes prévues : toutes `pending`."""
        with self._lock:
            for bare, label in steps:
                key = self._key(bare)
                self._write(
                    "INSERT OR IGNORE INTO execution_steps (run_id, step_key, parent_key, ordinal, label, status, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                    (self._run_id, key, key.rsplit("/", 1)[0] if "/" in key else None, self._next_ordinal(), label, now_iso()),
                )
    def start(self, step: str, *, total: int | None = None, unit: str | None = None, label: str | None = None) -> None:
        """Passe l'étape en `running`. Un second appel complète total/unité sans rien réinitialiser."""
        with self._lock:
            step = self._key(step)
            state = self._steps.get(step)
            if state is None:
                state = self._steps[step] = _StepState(total)
            elif total is not None:
                state.total = total
            self._ensure(step, label)
            now = now_iso()
            self._write(
                "UPDATE execution_steps SET status = 'running', total = COALESCE(?, total), unit = COALESCE(?, unit), "
                "label = COALESCE(?, label), started_at = COALESCE(started_at, ?), updated_at = ?, ended_at = NULL "
                "WHERE run_id = ? AND step_key = ?",
                (total, unit, label, now, now, self._run_id, step),
            )
            state.last_write = self._clock()
    def set_total(self, step: str, total: int) -> None:
        with self._lock:
            step = self._key(step)
            state = self._steps.setdefault(step, _StepState(total))
            state.total = total
            self._write(
                "UPDATE execution_steps SET total = ?, updated_at = ? WHERE run_id = ? AND step_key = ?",
                (total, now_iso(), self._run_id, step),
            )
    def advance(self, step: str, n: int = 1) -> None:
        """Ajoute `n` au compteur ; n'écrit en base que si `min_interval_s` est écoulé."""
        with self._lock:
            step = self._key(step)
            state = self._steps.setdefault(step, _StepState(None))
            state.done += n
            now = self._clock()
            if now - state.last_write < self._min_interval_s:
                return
            state.last_write = now
            self._write(
                "UPDATE execution_steps SET done = ?, updated_at = ? WHERE run_id = ? AND step_key = ?",
                (state.done, now_iso(), self._run_id, step),
            )
    def finish(self, step: str) -> None:
        """Clôt l'étape en `done` avec son compteur final, sans attendre l'intervalle."""
        with self._lock:
            step = self._key(step)
            state = self._steps.setdefault(step, _StepState(None))
            self._ensure(step, None)
            now = now_iso()
            self._write(
                "UPDATE execution_steps SET status = 'done', done = ?, total = COALESCE(total, NULLIF(?, 0)), "
                "started_at = COALESCE(started_at, ?), updated_at = ?, ended_at = ? WHERE run_id = ? AND step_key = ?",
                (state.done, state.done, now, now, now, self._run_id, step),
            )
    def fail(self, step: str, message: str | None = None) -> None:
        """Marque l'étape `failed`. `message` est exposé par l'API : jamais d'erreur brute."""
        with self._lock:
            step = self._key(step)
            state = self._steps.setdefault(step, _StepState(None))
            self._ensure(step, None)
            now = now_iso()
            self._write(
                "UPDATE execution_steps SET status = 'failed', done = ?, message = ?, "
                "started_at = COALESCE(started_at, ?), updated_at = ?, ended_at = ? WHERE run_id = ? AND step_key = ?",
                (state.done, message, now, now, now, self._run_id, step),
            )
    def heartbeat(self) -> None:
        """Signal de vie des étapes en cours, limité à une écriture par intervalle."""
        with self._lock:
            now = self._clock()
            if now - self._last_beat < self._min_interval_s:
                return
            self._last_beat = now
            self._write(
                "UPDATE execution_steps SET updated_at = ? WHERE run_id = ? AND status = 'running'",
                (now_iso(), self._run_id),
            )
# ---------------------------------------------------------------------------
# Lecture : signal de vie, run figé, estimation
# ---------------------------------------------------------------------------
def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
def _leaf_estimate(steps: Sequence[dict[str, Any]], now: datetime) -> float | None:
    parents_running = {s["parent_key"] for s in steps if s["status"] == "running" and s.get("parent_key")}
    for step in steps:
        if step["status"] != "running" or step["step_key"] in parents_running:
            continue
        total, done = step.get("total"), step.get("done") or 0
        started = _parse(step.get("started_at"))
        if not total or done <= 0 or done >= total or started is None:
            continue
        elapsed = (now - started).total_seconds()
        if elapsed <= 0:
            continue
        return round((total - done) / (done / elapsed), 1)
    return None
def summarize(
    steps: Sequence[dict[str, Any]],
    status: str,
    *,
    stall_after_s: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Champs dérivés exposés avec le détail : dernier signal de vie, run figé, estimation.
    Calculés à la lecture et jamais stockés : un run figé ne peut pas écrire qu'il l'est.
    """
    empty: dict[str, Any] = {"last_heartbeat_at": None, "is_stalled": False, "eta_s": None}
    if status != "running" or not steps:
        return empty
    moment = now or datetime.now(UTC)
    beats = [stamp for s in steps if (stamp := s.get("updated_at") or s.get("started_at"))]
    last = max(beats, key=lambda stamp: _parse(stamp) or datetime.min.replace(tzinfo=UTC)) if beats else None
    last_dt = _parse(last)
    threshold = stall_after_s if stall_after_s is not None else stall_threshold_s()
    stalled = last_dt is not None and (moment - last_dt).total_seconds() > threshold
    return {"last_heartbeat_at": last, "is_stalled": stalled, "eta_s": _leaf_estimate(steps, moment)}

