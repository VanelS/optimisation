"""Les écritures et lectures d'état de `data/db/hermes.db`.
Séparé de `database.py` à dessein : `database.py` porte la CONNEXION (WAL, busy_timeout, une
connexion par thread), ce module porte les REQUÊTES. Mélanger les deux ferait d'un
changement de schéma une occasion de toucher aux pragmas.
Les endpoints de liste et de détail lisent EXCLUSIVEMENT cette
base. MLflow n'est interrogé que par `/artifacts`. Sans cette règle, chaque ligne
d'une page de liste déclencherait un `mlflow.search_runs()` — un N+1 sur la base que
les workers sont en train d'écrire.
"""
import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from app.core import database
from app.core.utils_io import now_iso
from app.services.history_store import append_event
STATUS_QUEUED: Final = "queued"
STATUS_RUNNING: Final = "running"
STATUS_SUCCEEDED: Final = "succeeded"
STATUS_FAILED: Final = "failed"
#: Run fusionné arrêté à l'enrichissement (`orchestrator/fused_run.py`) : ni réussi ni en échec, il peut être repris.
#: Terminal pour la relance, la suppression et le balayage du démarrage.
STATUS_HALTED: Final = "halted"
TERMINAL_STATUSES: Final = (STATUS_SUCCEEDED, STATUS_FAILED, STATUS_HALTED)
INTERRUPTED_MESSAGE: Final = "interrompu par un redémarrage du backend"
class AuditRetentionError(ValueError):
    """A referenced complete or diagnostic generation forbids deletion."""
class AuditPublicationConflictError(ValueError):
    """A terminal transition cannot replace a published generation."""
def guard_audit_deletion(execution: dict[str, Any]) -> None:
    """API preflight only; delete_execution repeats this check under its write lock."""
    if "audit_publication" in (execution.get("transform_metrics") or {}):
        raise AuditRetentionError("audit.publication_retained")
def _terminal_execute(
    path: Path,
    run_id: str,
    query: str,
    parameters: tuple[Any, ...],
    *,
    status: str,
    publication: dict[str, Any] | None,
    audit_suppressed: str | None = None,
) -> None:
    """Commit only compact references and state; no files/hashing inside SQLite.
    ``audit_suppressed`` is the reason a worker deliberately produced no publication (runtime kill
    switch). It lifts the complete-publication requirement of a succeeded run only when the run holds
    no publication at all; a run that already carries one keeps the full invariant.
    """
    if audit_suppressed is not None and (not isinstance(audit_suppressed, str) or not audit_suppressed):
        raise ValueError("audit.invalid_suppression")
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT transform_metrics_json FROM executions WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            if publication is not None:
                raise KeyError("audit.execution_unavailable")
            return
        metrics = json.loads(row["transform_metrics_json"] or "{}")
        previous = metrics.get("audit_publication")
        if publication is not None:
            fields = {"schema_version", "execution_id", "generation_id", "manifest_path", "manifest_sha256", "audit_statut", "counts"}
            generation = publication.get("generation_id")
            if (
                set(publication) != fields
                or publication.get("schema_version") != "audit-publication@1"
                or publication.get("execution_id") != run_id
                or not isinstance(generation, str)
                or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", generation) is None
                or publication.get("manifest_path") != f"audit/{generation}/manifest.json"
                or not isinstance(publication.get("manifest_sha256"), str)
                or re.fullmatch(r"[a-f0-9]{64}", publication["manifest_sha256"]) is None
                or publication.get("audit_statut") not in ("complet", "incomplet")
                or not isinstance(publication.get("counts"), dict)
                or any(type(value) is not int or value < 0 for value in publication["counts"].values())
                or publication["counts"].get("execution") != 1
            ):
                raise ValueError("audit.invalid_publication_reference")
            if previous is not None and previous != publication:
                raise AuditPublicationConflictError("audit.publication_conflict")
            if status == STATUS_SUCCEEDED and publication["audit_statut"] != "complet":
                raise ValueError("audit.incomplete_cannot_succeed")
            if status == STATUS_FAILED and publication["audit_statut"] != "incomplet":
                raise ValueError("audit.failed_requires_diagnostic")
            metrics["audit_publication"] = publication
            conn.execute("UPDATE executions SET transform_metrics_json = ? WHERE run_id = ?", (_dump_metrics(metrics), run_id))
        if status == STATUS_SUCCEEDED:
            required = ((metrics.get("execution_manifest") or {}).get("audit") or {}).get("settings") or {}
            effective = publication or previous
            suppressed = audit_suppressed is not None and effective is None
            if not suppressed and (required.get("enabled") or previous is not None) and (effective or {}).get("audit_statut") != "complet":
                raise ValueError("audit.complete_publication_required")
        conn.execute(query, parameters)
        _close_steps(conn, run_id, status)
def _close_steps(conn: sqlite3.Connection, run_id: str, status: str, *, message: str | None = None) -> None:
    """Clôt les étapes d'un run qui vient de se terminer, dans la même transaction.
    `running` devient `done` si le run a réussi, `failed` sinon ; `pending` devient `skipped`.
    Sans cela, une étape resterait « en cours » à jamais sur un run terminé. Le suivi ne doit
    jamais bloquer la transition terminale : une table absente est ignorée.
    """
    running = "done" if status == STATUS_SUCCEEDED else "failed"
    now = now_iso()
    try:
        conn.execute(
            "UPDATE execution_steps SET status = ?, ended_at = ?, updated_at = ?, message = COALESCE(?, message) "
            "WHERE run_id = ? AND status = 'running'",
            (running, now, now, message, run_id),
        )
        conn.execute(
            "UPDATE execution_steps SET status = 'skipped', updated_at = ? WHERE run_id = ? AND status = 'pending'",
            (now, run_id),
        )
    except sqlite3.OperationalError:
        return
def list_steps(path: Path, run_id: str) -> list[dict[str, Any]]:
    """Les étapes d'un run dans l'ordre de déclaration ; vide si aucune n'a été suivie."""
    database.initialize_raw_db(path)
    rows = database.fetch_all(
        path,
        "SELECT step_key, parent_key, ordinal, label, status, done, total, unit, started_at, updated_at, ended_at, message "
        "FROM execution_steps WHERE run_id = ? ORDER BY ordinal, step_key",
        (run_id,),
    )
    return [dict(row) for row in rows]
def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    """Convertit une ligne, en dépliant les colonnes JSON.
    Le dépliage a lieu ICI et pas dans l'API : le front reçoit des objets, jamais
    des chaînes JSON à reparser (CLAUDE.md §7 — il affiche, il ne calcule pas).
    """
    record = dict(row)
    for column, target in (
        ("sources_json", "sources"),
        ("sources_sha_json", "sources_sha"),
        ("status_counts_json", "status_counts"),
        ("ingested_paths_json", "ingested_paths"),
        ("rules_snapshot_json", "rules_snapshot"),
    ):
        raw = record.pop(column, None)
        record[target] = json.loads(raw) if raw else {}
    # Colonnes optionnelles : absentes ou NULL pour les exécutions antérieures.
    for column, target in (
        ("transform_metrics_json", "transform_metrics"),
        ("node_durations_json", "node_durations"),
    ):
        raw = record.pop(column, None)
        record[target] = json.loads(raw) if raw else None
    record["excel_available"] = bool(record.get("excel_available"))
    return record
# ---------------------------------------------------------------------------
# Cycle de vie d'une exécution
# ---------------------------------------------------------------------------
def create_execution(
    path: Path,
    *,
    run_id: str,
    control_id: str,
    control_version: str,
    sources: dict[str, str],
    control_date: str | None = None,
    launched_by: str | None = None,
    launched_by_name: str | None = None,
    parent_run_id: str | None = None,
    rerun_key: str | None = None,
    rerun_owner: str | None = None,
    rerun_request_fingerprint: str | None = None,
    rerun_fingerprint: str | None = None,
    author_id: str | None = None,
    author_label: str | None = None,
    occurrence_id: int | None = None,
    execution_manifest: dict[str, Any] | None = None,
    run_metrics: dict[str, Any] | None = None,
) -> str:
    """Insère l'exécution en `queued`, AVANT de la soumettre au pool.
    L'ordre compte : soumettre puis insérer laisse une fenêtre où le worker écrit
    `running` sur une ligne qui n'existe pas encore, et l'UPDATE ne touche rien —
    l'exécution devient invisible jusqu'à sa fin.
    `control_date` est la date MÉTIER du contrôle (ex. fin de mois), distincte de
    `started_at` qui est l'horodatage technique d'exécution.
    `run_metrics` : métriques posées dès la création, dans la même transaction (bloc `fusion` d'un run fusionné).
    """
    database.initialize_raw_db(path)
    if rerun_key and not all((rerun_owner, rerun_request_fingerprint, rerun_fingerprint, parent_run_id)):
        raise ValueError("rerun reservation requires owner, parent and fingerprints")
    try:
        with database.transaction(path) as conn:
            # Serialize origin verification with deletion and reservation insertion.
            if rerun_key:
                conn.execute("BEGIN IMMEDIATE")
            if rerun_key:
                parent = conn.execute("SELECT status, occurrence_id FROM executions WHERE run_id = ?", (parent_run_id,)).fetchone()
                if parent is None or parent["status"] not in TERMINAL_STATUSES:
                    raise RerunOriginUnavailableError("origin no longer available for rerun")
                if occurrence_id is None and parent["occurrence_id"] is not None:
                    occurrence_id = parent["occurrence_id"]
            effective_launcher_name = launched_by_name or author_label or launched_by
            conn.execute(
                "INSERT INTO executions (run_id, control_id, control_version, status, "
                "sources_json, started_at, control_date, launched_by, launched_by_name, parent_run_id, rerun_key, rerun_owner, "
                "rerun_request_fingerprint, rerun_fingerprint, occurrence_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    control_id,
                    control_version,
                    STATUS_QUEUED,
                    json.dumps(sources, ensure_ascii=False),
                    now_iso(),
                    control_date,
                    launched_by,
                    effective_launcher_name,
                    parent_run_id,
                    rerun_key,
                    rerun_owner,
                    rerun_request_fingerprint,
                    rerun_fingerprint,
                    occurrence_id,
                ),
            )
            if execution_manifest is not None:
                conn.execute(
                    "UPDATE executions SET transform_metrics_json = ?, sources_sha_json = ? WHERE run_id = ?",
                    (
                        _dump_metrics({"execution_manifest": execution_manifest}),
                        json.dumps({name: entry["sha256"] for name, entry in execution_manifest.get("inputs", {}).items()}),
                        run_id,
                    ),
                )
            if run_metrics is not None:
                conn.execute(
                    "UPDATE executions SET transform_metrics_json = json_patch(COALESCE(transform_metrics_json, '{}'), ?) WHERE run_id = ?",
                    (_dump_metrics(run_metrics), run_id),
                )
            conn.execute(
                """
                INSERT INTO history_events (
                  event_id, correlation_id, control_id, run_id, parent_run_id,
                  control_version, action_type, occurred_at, author_id, author_label,
                      origin, result, description, metadata_json, provenance
                        ) VALUES (lower(hex(randomblob(16))), ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user', ?, ?, '{}', 'current')
                ON CONFLICT(correlation_id, action_type, result) DO NOTHING
                """,
                (
                    run_id,
                    control_id,
                    run_id,
                    parent_run_id,
                    control_version,
                    "execution",
                    now_iso(),
                    author_id,
                    author_label or "Auteur non disponible",
                    "submitted",
                    "Lancement de l'exécution",
                ),
            )
    except sqlite3.IntegrityError:
        if not rerun_key:
            raise
        existing = find_rerun(path, rerun_owner, rerun_key, rerun_request_fingerprint)
        if existing is None:
            raise
        if existing["rerun_fingerprint"] != rerun_fingerprint:
            raise RerunConflictError("effective inputs differ from the reserved confirmation")
        # The unique INSERT, not the preliminary replay lookup, owns reservation.
        return str(existing["run_id"])
    return run_id
class RerunConflictError(ValueError):
    """The same principal reused a confirmation key with different parameters."""
class RerunOriginUnavailableError(ValueError):
    """The parent disappeared or stopped being terminal before reservation."""
def find_rerun(path: Path, owner: str, key: str, request_fingerprint: str) -> dict[str, Any] | None:
    """Return only this principal's reservation; never expose another user's run."""
    database.initialize_raw_db(path)
    row = database.fetch_one(path, "SELECT * FROM executions WHERE rerun_owner = ? AND rerun_key = ?", (owner, key))
    if row is None:
        return None
    if row["rerun_request_fingerprint"] != request_fingerprint:
        raise RerunConflictError("idempotency key already reserved for different parameters")
    return _row_to_dict(row)
def mark_submission_failed(path: Path, run_id: str, *, error: str) -> None:
    """Persist the failed enqueue and its reservation in one terminal transition."""
    database.execute(
        path,
        "UPDATE executions SET status = ?, submission_error = ?, error = ?, ended_at = ? WHERE run_id = ?",
        (STATUS_FAILED, error[:4000], error[:4000], now_iso(), run_id),
    )
def mark_running(path: Path, run_id: str, *, mlflow_run_id: str | None = None) -> None:
    """Passe l'exécution en `running` au moment où un worker la prend."""
    database.execute(
        path,
        "UPDATE executions SET status = ?, current_node = ?, mlflow_run_id = COALESCE(?, mlflow_run_id) WHERE run_id = ?",
        (STATUS_RUNNING, "data_ingestion", mlflow_run_id, run_id),
    )
def mark_node(path: Path, run_id: str, node: str) -> None:
    """Le nœud en cours, pour que l'écran de suivi montre où on en est."""
    database.execute(path, "UPDATE executions SET current_node = ? WHERE run_id = ?", (node, run_id))
def set_ingested_paths(path: Path, run_id: str, *, ingested_paths: dict[str, str]) -> None:
    """Stocke les chemins des parquets ingérés après le nœud data_ingestion."""
    database.execute(
        path,
        "UPDATE executions SET ingested_paths_json = ? WHERE run_id = ?",
        (json.dumps(ingested_paths, ensure_ascii=False), run_id),
    )
def set_transformed_path(path: Path, run_id: str, *, transformed_path: str) -> None:
    """Stocke le chemin du parquet transformé après le nœud data_transformation."""
    database.execute(
        path,
        "UPDATE executions SET transformed_path = ? WHERE run_id = ?",
        (transformed_path, run_id),
    )
def set_processed_path(path: Path, run_id: str, *, processed_path: str) -> None:
    """Stocke le chemin du parquet jugé après le nœud process_control."""
    database.execute(
        path,
        "UPDATE executions SET processed_path = ? WHERE run_id = ?",
        (processed_path, run_id),
    )
def set_perimeters_workbook(path: Path, run_id: str, *, workbook: dict[str, Any], excel_available: bool | None = None) -> None:
    """État du classeur des périmètres d'un run terminé, fusionné dans ses métriques (``json_patch`` : une clé à
    ``None`` est retirée) ; ``excel_available`` est mis à jour quand il est donné, laissé tel quel sinon."""
    database.execute(
        path,
        "UPDATE executions SET transform_metrics_json = json_patch(COALESCE(transform_metrics_json, '{}'), ?), "
        "excel_available = COALESCE(?, excel_available) WHERE run_id = ?",
        (
            json.dumps({"perimeters_workbook": workbook}, ensure_ascii=False),
            None if excel_available is None else int(excel_available),
            run_id,
        ),
    )
def set_rules_snapshot(path: Path, run_id: str, *, rules: list[dict]) -> None:
    """Snapshot des règles actives au moment du lancement du run."""
    database.execute(
        path,
        "UPDATE executions SET rules_snapshot_json = ? WHERE run_id = ?",
        (json.dumps(rules, ensure_ascii=False), run_id),
    )
def set_run_metrics(path: Path, run_id: str, patch: dict[str, Any]) -> None:
    """Fusionne ``patch`` dans les métriques du run (``json_patch`` : une clé à ``None`` est retirée)."""
    database.execute(
        path,
        "UPDATE executions SET transform_metrics_json = json_patch(COALESCE(transform_metrics_json, '{}'), ?) WHERE run_id = ?",
        (_dump_metrics(patch), run_id),
    )
def mark_halted(path: Path, run_id: str, *, duration_s: float, node_durations: dict[str, float] | None = None) -> None:
    """Arrête un run en cours au statut ``halted`` ; sans effet s'il n'est plus ``running``.

    Les étapes en cours sont closes (``done``) ; celles qui n'ont pas commencé restent ``pending`` : le run peut être
    repris (``reserve_continue``).
    """
    now = now_iso()
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "UPDATE executions SET status = ?, current_node = NULL, duration_s = ?, ended_at = ?, "
            "node_durations_json = COALESCE(?, node_durations_json) WHERE run_id = ? AND status = ?",
            (STATUS_HALTED, duration_s, now, _dump_durations(node_durations), run_id, STATUS_RUNNING),
        )
        if not cursor.rowcount:
            return
        try:
            conn.execute(
                "UPDATE execution_steps SET status = 'done', ended_at = ?, updated_at = ? WHERE run_id = ? AND status = 'running'",
                (now, now, run_id),
            )
        except sqlite3.OperationalError:
            return
def reserve_continue(
    path: Path, run_id: str, *, accepted: dict[str, Any] | None = None, steps: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """Reprise d'un run arrêté : passe de ``halted`` à ``queued`` et rend sa ligne ; None s'il n'est pas ``halted``.

    Transaction ``BEGIN IMMEDIATE`` : deux demandes de reprise concurrentes n'en lancent qu'une. ``accepted`` (qui
    reprend, quand) est écrit dans ``fusion.accepted`` et ``steps`` (les étapes choisies) dans ``fusion.steps`` par la
    même transaction : pas de reprise sans sa trace.
    """
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM executions WHERE run_id = ?", (run_id,)).fetchone()
        if row is None or row["status"] != STATUS_HALTED:
            return None
        conn.execute("UPDATE executions SET status = ?, ended_at = NULL WHERE run_id = ?", (STATUS_QUEUED, run_id))
        traces = {key: value for key, value in (("accepted", accepted), ("steps", steps)) if value is not None}
        if traces:
            conn.execute(
                "UPDATE executions SET transform_metrics_json = json_patch(COALESCE(transform_metrics_json, '{}'), ?) WHERE run_id = ?",
                (_dump_metrics({"fusion": traces}), run_id),
            )
        return _row_to_dict(row) | {"status": STATUS_QUEUED, "ended_at": None}
def release_continue(path: Path, run_id: str, *, ended_at: str | None) -> bool:
    """Annule une reprise réservée qui n'a pas pu partir : ``queued → halted``, comme avant la demande.

    La fin d'origine est rétablie et ``fusion.accepted`` retiré : le run garde son enrichissement et peut être repris
    plus tard. Sans effet (False) si le run n'est plus ``queued``.
    """
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "UPDATE executions SET status = ?, ended_at = ?, "
            "transform_metrics_json = json_patch(COALESCE(transform_metrics_json, '{}'), ?) WHERE run_id = ? AND status = ?",
            (STATUS_HALTED, ended_at, _dump_metrics({"fusion": {"accepted": None, "steps": None}}), run_id, STATUS_QUEUED),
        )
        return bool(cursor.rowcount)
def mark_succeeded(
    path: Path,
    run_id: str,
    *,
    state: dict[str, Any],
    duration_s: float,
    mlflow_run_id: str | None = None,
    mlflow_trace_id: str | None = None,
    node_durations: dict[str, float] | None = None,
    audit_publication: dict[str, Any] | None = None,
    audit_suppressed: str | None = None,
) -> None:
    """Écrit le résultat. Les compteurs viennent du juge, jamais recalculés ici.
    `COALESCE` sur les deux identifiants MLflow : un appel qui ne les porte pas ne
    doit pas effacer ceux qu'un appel précédent a déjà posés.
    """
    counts: dict[str, int] = {str(k): int(v) for k, v in (state.get("status_counts") or {}).items()}
    _terminal_execute(
        path,
        run_id,
        "UPDATE executions SET status = ?, current_node = NULL, n_rows = ?, n_ok = ?, "
        "n_ko = ?, n_pending = ?, n_new_ko = ?, status_counts_json = ?, "
        "sources_sha_json = json_patch(COALESCE(sources_sha_json, '{}'), ?), duration_s = ?, send_status = ?, report_format = ?, "
        "excel_available = ?, ended_at = ?, mlflow_run_id = COALESCE(?, mlflow_run_id), "
        "mlflow_trace_id = COALESCE(?, mlflow_trace_id), "
        "transform_metrics_json = json_patch(COALESCE(transform_metrics_json, '{}'), ?), "
        "node_durations_json = COALESCE(?, node_durations_json) "
        "WHERE run_id = ?",
        (
            STATUS_SUCCEEDED,
            int(sum(counts.values())),
            counts.get("ok"),
            counts.get("ko"),
            counts.get("pending"),
            int(state.get("n_new_ko") or 0),
            json.dumps(counts, ensure_ascii=False),
            json.dumps(state.get("source_shas") or {}, ensure_ascii=False),
            duration_s,
            state.get("send_status"),
            state.get("report_format"),
            1 if state.get("excel_path") else 0,
            now_iso(),
            mlflow_run_id,
            mlflow_trace_id,
            _dump_metrics(
                {
                    **{
                        k: v
                        for k, v in (state.get("transform_metrics") or {}).items()
                        if k not in ("execution_manifest", "audit_publication")
                    },
                    **({"audit_suppressed": audit_suppressed} if audit_suppressed is not None else {}),
                }
            ),
            _dump_durations(node_durations),
            run_id,
        ),
        status=STATUS_SUCCEEDED,
        publication=audit_publication,
        audit_suppressed=audit_suppressed,
    )
def set_execution_manifest(path: Path, run_id: str, *, manifest: dict[str, Any]) -> None:
    """Merge a monotone audit transition transactionally; never swallow audit errors."""
    from app.services.execution_manifest import STAGE_ORDER
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT transform_metrics_json FROM executions WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"execution {run_id} unavailable for audit")
        metrics = json.loads(row["transform_metrics_json"] or "{}")
        previous = metrics.get("execution_manifest")
        if previous:
            stage = manifest.get("stage")
            stage_order = STAGE_ORDER.get(stage, -1) if isinstance(stage, str) else -1
            if stage_order < STAGE_ORDER.get(previous.get("stage"), -1):
                raise ValueError("execution manifest stage cannot regress")
            for key in (
                "inputs",
                "definition",
                "rules_source",
                "control_digest",
                "effective_rules_digest",
                "effective_rules",
                "capture_digest",
                "run_params",
                "run_params_digest",
                "options",
                "choice_origin",
                "parent_run_id",
                "deviations",
                "schema_version",
                "compiler_version",
                "engine_version",
                "control_id",
                "control_version",
                "run_id",
                "control_date",
                "capture_root",
                "audit",
            ):
                if key in previous and previous[key] != manifest.get(key):
                    raise ValueError(f"execution manifest cannot change {key}")
        metrics["execution_manifest"] = manifest
        conn.execute("UPDATE executions SET transform_metrics_json = ? WHERE run_id = ?", (_dump_metrics(metrics), run_id))
def _dump_metrics(metrics: dict[str, Any] | None) -> str | None:
    """Sérialise les métriques de transformation ; ``default=str`` couvre les scalaires pandas/numpy résiduels."""
    if metrics is None:
        return None
    return json.dumps(metrics, ensure_ascii=False, default=str)
def _dump_durations(durations: dict[str, float] | None) -> str | None:
    """Sérialise les durées par nœud ; None laisse la valeur précédente intacte."""
    if durations is None:
        return None
    return json.dumps(durations, ensure_ascii=False)
def mark_failed(
    path: Path,
    run_id: str,
    *,
    error: str,
    node: str | None = None,
    duration_s: float | None = None,
    mlflow_trace_id: str | None = None,
    node_durations: dict[str, float] | None = None,
    audit_publication: dict[str, Any] | None = None,
    transform_metrics: dict[str, Any] | None = None,
) -> None:
    """Écrit l'échec ET son message. C'est la seule information utile de l'incident.
    La trace est enregistrée ICI AUSSI, et c'est le cas qui compte le plus : une
    exécution qui a échoué est celle qu'on veut ouvrir dans MLflow.
    Elle ne doit pas se perdre entre le `raise` et l'écran : le
    message de rupture de signature de §5.2e a un trajet spécifié jusqu'ici, puis
    jusqu'à l'UI.
    `node_durations` conserve les phases déjà terminées avant l'échec.
    """
    _terminal_execute(
        path,
        run_id,
        "UPDATE executions SET status = ?, current_node = ?, error = ?, duration_s = ?, "
        "ended_at = ?, mlflow_trace_id = COALESCE(?, mlflow_trace_id), "
        "node_durations_json = COALESCE(?, node_durations_json), "
        "transform_metrics_json = json_patch(COALESCE(transform_metrics_json, '{}'), ?) WHERE run_id = ?",
        (
            STATUS_FAILED,
            node,
            error[:4000],
            duration_s,
            now_iso(),
            mlflow_trace_id,
            _dump_durations(node_durations),
            _dump_metrics({k: v for k, v in (transform_metrics or {}).items() if k not in ("execution_manifest", "audit_publication")}),
            run_id,
        ),
        status=STATUS_FAILED,
        publication=audit_publication,
    )
def sweep_interrupted(path: Path) -> int:
    """Au démarrage : toute exécution non terminale est morte avec le processus.
    Le pool d'exécution vit dans le processus (§11.1a) : un redémarrage perd les
    travaux en cours. Les laisser en `running` fait mentir l'écran indéfiniment —
    on attend un résultat qui n'arrivera jamais. Les repasser en `failed` avec un
    motif explicite est la seule chose honnête à faire.
    """
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        rows = conn.execute(
            "SELECT run_id, control_id, control_version FROM executions WHERE status IN (?, ?)",
            (STATUS_QUEUED, STATUS_RUNNING),
        ).fetchall()
        cursor = conn.execute(
            "UPDATE executions SET status = ?, error = ?, ended_at = ? WHERE status IN (?, ?)",
            (STATUS_FAILED, INTERRUPTED_MESSAGE, now_iso(), STATUS_QUEUED, STATUS_RUNNING),
        )
        for row in rows:
            _close_steps(conn, row["run_id"], STATUS_FAILED, message=INTERRUPTED_MESSAGE)
            append_event(
                conn,
                control_id=row["control_id"],
                action_type="execution",
                description="Exécution interrompue au redémarrage",
                result="interrupted",
                system=True,
                operation_id=row["run_id"],
                run_id=row["run_id"],
                control_version=row["control_version"],
            )
        return int(cursor.rowcount)
# ---------------------------------------------------------------------------
# Lectures
# ---------------------------------------------------------------------------
def get_execution(path: Path, run_id: str) -> dict[str, Any] | None:
    """Le détail d'une exécution, ou None."""
    database.initialize_raw_db(path)
    row = database.fetch_one(path, "SELECT * FROM executions WHERE run_id = ?", (run_id,))
    return _row_to_dict(row) if row is not None else None
def list_capture_manifests(path: Path) -> list[dict[str, Any]]:
    """All capture references, without pagination, for startup reconciliation."""
    database.initialize_raw_db(path)
    rows = database.fetch_all(path, "SELECT transform_metrics_json FROM executions WHERE transform_metrics_json IS NOT NULL")
    return [json.loads(row["transform_metrics_json"]) for row in rows]
def list_executions(
    path: Path,
    *,
    control_id: str | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
    launched_by: str | None = None,
    allowed_control_ids: set[str] | list[str] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Historique paginé, filtrable. Trié du plus récent au plus ancien.
    `since` et `until` sont des dates ou horodatages ISO-8601, comparés en TEXTE.
    C'est correct ici et seulement ici : `started_at` est produit par `now_iso()`,
    donc toujours en UTC et toujours au même format — l'ordre lexicographique de ces
    chaînes est l'ordre chronologique. Un fuseau variable dans la colonne casserait
    cette propriété, et il faudrait passer par `datetime()` de SQLite.
    Le filtre est ici et non dans l'UI : filtrer une période côté navigateur voudrait
    dire charger tout l'historique pour n'en montrer qu'un mois (CLAUDE.md §7).
    `until` compare sur `date(started_at)` afin qu'une borne donnée en date seule
    inclue toute la journée. Sans ça, `until=2026-08-03` exclut tout ce qui a tourné
    ce jour-là — l'utilisateur demande « jusqu'à aujourd'hui » et ne voit rien
    d'aujourd'hui.
    """
    database.initialize_raw_db(path)
    clauses: list[str] = []
    params: list[Any] = []
    if control_id:
        clauses.append("control_id = ?")
        params.append(control_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if since:
        clauses.append("started_at >= ?")
        params.append(since)
    if until:
        clauses.append("date(started_at) <= date(?)")
        params.append(until)
    if launched_by is not None:
        if allowed_control_ids:
            placeholders = ", ".join("?" for _ in allowed_control_ids)
            clauses.append(f"(launched_by = ? OR launched_by_name = ? OR control_id IN ({placeholders}))")
            params.extend([launched_by, launched_by, *list(allowed_control_ids)])
        else:
            clauses.append("(launched_by = ? OR launched_by_name = ?)")
            params.extend([launched_by, launched_by])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = database.fetch_all(
        path,
        f"SELECT * FROM executions{where} ORDER BY started_at DESC, run_id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return [_row_to_dict(row) for row in rows]
def last_execution(path: Path, control_id: str) -> dict[str, Any] | None:
    """La dernière exécution d'un contrôle — colonne de la liste des contrôles."""
    found = list_executions(path, control_id=control_id, limit=1)
    return found[0] if found else None
def delete_execution(path: Path, run_id: str, *, user: dict[str, Any] | None = None) -> dict[str, Any]:
    """Supprime une exécution de la base et retourne l'enregistrement supprimé.
    Seules les exécutions terminales (succeeded, failed, halted) peuvent être supprimées.
    Tenter de supprimer un run en cours (queued, running) lève une ValueError
    afin d'éviter d'orpheliner un worker actif qui continue d'écrire en base.
    Note : les artefacts sur disque (untracked/runs/…) sont supprimés par l'appelant
    (endpoint FastAPI) qui seul connaît le chemin racine.
    """
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM executions WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"run {run_id!r} inconnu")
        execution = _row_to_dict(row)
        guard_audit_deletion(execution)
        if execution.get("status") not in TERMINAL_STATUSES:
            raise ValueError(
                f"Impossible de supprimer le run {run_id!r} en cours "
                f"(statut={execution.get('status')!r}). "
                "Attendez la fin de l'exécution avant de la supprimer."
            )
        conn.execute("DELETE FROM executions WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM execution_steps WHERE run_id = ?", (run_id,))
        if user is not None:
            append_event(
                conn,
                control_id=str(execution["control_id"]),
                action_type="execution_deleted",
                description="Exécution supprimée",
                result="succeeded",
                user=user,
                operation_id=f"{run_id}:deleted",
                run_id=run_id,
                parent_run_id=execution.get("parent_run_id"),
                control_version=str(execution["control_version"]),
            )
    return execution
# ---------------------------------------------------------------------------
# Envois
# ---------------------------------------------------------------------------
def record_send(
    path: Path,
    *,
    send_id: str,
    run_id: str,
    control_id: str,
    target: str,
    payload_sha256: str,
    status: str,
    simulated: bool = True,
) -> None:
    """Journalise un envoi. `simulated` est stocké, pas déduit : l'UI doit pouvoir
    afficher « envoi simulé » sans interpréter le nom de la cible."""
    database.initialize_raw_db(path)
    database.execute(
        path,
        "INSERT OR REPLACE INTO sends (send_id, run_id, control_id, target, simulated, "
        "payload_sha256, status, sent_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            send_id,
            run_id,
            control_id,
            target,
            1 if simulated else 0,
            payload_sha256,
            status,
            now_iso(),
        ),
    )
def list_sends(path: Path, run_id: str) -> list[dict[str, Any]]:
    """Les envois d'une exécution."""
    database.initialize_raw_db(path)
    rows = database.fetch_all(path, "SELECT * FROM sends WHERE run_id = ? ORDER BY sent_at", (run_id,))
    return [dict(row) | {"simulated": bool(row["simulated"])} for row in rows]
# ---------------------------------------------------------------------------
# Dispositions — le cycle de vie de l'anomalie [R2]
# ---------------------------------------------------------------------------
class DispositionConflictError(ValueError):
    """Une disposition active existe déjà pour cette ligne et cette règle.
    L'index unique partiel de §11.1b la refuse au niveau du schéma ; on la traduit
    ici en erreur nommée pour que l'API réponde 409 et non 500.
    """
@dataclass(frozen=True)
class NewDisposition:
    disposition_id: str
    control_id: str
    identity_key: str
    rule_name: str
    judgment: str
    reason: str
    author: str
    control_version: str
    run_id: str
    valid_from_period: str | None = None
    valid_until_period: str | None = None
    reason_category: str | None = None
def create_disposition(path: Path, disposition: NewDisposition) -> dict[str, Any]:
    """Enregistre un jugement.
    La clé porte `rule_name` : une filiale dont on a accepté l'écart de 12 % en
    juillet ne doit pas voir son revenu négatif d'août passer inaperçu. Une
    disposition couvre UNE anomalie précise, pas une ligne en bloc (§11.1b).
    """
    database.initialize_raw_db(path)
    try:
        database.execute(
            path,
            "INSERT INTO dispositions (disposition_id, control_id, identity_key, rule_name, "
            "judgment, reason, author, created_at, control_version_at_disposition, "
            "run_id_at_disposition, valid_from_period, valid_until_period, reason_category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                disposition.disposition_id,
                disposition.control_id,
                disposition.identity_key,
                disposition.rule_name,
                disposition.judgment,
                disposition.reason,
                disposition.author,
                now_iso(),
                disposition.control_version,
                disposition.run_id,
                disposition.valid_from_period,
                disposition.valid_until_period,
                disposition.reason_category,
            ),
        )
    except sqlite3.IntegrityError as err:
        raise DispositionConflictError(
            f"une disposition active existe déjà pour {disposition.identity_key} / "
            f"{disposition.rule_name!r}. La révoquer d'abord — un jugement ne s'écrase "
            "pas, il se remplace."
        ) from err
    created = database.fetch_one(
        path,
        "SELECT * FROM dispositions WHERE disposition_id = ?",
        (disposition.disposition_id,),
    )
    return dict(created) if created is not None else {}
def create_dispositions(path: Path, dispositions: Sequence[NewDisposition]) -> tuple[int, int]:
    """Enregistre un lot de jugements dans UNE transaction : (créés, déjà jugés).

    Même règle que `create_disposition` : une disposition active ne s'écrase pas. Une ligne déjà jugée entre le
    comptage et l'envoi est comptée en conflit et laissée telle quelle ; les autres sont enregistrées. Une seule
    transaction parce qu'un lot filtré compte couramment des milliers de lignes : un commit par ligne le rendrait
    inutilisable.
    """
    database.initialize_raw_db(path)
    created = conflicts = 0
    stamp = now_iso()
    with database.transaction(path) as conn:
        for disposition in dispositions:
            try:
                conn.execute(
                    "INSERT INTO dispositions (disposition_id, control_id, identity_key, rule_name, "
                    "judgment, reason, author, created_at, control_version_at_disposition, "
                    "run_id_at_disposition, valid_from_period, valid_until_period, reason_category) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        disposition.disposition_id,
                        disposition.control_id,
                        disposition.identity_key,
                        disposition.rule_name,
                        disposition.judgment,
                        disposition.reason,
                        disposition.author,
                        stamp,
                        disposition.control_version,
                        disposition.run_id,
                        disposition.valid_from_period,
                        disposition.valid_until_period,
                        disposition.reason_category,
                    ),
                )
                created += 1
            except sqlite3.IntegrityError:
                conflicts += 1
    return created, conflicts
def revoke_disposition(path: Path, disposition_id: str) -> bool:
    """Révoque, ne supprime JAMAIS.
    `revoked_at` conserve la trace du jugement retiré et de son motif. Un DELETE
    ferait disparaître l'information exactement au moment où quelqu'un demanderait
    pourquoi une anomalie est réapparue (§11.1b).
    """
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        cursor = conn.execute(
            "UPDATE dispositions SET revoked_at = ? WHERE disposition_id = ? AND revoked_at IS NULL",
            (now_iso(), disposition_id),
        )
        return bool(cursor.rowcount)
def get_disposition(path: Path, disposition_id: str) -> dict[str, Any] | None:
    """Return one disposition before a mutation needs its control binding."""
    database.initialize_raw_db(path)
    row = database.fetch_one(path, "SELECT * FROM dispositions WHERE disposition_id = ?", (disposition_id,))
    return dict(row) if row is not None else None
def list_dispositions(
    path: Path,
    control_id: str,
    *,
    include_revoked: bool = False,
    period_key: str | None = None,
) -> list[dict[str, Any]]:
    """Les dispositions d'un contrôle. Actives seulement par défaut.
    Si `period_key` est spécifié, filtre sur la validité temporelle :
    - `valid_from_period` <= period_key (ou NULL)
    - `valid_until_period` >= period_key (ou NULL)
    """
    database.initialize_raw_db(path)
    clause = "" if include_revoked else " AND revoked_at IS NULL"
    params: list[Any] = [control_id]
    if period_key:
        clause += " AND (valid_from_period IS NULL OR valid_from_period <= ?)"
        clause += " AND (valid_until_period IS NULL OR valid_until_period >= ?)"
        params.extend([period_key, period_key])
    rows = database.fetch_all(
        path,
        f"SELECT * FROM dispositions WHERE control_id = ?{clause} ORDER BY created_at DESC",
        tuple(params),
    )
    return [dict(row) for row in rows]
# ---------------------------------------------------------------------------
# Planning Progress State (campagnes & étapes)
# ---------------------------------------------------------------------------
def list_campaign_dates(path: Path, control_id: str) -> list[str]:
    """Liste les dates de campagne (distinctes) pour un contrôle, triées par date décroissante."""
    database.initialize_raw_db(path)
    rows = database.fetch_all(
        path,
        "SELECT DISTINCT COALESCE(control_date, '') AS cdate FROM executions WHERE control_id = ? ORDER BY cdate DESC",
        (control_id,),
    )
    return [str(row["cdate"]) for row in rows]
def get_latest_execution_for_campaign(
    path: Path,
    control_id: str,
    campaign_date: str,
) -> dict[str, Any] | None:
    """Retourne la dernière exécution pour un contrôle et une date de campagne."""
    database.initialize_raw_db(path)
    if campaign_date:
        query = "SELECT * FROM executions WHERE control_id = ? AND control_date = ? ORDER BY started_at DESC, run_id DESC LIMIT 1"
        row = database.fetch_one(path, query, (control_id, campaign_date))
    else:
        query = (
            "SELECT * FROM executions WHERE control_id = ? AND (control_date IS NULL OR control_date = '') "
            "ORDER BY started_at DESC, run_id DESC LIMIT 1"
        )
        row = database.fetch_one(path, query, (control_id,))
    return _row_to_dict(row) if row is not None else None
def get_latest_send_for_campaign(
    path: Path,
    control_id: str,
    campaign_date: str,
) -> dict[str, Any] | None:
    """Retourne le dernier envoi pour une campagne (via le run associé)."""
    database.initialize_raw_db(path)
    if campaign_date:
        query = (
            "SELECT s.* FROM sends s "
            "JOIN executions e ON s.run_id = e.run_id "
            "WHERE s.control_id = ? AND e.control_date = ? "
            "ORDER BY s.sent_at DESC LIMIT 1"
        )
        row = database.fetch_one(path, query, (control_id, campaign_date))
    else:
        query = (
            "SELECT s.* FROM sends s "
            "JOIN executions e ON s.run_id = e.run_id "
            "WHERE s.control_id = ? AND (e.control_date IS NULL OR e.control_date = '') "
            "ORDER BY s.sent_at DESC LIMIT 1"
        )
        row = database.fetch_one(path, query, (control_id,))
    return dict(row) if row is not None else None
def count_active_to_follow_dispositions(path: Path, control_id: str) -> int:
    """Compte les dispositions actives 'to_follow' pour ce contrôle."""
    database.initialize_raw_db(path)
    row = database.fetch_one(
        path,
        "SELECT COUNT(*) as cnt FROM dispositions WHERE control_id = ? AND judgment = 'to_follow' AND revoked_at IS NULL",
        (control_id,),
    )
    return int(row["cnt"]) if row is not None else 0
def get_planning_step_states(
    path: Path,
    control_id: str,
    campaign_date: str,
) -> dict[str, dict[str, Any]]:
    """Récupère l'état de chaque étape du planning pour une campagne."""
    database.initialize_raw_db(path)
    rows = database.fetch_all(
        path,
        "SELECT * FROM planning_step_state WHERE control_id = ? AND campaign_date = ?",
        (control_id, campaign_date),
    )
    return {str(row["step_id"]): dict(row) for row in rows}
def upsert_planning_step_auto_state(
    path: Path,
    *,
    control_id: str,
    campaign_date: str,
    step_id: str,
    auto_status: str,
    auto_reason: str,
) -> None:
    """Met à jour ou insère l'état automatique d'une étape sans écraser un éventuel override manuel."""
    database.initialize_raw_db(path)
    now = now_iso()
    database.execute(
        path,
        """
        INSERT INTO planning_step_state (
            control_id, campaign_date, step_id, auto_status, auto_reason, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(control_id, campaign_date, step_id) DO UPDATE SET
            auto_status = excluded.auto_status,
            auto_reason = excluded.auto_reason,
            updated_at = excluded.updated_at
        """,
        (control_id, campaign_date, step_id, auto_status, auto_reason, now),
    )
def set_planning_step_override(
    path: Path,
    *,
    control_id: str,
    campaign_date: str,
    step_id: str,
    manual_status: str,
    manual_reason: str,
    manual_author: str,
) -> None:
    """Applique un forçage manuel sur une étape."""
    database.initialize_raw_db(path)
    now = now_iso()
    database.execute(
        path,
        """
        INSERT INTO planning_step_state (
            control_id, campaign_date, step_id, auto_status, auto_reason,
            manual_status, manual_reason, manual_author, manual_at, updated_at
        ) VALUES (?, ?, ?, 'pending', 'Initial', ?, ?, ?, ?, ?)
        ON CONFLICT(control_id, campaign_date, step_id) DO UPDATE SET
            manual_status = excluded.manual_status,
            manual_reason = excluded.manual_reason,
            manual_author = excluded.manual_author,
            manual_at = excluded.manual_at,
            updated_at = excluded.updated_at
        """,
        (
            control_id,
            campaign_date,
            step_id,
            manual_status,
            manual_reason,
            manual_author,
            now,
            now,
        ),
    )
def clear_planning_step_override(
    path: Path,
    *,
    control_id: str,
    campaign_date: str,
    step_id: str,
) -> None:
    """Supprime le forçage manuel d'une étape (revenir à l'auto)."""
    database.initialize_raw_db(path)
    now = now_iso()
    database.execute(
        path,
        """
        UPDATE planning_step_state SET
            manual_status = NULL,
            manual_reason = NULL,
            manual_author = NULL,
            manual_at = NULL,
            updated_at = ?
        WHERE control_id = ? AND campaign_date = ? AND step_id = ?
        """,
        (now, control_id, campaign_date, step_id),
    )

