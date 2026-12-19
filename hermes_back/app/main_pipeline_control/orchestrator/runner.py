"""Exécution asynchrone des contrôles.

Un `ThreadPoolExecutor` plutôt que Celery + Redis : pas de broker à déployer, pas de
sérialisation des tâches, un seul processus à lancer. **Limite assumée** : un
redémarrage du backend perd les exécutions en cours — d'où le balayage au démarrage,
qui les repasse en `failed` plutôt que de les laisser mentir indéfiniment.

Chaque soumission est enveloppée par `tracking.propagate_context` : le contexte
OpenTelemetry qui rattache les traces au run est stocké par THREAD. Sans propagation
explicite, les traces d'un contrôle exécuté dans un worker partent hors de leur run,
et le run a l'air tracé sans l'être (§9.1).

Isolation (`HERMES_RUN_ISOLATION`, config.py) : en `process` (défaut), chaque run calcule
dans un processus à part (spawn, un run par processus, `HERMES_RUN_PROCESSES` à la fois, 2
par défaut) : un calcul lourd (génération OD, catégorisation) ne ralentit plus l'API, et sa
mémoire est rendue au système à la fin du run. Tout l'état durable passe déjà par la base,
donc rien ne change pour l'API. En `thread` (débogueur), les runs tournent dans le pool de
threads de l'API, comme avant.
"""
import json
import logging
import multiprocessing
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from loguru import logger
from ulid import ULID
from app import config
from app.core import control_store, progress, repository, tracking
from app.core.database import get_connection
from app.core.run_logging import run_log_scope
from app.core.utils_hash import sha256_file, sha256_text
from app.core.utils_io import confine, run_directory
from app.domain.audit_contracts import ExecutionRecord
from app.main_pipeline_control.graph.builder import build_graph, initial_state, validate_static
from app.main_pipeline_control.graph.execute import _next_node, execute_control
from app.main_pipeline_control.graph.nodes import NodeFailureError
from app.main_pipeline_control.graph.state import ControlState
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.orchestrator import fused_run
from app.services.audit_publication import AuditPublicationError, publish_audit
from app.services.audit_runtime import AuditRuntime, RuntimeSource
from app.services.audit_settings import AuditResourceLimits, AuditSettingsError, audit_capture_eligible, load_audit_flag
from app.services.audit_store import AuditStore
from app.services.execution_manifest import CONTROL_ID as CATEGORIZATION_CONTROL_ID
from app.services.execution_manifest import (
    ExecutionCaptureError,
    capture_execution_inputs,
    captured_audit_settings,
    discard_execution_capture,
    load_captured_execution,
    manifest_digest,
    prepare_execution_params,
    reconcile_execution_captures,
)
from app.services.history_store import append_event
WORKER_DIED = "Le processus de calcul s'est arrêté brutalement (mémoire insuffisante ?). Relancez l'exécution."


def run_isolation() -> str:
    """`process` (runs in separate processes, default) or `thread` (in the API process): HERMES_RUN_ISOLATION."""
    return config.settings.hermes_run_isolation


def run_processes() -> int:
    """How many runs compute at the same time in process isolation (each in its own process): HERMES_RUN_PROCESSES."""
    return config.settings.hermes_run_processes


def _child_logging() -> None:
    """A spawned process starts with loguru's default DEBUG sink: same console format and level as the API.

    The API's rotating app.log is left out: two processes rotating one file conflict (Windows). The run keeps its
    complete `run.log` (DEBUG) through `run_log_scope`.
    """
    logger.remove()
    logger.add(
        sys.stderr,
        level=config.settings.log_level,
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{line} | {message}",
        colorize=False,
    )


def _run_in_subprocess(
    db_path: Path, controls_root: Path, params: "ControlParams", sources: dict[str, str], run_id: str, control_date: str | None
) -> None:
    """Entry point of a worker process: the same run body as a thread run, its outcome written to the database.

    Nothing is sent back but a plain message: the state stays on disk and in the database, and a library exception
    may not survive pickling.
    """
    _child_logging()
    worker = ExecutionRunner(db_path=db_path, controls_root=controls_root, max_workers=1, isolation="thread")
    try:
        worker._run(params, sources, run_id, control_date)
    except BaseException as error:  # noqa: BLE001 - already recorded by _run_body; only text crosses the boundary
        raise RuntimeError(f"{type(error).__name__}: {error}"[:2000]) from None
    finally:
        worker.shutdown(wait=False)


class SourceMappingError(ValueError):
    """Le mapping des sources ne correspond pas à celles déclarées par le contrôle.

    Refusé AVANT la soumission, pas dans le worker : une exécution qu'on sait vouée
    à l'échec ne doit pas occuper une place du pool ni créer une ligne en base.
    """
class PoolSubmissionError(RuntimeError):
    """A durable run could not be sent to the pool; retries must not enqueue it."""
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        super().__init__(f"pool submission failed for run {run_id}; use a new confirmation key for a new attempt")
class RerunPreflightChangedError(ValueError):
    """Validated inputs or definition changed before the durable reservation."""
class AuditCapacityError(RuntimeError):
    """A frozen audit budget cannot be admitted without exceeding capacity."""
class _AuditSlots:
    """Runner-local, nonblocking admission; no I/O while holding the lock."""
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = 0
        self._limit: int | None = None
    def acquire(self, limit: int) -> None:
        if type(limit) is not int or limit <= 0:
            raise AuditCapacityError("audit.capacity_invalid")
        with self._lock:
            if self._active and limit != self._limit:
                raise AuditCapacityError("audit.capacity_policy_conflict")
            if self._active >= limit:
                raise AuditCapacityError("audit.capacity_exhausted")
            self._limit = limit
            self._active += 1
    def release(self) -> None:
        with self._lock:
            if not self._active:
                raise AuditCapacityError("audit.capacity_release_without_owner")
            self._active -= 1
            if not self._active:
                self._limit = None
@dataclass(frozen=True)
class SubmittedExecution:
    """Ce que rend `POST /executions` : un accusé, pas un résultat."""
    run_id: str
    control_id: str
    control_version: str
    status: str
def check_sources(params: ControlParams, sources: dict[str, str]) -> None:
    """Les requises doivent être présentes, les optionnelles sont facultatives.

    Une clé manquante ou en trop est un refus, jamais un défaut silencieux : un
    contrôle qui tournerait sur une seule de ses deux sources produirait un résultat
    d'apparence normale et entièrement faux.
    """
    required = set(params.required_source_names)
    declared = set(params.source_names)
    provided = set(sources)
    missing = required - provided
    unexpected = provided - declared
    if missing or unexpected:
        raise SourceMappingError(
            f"sources fournies incohérentes. Requises manquantes : {sorted(missing)} ; clés inattendues : {sorted(unexpected)}."
        )
def confine_sources(sources: dict[str, str], inputs_root: Path) -> dict[str, str]:
    """Confine chaque chemin de source sous `DATA_DIR/inputs` (§11.1c).

    Le corps de `POST /executions` porte des chemins choisis par l'appelant, sur une
    API non authentifiée. Sans confinement, `"crm": "/etc/shadow"` fait lire un
    fichier arbitraire — et son contenu ressort dans l'Excel produit.
    """
    confined: dict[str, str] = {}
    for name, raw in sources.items():
        candidate = Path(raw)
        relative = candidate.name if candidate.is_absolute() else str(candidate)
        confined[name] = str(confine(inputs_root, *Path(relative).parts))
    return confined
class _PhaseClock:
    """Durée de chaque nœud d'un run, mesurée entre deux fins de nœud.

    La première phase inclut la mise en place du graphe (limite assumée). Une
    instance par run : aucun état partagé entre exécutions du pool.
    """
    def __init__(self, started: float) -> None:
        self._last = started
        self._durations: dict[str, float] = {}
    def mark(self, node: str) -> None:
        now = time.monotonic()
        self._durations[node] = round(now - self._last, 3)
        self._last = now
    def durations(self) -> dict[str, float]:
        return dict(self._durations)
    def restore(self, durations: dict[str, float]) -> None:
        """Reprend les durées déjà mesurées (run repris après un arrêt) : elles restent avec celles de ce worker."""
        self._durations = {**durations, **self._durations}
@dataclass
class _RunAudit:
    """Owned exclusively by the worker, including its immutable publication identity."""
    runtime: AuditRuntime
    root: Path
    generation_id: str
    started_at: datetime
    primary_source: str
    input_ref: str
    strategies_ref: str
    def publish(self, manifest: dict[str, Any] | None, *, diagnostic: bool = False) -> dict[str, Any]:
        if manifest is None:
            raise ExecutionCaptureError("audit capture unavailable at publication")
        store = self.runtime.store
        if not self.runtime.failed:
            input_ref = store.add_resource(json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode())
            strategies_ref = store.add_resource(json.dumps(manifest["options"], ensure_ascii=False, allow_nan=False).encode())
            self.runtime.close()
        else:
            # Resources were captured before the graph, even if the writer aborted.
            input_ref = self.input_ref
            strategies_ref = self.strategies_ref
        snapshot = ExecutionRecord(
            execution_id=self.runtime.execution_id,
            controle_id=manifest["control_id"],
            definition_version=manifest["control_version"],
            definition_empreinte=manifest["control_digest"],
            regles_empreinte=manifest.get("effective_rules_digest"),
            code_version=manifest["audit"]["code_version"],
            capture_id=self.runtime.capture_id,
            demarree_le=self.started_at,
            terminee_le=datetime.now(UTC),
            statut="failed" if diagnostic else "succeeded",
            audit_statut="incomplet" if diagnostic else "complet",
            remplace_execution_id=manifest.get("parent_run_id"),
            generation_id=self.generation_id,
            entree_empreinte=manifest["inputs"][self.primary_source]["sha256"],
            entrees_empreinte=manifest_digest({name: entry["sha256"] for name, entry in manifest["inputs"].items()}),
            manifeste_entree_ref=input_ref,
            strategies_ref=strategies_ref,
        )
        return publish_audit(store, snapshot, artifacts_root=self.root, primary_source=self.primary_source, diagnostic=diagnostic)
class ExecutionRunner:
    """Le pool d'exécution. UN par processus.

    Il porte l'état vivant (les futures) ; la base porte l'état durable. Les deux ne
    se remplacent pas : un `GET /executions` lit la base, jamais le pool, sinon le
    redémarrage effacerait l'historique.
    """
    def __init__(
        self,
        *,
        db_path: Path,
        controls_root: Path,
        max_workers: int | None = None,
        isolation: str | None = None,
    ) -> None:
        self.db_path = db_path
        self.controls_root = controls_root
        self.isolation = isolation or run_isolation()
        if self.isolation not in ("process", "thread"):
            raise ValueError(f"isolation inconnue : {self.isolation!r}")
        # Threads also carry the assistant's reserved runs (their validation is a closure) in process isolation.
        self._pool = ThreadPoolExecutor(
            max_workers=max_workers or config.MAX_WORKERS,
            thread_name_prefix="hermes-run",
        )
        self._futures: dict[str, Future[Any]] = {}
        self._audit_slots = _AuditSlots()
        self._process_count = run_processes() if self.isolation == "process" else 0
        self._processes: ProcessPoolExecutor | None = None
        self._process_lock = threading.Lock()
        # Arguments of each run sent to a process, kept until it ends so a run never started can be sent again.
        self._process_args: dict[str, tuple[Any, ...]] = {}
        # Audit slots taken here for runs computed in another process (each process counts only its own run).
        self._process_slots: set[str] = set()
        # Une reprise à la fois : vérification, capacité d'audit et réservation forment un tout.
        self._resume_lock = threading.Lock()
    # -- cycle de vie -------------------------------------------------------
    def sweep_interrupted(self) -> int:
        """À appeler au DÉMARRAGE. Rend le nombre d'exécutions repassées en échec."""
        swept = repository.sweep_interrupted(self.db_path)
        referenced = {
            manifest["capture_root"]
            for execution in repository.list_capture_manifests(self.db_path)
            if (manifest := execution.get("execution_manifest")) and manifest.get("capture_root")
        }
        reconcile_execution_captures(config.get_untracked_dir() / "execution_captures", referenced, db_path=self.db_path)
        if swept:
            logger.warning("{} exécution(s) interrompue(s) par un redémarrage", swept)
        return swept
    def shutdown(self, *, wait: bool = True) -> None:
        """Arrête le pool. `wait=True` laisse finir ce qui tourne."""
        self._pool.shutdown(wait=wait)
        with self._process_lock:
            processes, self._processes = self._processes, None
        if processes is not None:
            processes.shutdown(wait=wait)
    # -- soumission ---------------------------------------------------------
    def submit(
        self,
        control_reference: str,
        sources: dict[str, str],
        *,
        inputs_root: Path,
        run_id: str | None = None,
        control_date: str | None = None,
        parent_run_id: str | None = None,
        rerun_key: str | None = None,
        rerun_owner: str | None = None,
        rerun_request_fingerprint: str | None = None,
        rerun_fingerprint: str | None = None,
        expected_source_shas: dict[str, str] | None = None,
        expected_control_sha256: str | None = None,
        launched_by: str | None = None,
        author_id: str | None = None,
        occurrence_id: int | None = None,
        rules_source: str | None = None,
        choice_origin: str | None = None,
        prepared_params: ControlParams | None = None,
        definition_path: Path | None = None,
        deviations: list[dict[str, Any]] | None = None,
        enrichment_read_options: dict[str, dict[str, Any]] | None = None,
        enrichment_version: str | None = None,
    ) -> SubmittedExecution:
        """Valide, insère en `queued`, PUIS soumet. L'ordre n'est pas négociable.

        Soumettre avant d'insérer laisse une fenêtre pendant laquelle le worker
        écrit `running` sur une ligne qui n'existe pas : l'UPDATE ne touche rien et
        l'exécution reste invisible jusqu'à sa fin.

        `enrichment_read_options` : options de lecture (séparateur, encodage) choisies au lancement pour des sources
        de l'enrichissement d'un run fusionné ; refusées pour tout autre lancement.
        `enrichment_version` : version d'enrichissement d'un run fusionné d'origine (relance) ; sinon celle du bloc
        `enrichment` du contrôle, à défaut le champion.
        """
        logger.debug("[submit] ▶ Début — control_reference={} run_id={} control_date={}", control_reference, run_id, control_date)
        logger.debug("[submit] Sources brutes reçues : {}", sources)
        if prepared_params is not None and definition_path is not None:
            version = control_store.ControlVersion(
                prepared_params.control_id, prepared_params.version, definition_path, prepared_params, False
            )
        else:
            version = control_store.read_control(self.controls_root, control_reference)
        logger.debug("[submit] Contrôle lu — control_id={} version={}", version.params.control_id, version.params.version)
        params = prepared_params or version.params
        if expected_control_sha256 is not None and sha256_text(params.model_dump_json()) != expected_control_sha256:
            raise RerunPreflightChangedError("historical definition changed after validation; refresh preparation")
        logger.debug("[submit] Params extraits : {}", params)
        params, sources = prepare_execution_params(params, sources, rules_source=rules_source, choice_origin=choice_origin)
        # Run fusionné (bloc `enrichment`, synthèse non fournie) : `plan` valide les sources et les deux définitions.
        fused = (
            fused_run.plan(self.controls_root, params, sources, enrichment_version=enrichment_version)
            if fused_run.is_fused(params, sources)
            else None
        )
        if fused is None:
            if enrichment_read_options:
                raise fused_run.FusedRunError("Options de lecture d'enrichissement pour un lancement qui n'en a pas.")
            check_sources(params, sources)
        logger.debug("[submit] ✅ check_sources OK")
        confined = confine_sources(sources, inputs_root)
        logger.debug("[submit] ✅ confine_sources OK — sources confinées : {}", confined)
        if fused is None:
            validate_static(params)
        else:
            fused_run.check_files(confined)
            enrichment_read_options = fused_run.read_options(fused, enrichment_read_options)
        if expected_source_shas is not None:
            actual_shas = {name: sha256_file(Path(path)) for name, path in confined.items()}
            if actual_shas != expected_source_shas:
                raise RerunPreflightChangedError("selected inputs changed after validation; refresh preparation")
        logger.debug("[submit] ✅ validate_static OK")
        identifier = run_id or str(ULID())
        logger.debug("[submit] Identifiant d'exécution généré : {}", identifier)
        capture = None
        fusion: dict[str, Any] | None = None
        fused_dir: Path | None = None
        if fused is not None:
            # Aucune capture au lancement : la synthèse n'existe pas encore. Les sources propres (Q-1) sont figées.
            fused_dir = run_directory(config.get_untracked_dir(), params.control_id, identifier)
            fusion = fused_run.launch_state(
                fused,
                fused_run.freeze_own_sources(fused, confined, fused_dir),
                definition_path=definition_path or version.path,
                deviations=deviations,
                enrichment_read_options=enrichment_read_options,
            )
        elif params.control_id == CATEGORIZATION_CONTROL_ID:
            parent = repository.get_execution(self.db_path, parent_run_id) if parent_run_id else None
            parent_manifest = ((parent or {}).get("transform_metrics") or {}).get("execution_manifest") or {}
            original_references = {
                name: entry["original_reference"]
                for name, entry in parent_manifest.get("inputs", {}).items()
                if name in confined and Path(confined[name]).resolve() == Path(entry["archived_path"]).resolve()
            }
            capture = capture_execution_inputs(
                params,
                confined,
                run_id=identifier,
                archive_root=config.get_untracked_dir() / "execution_captures",
                definition_path=definition_path or version.path,
                parent_run_id=parent_run_id,
                deviations=deviations,
                control_date=control_date,
                original_references=original_references,
            )
            if (
                expected_source_shas is not None
                and {name: entry["sha256"] for name, entry in capture.manifest["inputs"].items()} != expected_source_shas
            ):
                discard_execution_capture(capture)
                raise RerunPreflightChangedError("selected inputs changed during capture; refresh preparation")
        try:
            reserved_id = repository.create_execution(
                self.db_path,
                run_id=identifier,
                control_id=params.control_id,
                control_version=params.version,
                sources=confined,
                control_date=control_date,
                launched_by=author_id or launched_by,
                launched_by_name=launched_by,
                parent_run_id=parent_run_id,
                rerun_key=rerun_key,
                rerun_owner=rerun_owner,
                rerun_request_fingerprint=rerun_request_fingerprint,
                rerun_fingerprint=rerun_fingerprint,
                author_id=author_id,
                author_label=launched_by,
                occurrence_id=occurrence_id,
                execution_manifest=capture.manifest if capture else None,
                run_metrics={"fusion": fusion} if fusion is not None else None,
            )
        except BaseException:
            if capture:
                discard_execution_capture(capture)
            if fused_dir is not None:
                fused_run.discard_frozen(fused_dir)
            raise
        if reserved_id != identifier:
            if capture:
                discard_execution_capture(capture)
            if fused_dir is not None:
                fused_run.discard_frozen(fused_dir)
            existing = repository.get_execution(self.db_path, reserved_id)
            if existing["submission_error"]:
                raise PoolSubmissionError(reserved_id)
            return SubmittedExecution(reserved_id, existing["control_id"], existing["control_version"], existing["status"])
        logger.debug("[submit] ✅ create_execution OK — run_id={} inséré en base avec statut queued", identifier)
        # ── Snapshot des règles AVANT le lancement (capturé même si le run échoue en ingestion) ──
        try:
            rules_list = [r.model_dump() for r in params.process_control.rules]
            repository.set_rules_snapshot(self.db_path, identifier, rules=rules_list)
            logger.debug("[submit] ✅ set_rules_snapshot OK — {} règle(s)", len(rules_list))
        except Exception as error:  # noqa: BLE001
            logger.warning("[submit] ⚠️ set_rules_snapshot a échoué (non bloquant) : {}", error)
        run_sources = capture.sources if capture else confined
        if self.isolation == "process" and (capture is not None or fused is not None):
            # The audit capacity is shared by every run: it is counted here, not in the worker process.
            # A fused run has no capture yet: the same decision is taken from its plan.
            try:
                if (
                    self._acquire_audit_slot(capture.manifest)
                    if capture is not None
                    else self._acquire_fused_audit_slot(params, fused.own_sources if fused is not None else ())
                ):
                    self._process_slots.add(identifier)
            except (AuditCapacityError, AuditSettingsError) as error:
                self._record_failure(identifier, error, 0.0)
                return SubmittedExecution(identifier, params.control_id, params.version, repository.STATUS_FAILED)
        try:
            if self.isolation == "process":
                future = self._submit_to_processes(identifier, (params, run_sources, identifier, control_date))
            else:
                future = self._pool.submit(
                    # OpenTelemetry context is thread-local and needs propagation.
                    tracking.propagate_context(self._run),
                    params,
                    run_sources,
                    identifier,
                    control_date,
                )
        except Exception as error:
            self._release_process_slot(identifier)
            repository.mark_submission_failed(self.db_path, identifier, error=f"Pool submission failed ({type(error).__name__})")
            self._record_history_transition(identifier, "failed", "Soumission de l'exécution refusée", system=True)
            raise PoolSubmissionError(identifier) from error
        self._futures[identifier] = future
        # Callback de nettoyage : retire la future du dict après terminaison
        # pour éviter une croissance mémoire continue (constat §6).
        # Only this future: a run sent again to a new process pool has another one.
        def _cleanup(fut: Future, *, _rid: str = identifier) -> None:
            if self._futures.get(_rid) is fut:
                self._futures.pop(_rid, None)
        future.add_done_callback(_cleanup)
        logger.debug("[submit] ✅ Tâche soumise au pool — future={}", future)
        result = SubmittedExecution(
            run_id=identifier,
            control_id=params.control_id,
            control_version=params.version,
            status=repository.STATUS_QUEUED,
        )
        logger.debug("[submit] ✅ Fin — retour : {}", vars(result))
        return result
    def resume(self, run_id: str, *, author_id: str | None = None, launched_by: str | None = None) -> SubmittedExecution:
        """Reprend un run fusionné arrêté à l'enrichissement : sa catégorisation part malgré les KO de cohérence.

        Même run, mêmes paramètres qu'au lancement. Une seule reprise : les demandes passent une à une, et la
        transition `halted → queued` est atomique. Tout refus est une `FusedRunError` et laisse le run `halted`. Une
        reprise acceptée qui ne peut pas partir (`PoolSubmissionError`) est annulée : le run redevient `halted`, son
        enrichissement n'est pas perdu.
        """
        with self._resume_lock:
            execution = repository.get_execution(self.db_path, run_id)
            params, sources = fused_run.resume_inputs(execution, config.get_untracked_dir())
            assert execution is not None
            fusion = fused_run.state(execution) or {}
            # Comme au lancement : la capacité d'audit se compte ici, pas dans le processus de calcul. Si le processus
            # du lancement n'a pas encore rendu la sienne, le run la garde : une seule par run.
            acquired = False
            if self.isolation == "process" and run_id not in self._process_slots:
                try:
                    acquired = self._acquire_fused_audit_slot(params, fusion.get("frozen_sources") or ())
                except (AuditCapacityError, AuditSettingsError) as error:
                    raise fused_run.FusedRunError(f"Reprise impossible pour le moment : {error}") from None
                if acquired:
                    self._process_slots.add(run_id)
            accepted = fused_run.acceptance(execution, author_id=author_id, launched_by=launched_by)
            try:
                reserved = repository.reserve_continue(self.db_path, run_id, accepted=accepted)
            except Exception:
                if acquired:
                    self._release_process_slot(run_id)
                raise
            if reserved is None:
                if acquired:
                    self._release_process_slot(run_id)
                raise fused_run.FusedRunError("Seul un run arrêté à l'enrichissement peut être repris.")
            control_date = execution.get("control_date")
            try:
                if self.isolation == "process":
                    future = self._submit_to_processes(run_id, (params, sources, run_id, control_date))
                else:
                    future = self._pool.submit(tracking.propagate_context(self._run), params, sources, run_id, control_date)
            except Exception as error:
                # L'enrichissement est fait : la reprise est annulée, le run reste à reprendre.
                if acquired:
                    self._release_process_slot(run_id)
                self._cancel_resume(run_id, execution)
                raise PoolSubmissionError(run_id) from error
            self._futures[run_id] = future

            def _cleanup(fut: Future[Any], *, _rid: str = run_id) -> None:
                if self._futures.get(_rid) is fut:
                    self._futures.pop(_rid, None)

            future.add_done_callback(_cleanup)
        self._record_acceptance(run_id, params, execution, accepted, author_id=author_id, launched_by=launched_by)
        return SubmittedExecution(run_id, params.control_id, params.version, repository.STATUS_QUEUED)

    def _cancel_resume(self, run_id: str, execution: dict[str, Any]) -> None:
        """Reprise réservée qui n'a pas pu partir : le run redevient `halted`, comme avant la demande."""
        try:
            repository.release_continue(self.db_path, run_id, ended_at=execution.get("ended_at"))
        except Exception as error:  # noqa: BLE001 - l'appelant signale déjà l'envoi refusé ; le balayage du démarrage rattrape
            logger.critical("exécution {} : reprise non annulée après un envoi refusé ({})", run_id, error)

    def _record_acceptance(
        self,
        run_id: str,
        params: ControlParams,
        execution: dict[str, Any],
        accepted: dict[str, Any],
        *,
        author_id: str | None,
        launched_by: str | None,
    ) -> None:
        """Historique de la décision de continuer. La reprise est partie et `fusion.accepted` la porte déjà."""
        try:
            conn = get_connection(self.db_path)
            append_event(
                conn,
                control_id=params.control_id,
                action_type="enrichment_gaps_accepted",
                description="Écarts d'enrichissement acceptés : l'exécution continue",
                result="succeeded",
                user={"sub": author_id, "full_name": launched_by} if author_id or launched_by else None,
                system=not (author_id or launched_by),
                operation_id=f"{run_id}:continue",
                run_id=run_id,
                parent_run_id=execution.get("parent_run_id"),
                control_version=params.version,
                metadata={"ko": accepted["ko"]},
            )
            conn.commit()
        except Exception as error:  # noqa: BLE001 - la reprise ne doit pas échouer sur sa trace
            logger.error("exécution {} : acceptation des écarts non tracée dans l'historique ({})", run_id, error)

    # -- calcul dans des processus séparés ---------------------------------
    def _process_pool(self) -> ProcessPoolExecutor:
        with self._process_lock:
            if self._processes is None:
                # spawn: forking a threaded server (uvicorn, SQLite, MLflow) is unsafe, and Windows only spawns.
                # One run per process: its memory goes back to the system when the run ends.
                self._processes = ProcessPoolExecutor(
                    max_workers=self._process_count,
                    mp_context=multiprocessing.get_context("spawn"),
                    max_tasks_per_child=1,
                )
            return self._processes

    def _discard_process_pool(self, pool: ProcessPoolExecutor | None) -> None:
        """A broken pool accepts nothing more: the next submission creates a new one."""
        with self._process_lock:
            if pool is None or self._processes is not pool:
                return
            self._processes = None
        pool.shutdown(wait=False)

    def _submit_to_processes(self, run_id: str, args: tuple[Any, ...]) -> Future[Any]:
        pool = self._process_pool()
        try:
            future = pool.submit(_run_in_subprocess, self.db_path, self.controls_root, *args)
        except BrokenProcessPool:
            self._discard_process_pool(pool)
            pool = self._process_pool()
            future = pool.submit(_run_in_subprocess, self.db_path, self.controls_root, *args)
        self._process_args[run_id] = args
        self._futures[run_id] = future
        def _done(done: Future[Any], *, _rid: str = run_id, _pool: ProcessPoolExecutor = pool) -> None:
            self._on_process_done(_rid, done, _pool)

        future.add_done_callback(_done)
        return future

    def _release_process_slot(self, run_id: str) -> None:
        if run_id in self._process_slots:
            self._process_slots.discard(run_id)
            self._audit_slots.release()

    def _on_process_done(self, run_id: str, future: Future[Any], pool: ProcessPoolExecutor | None) -> None:
        """A run ends in its process, which records the outcome. Only a dead process is handled here.

        When a worker dies (memory), the pool breaks and every run it held fails with `BrokenProcessPool`:
        a run that had started is failed with a clear message; a run still waiting goes to a new pool.
        """
        if self._futures.get(run_id) not in (None, future):
            # Le run a été repris avant la fin de ce processus : ses arguments et sa capacité d'audit sont ceux du
            # processus de reprise, qui les rendra à sa propre fin.
            return
        args = self._process_args.pop(run_id, None)
        requeued = False
        try:
            if not future.cancelled() and isinstance(future.exception(), BrokenProcessPool):
                requeued = self._recover_dead_worker(run_id, args, pool)
        finally:
            if not requeued:
                self._release_process_slot(run_id)

    def _recover_dead_worker(self, run_id: str, args: tuple[Any, ...] | None, pool: ProcessPoolExecutor | None) -> bool:
        """True when the run, never started, was sent to a new pool."""
        self._discard_process_pool(pool)
        try:
            status = (repository.get_execution(self.db_path, run_id) or {}).get("status")
            if status == repository.STATUS_QUEUED and args is not None:
                logger.warning("exécution {} renvoyée vers un nouveau processus après l'arrêt d'un processus de calcul", run_id)
                self._submit_to_processes(run_id, args)
                return True
            if status in (repository.STATUS_QUEUED, repository.STATUS_RUNNING):
                logger.error("exécution {} : processus de calcul arrêté brutalement", run_id)
                repository.mark_failed(self.db_path, run_id, error=WORKER_DIED)
                self._record_history_transition(run_id, "failed", "Exécution en échec", system=True)
        except Exception as error:  # noqa: BLE001 - a callback must not raise; the startup sweep is the last resort
            logger.critical("exécution {} : échec non enregistré après l'arrêt du processus ({})", run_id, error)
        return False

    def enqueue_reserved(
        self,
        run_id: str,
        *,
        validate: Callable[[], tuple[ControlParams, dict[str, str]]],
        control_date: str | None = None,
    ) -> None:
        """Assistant-only entry: the caller has already committed a single reservation."""
        try:
            future = self._pool.submit(self._run_reserved, run_id, validate, control_date)
        except Exception:  # noqa: BLE001 - persist any pool rejection without private exception text
            repository.mark_submission_failed(self.db_path, run_id, error="assistant.pool_unavailable")
            raise PoolSubmissionError(run_id) from None
        self._futures[run_id] = future
        future.add_done_callback(lambda _: self._futures.pop(run_id, None))
    def _run_reserved(
        self,
        run_id: str,
        validate: Callable[[], tuple[ControlParams, dict[str, str]]],
        control_date: str | None,
    ) -> ControlState:
        """Use pinned business data only; do not log private paths via execute_control."""
        started = time.monotonic()
        trace_id = None
        audit = None
        publication = None
        committed = False
        final: ControlState | None = None
        audit_slot = False
        audit_suppressed = None
        try:
            execution = repository.get_execution(self.db_path, run_id)
            manifest = ((execution or {}).get("transform_metrics") or {}).get("execution_manifest")
            if manifest is not None:
                validate()  # Security/renderer checks only; returned data is never used.
                params, sources = load_captured_execution(manifest)
                if manifest["run_id"] != run_id:
                    raise ExecutionCaptureError("execution capture run mismatch")
                control_date = manifest["control_date"]
            else:
                params, sources = validate()
                params, sources = prepare_execution_params(params, sources)
                self._worker_manifest(params, run_id)
            check_sources(params, sources)
            audit_active = self._audit_runtime_active(manifest)
            audit_suppressed = self._kill_switch_reason(manifest, audit_active)
            audit_slot = self._acquire_audit_slot(manifest, audit_active)
            repository.mark_running(self.db_path, run_id)
            self._record_history_transition(run_id, "running", "Exécution démarrée", system=True)
            repository.set_rules_snapshot(self.db_path, run_id, rules=[r.model_dump() for r in params.process_control.rules])
            audit = self._open_audit(manifest, audit_active)
            with tracking.private_execution(
                run_id=run_id,
                control_id=params.control_id,
                control_version=params.version,
            ) as (active, callbacks, trace_id):
                agent = (
                    build_graph()
                    .compile()
                    .with_config(
                        {
                            "configurable": {
                                "params": params,
                                "execution_manifest": manifest,
                                "execution_db_path": self.db_path,
                                "audit_context": audit.runtime if audit else None,
                            },
                            "callbacks": callbacks,
                        }
                    )
                )
                state = initial_state(params, sources, run_id=run_id, control_date=control_date)
                final = ControlState(**state)
                for chunk in agent.stream(state, stream_mode="updates"):
                    for node, update in chunk.items():
                        final.update(update or {})
                        self._on_node(run_id, node, _next_node(node), final)
                        # Also pin the standard output renderer before the action node.
                        validate()
                counts = final.get("status_counts") or {}
                active.log_metrics({f"control/n_{status}": count for status, count in counts.items()})
                active.log_metric("control/n_rows", sum(counts.values()))
                active.log_metric("control/n_new_ko", int(final.get("n_new_ko") or 0))
                active.log_metric("duration_s", time.monotonic() - started)
                if audit:
                    publication = audit.publish(self._worker_manifest(params, run_id) or manifest)
                else:
                    active.set_tag("status", "succeeded")
            repository.mark_succeeded(
                self.db_path,
                run_id,
                state=dict(final),
                duration_s=time.monotonic() - started,
                mlflow_trace_id=trace_id,
                audit_publication=publication,
                audit_suppressed=audit_suppressed,
            )
            committed = True
            self._record_history_transition(run_id, "succeeded", "Exécution terminée avec succès", system=True)
            return final
        except BaseException as error:  # noqa: BLE001 - every worker failure must become durable and sanitized
            if committed:
                raise RuntimeError("assistant.post_execution_failed") from None
            if audit:
                self._fail_audit(audit, params, run_id, error, final, started, publication, trace_id=trace_id)
                raise RuntimeError("assistant.execution_failed") from None
            repository.mark_failed(
                self.db_path,
                run_id,
                error=str(error) if isinstance(error, (AuditCapacityError, AuditSettingsError)) else "assistant.execution_failed",
                duration_s=time.monotonic() - started,
                mlflow_trace_id=trace_id,
            )
            self._record_history_transition(run_id, "failed", "Exécution en échec", system=True)
            # Parser errors may contain source rows or private snapshot locations.
            raise RuntimeError("assistant.execution_failed") from None
        finally:
            if audit_slot:
                self._audit_slots.release()
    # -- travail du worker --------------------------------------------------
    @staticmethod
    def _captured_audit_enabled(manifest: dict[str, Any] | None) -> bool:
        return manifest is not None and bool(captured_audit_settings(manifest).get("enabled"))
    def _audit_runtime_active(self, manifest: dict[str, Any] | None) -> bool:
        """Effective audit decision of this run: captured.enabled and the runtime kill switch.

        The flag is read only for a capture that enabled the audit, once per run, so a legacy or
        disabled capture never depends on the environment. An invalid value raises: the audit is
        never silently disabled. A flag set to true cannot enable an audit the capture did not.
        """
        return self._captured_audit_enabled(manifest) and load_audit_flag()
    def _kill_switch_reason(self, manifest: dict[str, Any] | None, active: bool) -> str | None:
        return "kill_switch" if not active and self._captured_audit_enabled(manifest) else None
    def _acquire_audit_slot(self, manifest: dict[str, Any] | None, active: bool | None = None) -> bool:
        if manifest is None:
            return False
        if active is None:
            active = self._audit_runtime_active(manifest)
        if not active:
            return False
        settings = captured_audit_settings(manifest)
        limits = AuditResourceLimits(**settings["resource_limits"])
        self._audit_slots.acquire(limits.concurrent_runs)
        return True
    def _open_audit(self, manifest: dict[str, Any] | None, active: bool | None = None) -> _RunAudit | None:
        if manifest is None:
            return None
        if active is None:
            active = self._audit_runtime_active(manifest)
        if not active:
            return None
        settings = captured_audit_settings(manifest)
        if not audit_capture_eligible(manifest["control_id"], manifest["control_version"]):
            raise ExecutionCaptureError("audit requires the exact pilot capture")
        declared = settings["sources"]
        primary = [name for name, source in declared.items() if source["role"] == "ecriture"]
        if len(primary) != 1 or set(declared) != set(manifest["inputs"]):
            raise ExecutionCaptureError("audit source declaration mismatch")
        root = run_directory(config.get_untracked_dir(), manifest["control_id"], manifest["run_id"])
        generation = str(ULID())
        store = AuditStore(root, manifest["run_id"], generation, limits=AuditResourceLimits(**settings["resource_limits"]))
        try:
            input_ref = store.add_resource(json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode())
            strategies_ref = store.add_resource(json.dumps(manifest["options"], ensure_ascii=False, allow_nan=False).encode())
            sources = {
                name: RuntimeSource.from_declaration(
                    store.add_resource(json.dumps(entry, ensure_ascii=False, allow_nan=False).encode()), declared[name]
                )
                for name, entry in manifest["inputs"].items()
            }
            runtime = AuditRuntime(store, execution_id=manifest["run_id"], capture_id=Path(manifest["capture_root"]).name, sources=sources)
            return _RunAudit(runtime, root, generation, datetime.now(UTC), primary[0], input_ref, strategies_ref)
        except BaseException as error:
            store.__exit__(type(error), error, error.__traceback__)
            raise
    def _fail_audit(
        self,
        audit: _RunAudit,
        params: ControlParams,
        run_id: str,
        error: BaseException,
        final: ControlState | None,
        started: float,
        publication: dict[str, Any] | None,
        *,
        trace_id: str | None = None,
        node_durations: dict[str, float] | None = None,
    ) -> None:
        diagnostic = None
        audit.runtime.__exit__(type(error), error, error.__traceback__)
        if publication is None:
            try:
                diagnostic = audit.publish(self._worker_manifest(params, run_id), diagnostic=True)
            except (AuditPublicationError, ExecutionCaptureError, OSError, ValueError, RuntimeError):
                logger.warning("audit diagnostic unavailable for run {}", run_id)
        # Never attach a renamed success generation after a failed SQLite commit.
        try:
            repository.mark_failed(
                self.db_path,
                run_id,
                error="audit.execution_failed",
                duration_s=time.monotonic() - started,
                node=error.node if isinstance(error, NodeFailureError) else None,
                mlflow_trace_id=trace_id,
                node_durations=node_durations,
                audit_publication=diagnostic,
                transform_metrics=(final or {}).get("transform_metrics"),
            )
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as commit_error:
            if diagnostic is None:
                raise
            logger.warning("audit diagnostic commit failed for run {} ({})", run_id, type(commit_error).__name__)
            repository.mark_failed(
                self.db_path,
                run_id,
                error="audit.publication_commit_failed",
                duration_s=time.monotonic() - started,
                node_durations=node_durations,
                transform_metrics=(final or {}).get("transform_metrics"),
            )
        self._record_history_transition(run_id, "failed", "Exécution en échec", system=True)
    def _worker_manifest(self, params: ControlParams, run_id: str) -> dict[str, Any] | None:
        if params.control_id != CATEGORIZATION_CONTROL_ID:
            return None
        execution = repository.get_execution(self.db_path, run_id)
        manifest = ((execution or {}).get("transform_metrics") or {}).get("execution_manifest")
        if manifest is None:
            raise ExecutionCaptureError("categorization requires captured inputs before queued reservation")
        return manifest
    def _run(self, params: ControlParams, sources: dict[str, str], run_id: str, control_date: str | None = None) -> ControlState:
        """Exécute le run avec ses logs rattachés à `run_id` (copiés dans `run.log`) et son suivi de progression."""
        log_scope: AbstractContextManager[None] = nullcontext()
        try:
            run_dir = run_directory(config.get_untracked_dir(), params.control_id, run_id)
            log_scope = run_log_scope(run_id, run_dir)
        except (OSError, ValueError) as error:
            logger.warning("journal du run {} indisponible : {}", run_id, error)
        with log_scope, progress.use(progress.ProgressReporter(self.db_path, run_id)):
            logger.info("exécution {} dans le processus {}", run_id, os.getpid())
            return self._run_body(params, sources, run_id, control_date)
    @staticmethod
    def _begin_progress() -> None:
        """Déclare les étapes prévues (les 4 nœuds) et ouvre la première. Sans effet hors run suivi."""
        reporter = progress.current()
        reporter.plan(list(progress.NODE_LABELS.items()))
        reporter.start(next(iter(progress.NODE_LABELS)))
    def _run_body(self, params: ControlParams, sources: dict[str, str], run_id: str, control_date: str | None = None) -> ControlState:
        """Le corps exécuté dans le pool. Toute sortie passe par la base.

        Frontière d'erreur unique : quelle que soit l'étape en échec
        (mark_running, build_graph, initial_state, execute_control,
        mark_succeeded ou _record_send), l'exécution est TOUJOURS marquée
        en état terminal (failed) via _record_failure. Une exécution ne
        doit jamais rester en « queued » ou « running » indéfiniment.
        """
        logger.debug("[_run] ▶ Début — control_id={} run_id={}", params.control_id, run_id)
        started = time.monotonic()
        final: ControlState | None = None
        progress: ControlState | None = None
        phases = _PhaseClock(started)
        audit = None
        publication = None
        committed = False
        audit_slot = False
        audit_suppressed = None
        try:
            # ── Run fusionné : phase d'enrichissement, puis porte ─────────────
            halted = self._enrichment_phase(sources, run_id, control_date, started, phases)
            if halted is not None:
                return halted
            # Run repris : sa durée et ses durées par nœud comptent aussi l'enrichissement fait avant l'arrêt.
            started -= self._deferred_capture(params, run_id, control_date, phases)
            manifest = self._worker_manifest(params, run_id)
            if manifest is not None:
                params, sources = load_captured_execution(manifest)
                if manifest["run_id"] != run_id:
                    raise ExecutionCaptureError("execution capture run mismatch")
                control_date = manifest["control_date"]
            audit_active = self._audit_runtime_active(manifest)
            audit_suppressed = self._kill_switch_reason(manifest, audit_active)
            audit_slot = self._acquire_audit_slot(manifest, audit_active)
            # ── Marquage en base : running ────────────────────────────────────
            logger.debug("[_run] Marquage en base → running...")
            repository.mark_running(self.db_path, run_id)
            self._begin_progress()
            self._record_history_transition(run_id, "running", "Exécution démarrée", system=True)
            logger.debug("[_run] ✅ mark_running OK — run_id={}", run_id)
            audit = self._open_audit(manifest, audit_active)
            # ── Construction du graphe LangGraph ──────────────────────────────
            logger.debug("[_run] Construction du graphe LangGraph (build_graph + compile)...")
            agent = (
                build_graph()
                .compile()
                .with_config(
                    {
                        "configurable": {
                            "params": params,
                            "execution_manifest": manifest,
                            "execution_db_path": self.db_path,
                            "audit_context": audit.runtime if audit else None,
                        }
                    }
                )
            )
            logger.debug("[_run] ✅ Graphe compilé OK — agent={}", type(agent).__name__)
            # ── Construction de l'état initial ────────────────────────────────
            logger.debug("[_run] Construction de l'état initial...")
            state = initial_state(params, sources, run_id=run_id, control_date=control_date)
            logger.debug("[_run] ✅ initial_state OK — keys : {}", list(state.keys()) if isinstance(state, dict) else type(state))
            # ── Exécution du contrôle ─────────────────────────────────────────
            logger.debug("[_run] ▶ Appel execute_control — control_id={} run_id={}", params.control_id, run_id)
            def on_node_completed(done: str, following: str | None, current_state: ControlState) -> None:
                nonlocal progress
                progress = current_state.copy()
                phases.mark(done)
                self._on_node(run_id, done, following, current_state)
            final = execute_control(
                agent,
                state,
                params,
                mode="api",
                on_node_completed=on_node_completed,
            )
            logger.debug("[_run] ✅ execute_control OK — durée={:.2f}s", time.monotonic() - started)
            # ── Marquage en base : succeeded ──────────────────────────────────
            mlflow_trace_id: str | None = None
            try:
                mlflow_trace_id = tracking.last_trace_id()
            except Exception as error:
                logger.warning("[_run] ⚠️ last_trace_id a échoué (non bloquant) : {}", error)
            logger.debug("[_run] Marquage en base → succeeded...")
            if audit:
                publication = audit.publish(self._worker_manifest(params, run_id) or manifest)
            phases.mark("post_graph")
            repository.mark_succeeded(
                self.db_path,
                run_id,
                state=dict(final),
                duration_s=time.monotonic() - started,
                mlflow_trace_id=mlflow_trace_id,
                node_durations=phases.durations(),
                audit_publication=publication,
                audit_suppressed=audit_suppressed,
            )
            committed = True
            self._record_history_transition(run_id, "succeeded", "Exécution terminée avec succès", system=True)
            logger.debug("[_run] ✅ mark_succeeded OK — run_id={} durée totale={:.2f}s", run_id, time.monotonic() - started)
            # ── Envoi du résultat (non bloquant pour le statut succeeded) ─────
            try:
                self._record_send(params, run_id, final)
                logger.debug("[_run] ✅ _record_send OK")
            except Exception as send_error:
                # L'exécution est « succeeded » même si l'envoi échoue :
                # le résultat est disponible, seul l'envoi a un problème.
                logger.error("[_run] ⚠️ _record_send a échoué (non bloquant, run reste succeeded) : {}", send_error, exc_info=True)
        except BaseException as error:
            if audit:
                if not committed:
                    self._fail_audit(
                        audit, params, run_id, error, final or progress, started, publication, node_durations=phases.durations()
                    )
                logger.error("audit worker failed for run {}", run_id)
                raise RuntimeError("audit.execution_failed") from None
            logger.error("[_run] ❌ Échec après {:.2f}s : {}", time.monotonic() - started, error, exc_info=True)
            # Transition terminale idempotente : toujours marquer en failed
            try:
                self._record_failure(run_id, error, time.monotonic() - started, node_durations=phases.durations())
            except Exception as record_err:
                logger.critical("[_run] ❌❌ _record_failure a lui-même échoué : {}", record_err, exc_info=True)
            raise
        finally:
            if audit_slot:
                self._audit_slots.release()
        logger.debug("[_run] ✅ Fin — control_id={} run_id={} durée totale={:.2f}s", params.control_id, run_id, time.monotonic() - started)
        return final
    def _enrichment_phase(
        self, sources: dict[str, str], run_id: str, control_date: str | None, started: float, phases: _PhaseClock
    ) -> ControlState | None:
        """Phase 1 d'un run fusionné : l'enrichissement tourne dans ce run, avec sa définition figée au lancement.

        Rend l'état final de l'enrichissement si le run s'arrête là (KO de cohérence : statut `halted`). Rend None
        s'il n'y a pas d'enrichissement à exécuter (run non fusionné, ou reprise) ou si le run continue. Le graphe
        est celui de tout contrôle ; ses fichiers vont dans `runs/<contrôle d'enrichissement>/<run_id>/` et ses étapes
        sous la clé `enrichment`.
        """
        execution = repository.get_execution(self.db_path, run_id)
        fusion = fused_run.state(execution)
        if fusion is None or not fused_run.enrichment_pending(execution):
            return None
        enrichment, enrichment_sources = fused_run.enrichment_run(self.controls_root, fusion, sources)
        repository.mark_running(self.db_path, run_id)
        reporter = progress.current()
        reporter.plan(fused_run.STEPS)
        reporter.start(fused_run.PHASE_ENRICHMENT)
        reporter.scope(fused_run.PHASE_ENRICHMENT)
        reporter.start(next(iter(progress.NODE_LABELS)))
        self._record_history_transition(run_id, "running", "Exécution démarrée", system=True)
        agent = (
            build_graph()
            .compile()
            .with_config(
                {
                    "configurable": {
                        "params": enrichment,
                        "execution_manifest": None,
                        "execution_db_path": self.db_path,
                        "audit_context": None,
                    }
                }
            )
        )
        state = initial_state(enrichment, enrichment_sources, run_id=run_id, control_date=control_date)

        def on_node_completed(done: str, following: str | None, _state: ControlState) -> None:
            # Les chemins de cette phase restent hors de la ligne d'exécution : elle portera ceux de la catégorisation.
            phases.mark(f"{fused_run.PHASE_ENRICHMENT}/{done}")
            reporter.finish(done)
            if following:
                repository.mark_node(self.db_path, run_id, following)
                reporter.start(following)

        final = execute_control(agent, state, enrichment, mode="api", on_node_completed=on_node_completed)
        reporter.scope(None)
        reporter.finish(fused_run.PHASE_ENRICHMENT)
        result = fused_run.enrichment_result(
            final,
            enrichment,
            run_directory(config.get_untracked_dir(), enrichment.control_id, run_id),
            duration_s=time.monotonic() - started,
        )
        repository.set_run_metrics(self.db_path, run_id, {fused_run.PHASE_ENRICHMENT: result})
        if not fused_run.blocked(result):
            return None
        repository.mark_halted(self.db_path, run_id, duration_s=time.monotonic() - started, node_durations=phases.durations())
        self._record_history_transition(run_id, "halted", "Exécution arrêtée : enrichissement incomplet", system=True)
        logger.info("exécution {} arrêtée à l'enrichissement : {}", run_id, result["status_counts"])
        return final

    def _deferred_capture(self, params: ControlParams, run_id: str, control_date: str | None, phases: _PhaseClock) -> float:
        """Run fusionné dont l'enrichissement est passé (ou repris) : archive la synthèse et ouvre la catégorisation.

        Sans effet pour un run non fusionné ou déjà capturé. Ensuite le corps d'exécution est celui de toute
        catégorisation : il relit le manifeste enregistré ici ; ses étapes vont sous la clé `categorization`.
        Rend la durée déjà passée avant ce worker (enrichissement d'un run repris), 0 sinon.
        """
        execution = repository.get_execution(self.db_path, run_id)
        fusion = fused_run.state(execution)
        if execution is None or fusion is None or fusion.get("phase") != fused_run.PHASE_ENRICHMENT:
            return 0.0
        earlier = 0.0
        if fusion.get("accepted"):
            phases.restore(execution.get("node_durations") or {})
            earlier = float((execution["transform_metrics"].get(fused_run.PHASE_ENRICHMENT) or {}).get("duration_s") or 0.0)
        fused_run.capture_categorization(
            self.db_path,
            params,
            Path(fused_run.launch_of(fusion)["definition_path"]),
            execution,
            untracked_dir=config.get_untracked_dir(),
            control_date=control_date,
        )
        reporter = progress.current()
        reporter.scope(None)
        reporter.plan(fused_run.STEPS)
        reporter.start(fused_run.PHASE_CATEGORIZATION)
        reporter.scope(fused_run.PHASE_CATEGORIZATION)
        return earlier

    def _acquire_fused_audit_slot(self, params: ControlParams, own_sources: Any) -> bool:
        """Prend la capacité d'audit d'un run fusionné dès son lancement ou sa reprise (isolation `process`)."""
        limit = fused_run.audit_concurrency(params, own_sources)
        if limit is None:
            return False
        self._audit_slots.acquire(limit)
        return True

    def _on_node(self, run_id: str, done: str, following: str | None, state: ControlState) -> None:
        """Met à jour le nœud courant et stocke les chemins d'artefacts pour l'audit."""
        reporter = progress.current()
        reporter.finish(done)
        if following:
            repository.mark_node(self.db_path, run_id, following)
            reporter.start(following)
        # Stockage progressif des chemins de parquets — non bloquant
        try:
            if done == "data_ingestion":
                ingested = state.get("ingested_paths") or {}
                if ingested:
                    repository.set_ingested_paths(
                        self.db_path,
                        run_id,
                        ingested_paths={k: str(v) for k, v in ingested.items()},
                    )
            elif done == "data_transformation":
                tp = state.get("transformed_path")
                if tp:
                    repository.set_transformed_path(self.db_path, run_id, transformed_path=str(tp))
            elif done == "process_control":
                pp = state.get("processed_path")
                if pp:
                    repository.set_processed_path(self.db_path, run_id, processed_path=str(pp))
        except Exception as error:  # noqa: BLE001
            logger.warning("[_on_node] ⚠️ stockage audit path échoué (non bloquant) : {}", error)
    def _record_failure(
        self,
        run_id: str,
        error: BaseException,
        duration_s: float,
        *,
        node_durations: dict[str, float] | None = None,
    ) -> None:
        """Écrit l'échec ET le nœud fautif. Le message est la seule information utile
        de l'incident : il ne doit pas se perdre entre le `raise` et l'écran (§5.6)."""
        node = error.node if isinstance(error, NodeFailureError) else None
        report = None
        try:
            execution = repository.get_execution(self.db_path, run_id)
            # Un run fusionné qui échoue pendant son enrichissement garde le rapport d'échec de l'OD.
            failed_control = execution["control_id"] if execution else None
            if fused_run.enrichment_pending(execution):
                failed_control = (fused_run.state(execution) or {}).get("enrichment_control_id")
            if failed_control == "od_data_generation":
                from app.core.issue_explainer import build_failure_report
                report = build_failure_report(error, run_id=run_id, control_id=failed_control)
        except Exception:
            logging.getLogger(__name__).exception(
                "OD failure_report indisponible",
                exc_info=(RuntimeError, RuntimeError("Failure report unavailable"), None),
            )
        repository.mark_failed(
            self.db_path,
            run_id,
            error=f"{type(error).__name__}: {error}",
            node=node,
            duration_s=duration_s,
            # Le cas qui compte le plus : une exécution en échec est celle qu'on veut
            # ouvrir dans MLflow. Même thread, donc même contexte de trace.
            mlflow_trace_id=tracking.last_trace_id(),
            node_durations=node_durations,
            **({"transform_metrics": {"failure_report": report}} if report is not None else {}),
        )
        self._record_history_transition(run_id, "failed", "Exécution en échec", system=True)
        logger.exception("exécution {} en échec", run_id)
    def _record_history_transition(self, run_id: str, result: str, description: str, *, system: bool) -> None:
        row = repository.get_execution(self.db_path, run_id)
        if row is None:
            return
        conn = get_connection(self.db_path)
        append_event(
            conn,
            control_id=row["control_id"],
            action_type="execution",
            description=description,
            result=result,
            system=system,
            operation_id=run_id,
            run_id=run_id,
            parent_run_id=row.get("parent_run_id"),
            control_version=row.get("control_version"),
        )
        conn.commit()
    def _record_send(self, params: ControlParams, run_id: str, final: ControlState) -> None:
        """Journalise l'envoi simulé. `simulated` est STOCKÉ et non déduit : l'UI doit
        pouvoir afficher « envoi simulé » sans interpréter le nom de la cible."""
        receipt: dict[str, Any] = dict(final.get("send_receipt") or {})
        if not receipt:
            return
        repository.record_send(
            self.db_path,
            send_id=str(ULID()),
            run_id=run_id,
            control_id=params.control_id,
            target=str(receipt.get("target") or ""),
            payload_sha256=str(receipt.get("payload_sha256") or ""),
            status=str(receipt.get("status") or ""),
            simulated=bool(receipt.get("simulated", True)),
        )
    # -- introspection (tests et arrêt propre) ------------------------------
    def wait(self, run_id: str, timeout: float | None = None) -> None:
        """Attend la fin d'une exécution. Réservé aux tests et à la CLI —
        l'API répond 202 et le front interroge `GET /executions/{run_id}`."""
        future = self._futures.get(run_id)
        if future is not None:
            future.exception(timeout=timeout)
