"""Local-only ML catalogue and fenced, single-process training worker.

The OS lock is held for the entire training, not just a lease: a slow but live
worker cannot be replaced by heartbeat expiry. Every SQLite connection belongs
to its calling thread. This is not a production/distributed worker guarantee.
"""
from __future__ import annotations
import builtins
import hashlib
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from app.domain.categorization_ml_data import (
    FEATURES,
    MAX_BYTES,
    canonical,
    digest,
    import_records,
    parse_json,
    prepare_snapshot,
    read_bounded,
    taxonomy_pairs,
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_datasets (
  id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, content_sha256 TEXT NOT NULL,
  summary TEXT NOT NULL, author TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ml_jobs (
  id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES ml_datasets(id),
  seed INTEGER NOT NULL, status TEXT NOT NULL, step TEXT NOT NULL,
  author TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
  owner TEXT, token TEXT, heartbeat REAL, error_code TEXT, model_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ml_one_running ON ml_jobs(status) WHERE status='running';
CREATE TABLE IF NOT EXISTS ml_models (
  id TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE REFERENCES ml_jobs(id),
  dataset_id TEXT NOT NULL REFERENCES ml_datasets(id), sha256 TEXT NOT NULL,
  summary TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ml_deployment (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL,
  context TEXT NOT NULL
);
INSERT OR IGNORE INTO ml_deployment VALUES(1,0,'{"mode":"off","model_id":null}');
CREATE TABLE IF NOT EXISTS ml_deployment_history (
  version INTEGER PRIMARY KEY, previous TEXT NOT NULL, current TEXT NOT NULL,
  author TEXT NOT NULL, reason TEXT NOT NULL, evidence TEXT, action TEXT NOT NULL,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ml_campaigns (
  campaign_id TEXT PRIMARY KEY, pin TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ml_campaign_temporal_contexts (
  campaign_id TEXT PRIMARY KEY REFERENCES ml_campaigns(campaign_id),
  context TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ml_observations (
  campaign_id TEXT PRIMARY KEY REFERENCES ml_campaigns(campaign_id),
  metrics TEXT NOT NULL, author TEXT NOT NULL, created REAL NOT NULL
);
"""
_MODELS: OrderedDict[tuple[str, str, str], Any] = OrderedDict()
_MODEL_LOCK = threading.Lock()
class RegistryError(Exception):
    """A fixed public code, never the underlying exception or sensitive input."""
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)
class Registry:
    def __init__(self, root: str | Path):
        configured = Path(root)
        if not configured.is_absolute() or not configured.is_dir():
            raise RegistryError("LOCAL_ROOT_REQUIRED")
        self.root = configured.resolve(strict=True)
        self._lock_owner = threading.local()
        for name in ("datasets", "models", "staging"):
            self.path(name).mkdir(exist_ok=True)
        with self.connection() as db:
            db.executescript(SCHEMA)
    def path(self, relative: str) -> Path:
        target = (self.root / relative).resolve()
        if not target.is_relative_to(self.root):
            raise RegistryError("STORAGE_UNAVAILABLE")
        return target
    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path("registry.sqlite3"), timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
        finally:
            db.close()
    @staticmethod
    def identifier(value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", value):
            raise RegistryError("NOT_FOUND")
        return value
    @staticmethod
    def write_json(path: Path, value: Any) -> str:
        content = canonical(value).encode("utf-8")
        if len(content) > MAX_BYTES:
            raise RegistryError("IMPORT_TOO_LARGE")
        with path.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        return hashlib.sha256(content).hexdigest()
    def import_dataset(self, payload: Any, author: str) -> dict[str, Any]:
        if (
            not isinstance(payload, dict)
            or set(payload) - {"records", "taxonomy", "features"}
            or not {"records", "taxonomy"} <= set(payload)
        ):
            raise RegistryError("INVALID_IMPORT")
        features = payload.get("features", list(FEATURES))
        if not isinstance(features, list) or any(not isinstance(key, str) for key in features):
            raise RegistryError("INVALID_IMPORT")
        identifier = uuid.uuid4().hex
        stage = self.path(f"staging/{identifier}")
        stage.mkdir()
        try:
            self.write_json(stage / "records.json", payload["records"])
            records = import_records(stage / "records.json", self.root)
            snapshot = prepare_snapshot(records, payload["taxonomy"], tuple(features))
            summary = {"rows": len(snapshot.examples), "excluded": len(snapshot.excluded), "duplicates": snapshot.duplicates}
            envelope = {"records": records, "taxonomy": snapshot.taxonomy, "features": list(snapshot.features), "sha256": snapshot.sha256}
            checksum = self.write_json(stage / "snapshot.json", envelope)
            (stage / "records.json").unlink()
            stage.rename(self.path(f"datasets/{identifier}"))
            with self.connection() as db:
                db.execute(
                    "INSERT INTO ml_datasets VALUES(?,?,?,?,?,?)",
                    (identifier, snapshot.sha256, checksum, canonical(summary), author, time.time()),
                )
            return self.detail("datasets", identifier)
        except (ValueError, TypeError, KeyError) as exc:
            raise RegistryError("INVALID_IMPORT") from exc
        finally:
            # Only this unpublished, random staging directory is eligible for cleanup.
            if stage.exists():
                for name in ("records.json", "snapshot.json"):
                    (stage / name).unlink(missing_ok=True)
                stage.rmdir()
    def snapshot(self, identifier: str):
        identifier = self.identifier(identifier)
        with self.connection() as db:
            row = db.execute("SELECT * FROM ml_datasets WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise RegistryError("NOT_FOUND")
        content = read_bounded(self.path(f"datasets/{identifier}/snapshot.json"), self.root)
        if hashlib.sha256(content).hexdigest() != row["content_sha256"]:
            raise RegistryError("DATASET_CORRUPT")
        raw = parse_json(content)
        snapshot = prepare_snapshot(raw["records"], raw["taxonomy"], tuple(raw["features"]))
        if snapshot.sha256 != row["sha256"] or raw["sha256"] != row["sha256"]:
            raise RegistryError("DATASET_CORRUPT")
        return snapshot
    def enqueue(self, dataset_id: str, seed: int, author: str) -> dict[str, Any]:
        dataset_id = self.identifier(dataset_id)
        if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
            raise RegistryError("INVALID_JOB")
        self.snapshot(dataset_id)
        identifier, now = uuid.uuid4().hex, time.time()
        with self.connection() as db:
            db.execute(
                "INSERT INTO ml_jobs(id,dataset_id,seed,status,step,author,created,updated) VALUES(?,?,?,'queued','queued',?,?,?)",
                (identifier, dataset_id, seed, author, now, now),
            )
        return self.detail("jobs", identifier)
    @staticmethod
    def public(kind: str, row: sqlite3.Row) -> dict[str, Any]:
        fields = {
            "datasets": ("id", "sha256", "created"),
            "jobs": ("id", "dataset_id", "seed", "status", "step", "created", "updated", "heartbeat", "error_code", "model_id"),
            "models": ("id", "job_id", "dataset_id", "sha256", "created"),
        }[kind]
        result = {key: row[key] for key in fields}
        if kind != "jobs":
            result["summary"] = parse_json(row["summary"].encode("utf-8"))
        return result
    def list(self, kind: str, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        if kind not in {"datasets", "jobs", "models"}:
            raise RegistryError("NOT_FOUND")
        if not 1 <= limit <= 100 or not 0 <= offset <= 100_000:
            raise RegistryError("INVALID_PAGE")
        with self.connection() as db:
            rows = db.execute(f"SELECT * FROM ml_{kind} ORDER BY created DESC,id LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [self.public(kind, row) for row in rows]
    def detail(self, kind: str, identifier: str) -> dict[str, Any]:
        if kind not in {"datasets", "jobs", "models"}:
            raise RegistryError("NOT_FOUND")
        with self.connection() as db:
            row = db.execute(f"SELECT * FROM ml_{kind} WHERE id=?", (self.identifier(identifier),)).fetchone()
        if row is None:
            raise RegistryError("NOT_FOUND")
        return self.public(kind, row)
    @contextmanager
    def worker_lock(self):
        with self.path("worker.lock").open("a+b") as stream:
            if sys.platform == "win32":
                import msvcrt
                stream.seek(0, 2)
                if stream.tell() == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    yield False
                    return
            else:
                import fcntl
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    yield False
                    return
            try:
                self._lock_owner.held = True
                yield True
            finally:
                self._lock_owner.held = False
                if sys.platform == "win32":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    def claim(self, owner: str, stale_seconds: float = 60) -> dict[str, Any] | None:
        """Caller MUST hold worker_lock through claim, heartbeat and completion."""
        if not getattr(self._lock_owner, "held", False):
            raise RegistryError("WORKER_LOCK_REQUIRED")
        now = time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "UPDATE ml_jobs SET status='failed',step='interrupted',error_code='WORKER_INTERRUPTED',updated=?,token=NULL "
                    "WHERE status='running' AND heartbeat<?",
                    (now, now - stale_seconds),
                )
                if db.execute("SELECT 1 FROM ml_jobs WHERE status='running'").fetchone():
                    db.commit()
                    return None
                row = db.execute("SELECT * FROM ml_jobs WHERE status='queued' ORDER BY created,id LIMIT 1").fetchone()
                if row is None:
                    db.commit()
                    return None
                token = uuid.uuid4().hex
                db.execute(
                    "UPDATE ml_jobs SET status='running',step='training',owner=?,token=?,heartbeat=?,updated=? WHERE id=? AND status='queued'",
                    (owner, token, now, now, row["id"]),
                )
                db.commit()
                return {**dict(row), "token": token, "owner": owner}
            except BaseException:
                db.rollback()
                raise
    def heartbeat(self, job: dict[str, Any]) -> bool:
        with self.connection() as db:
            changed = db.execute(
                "UPDATE ml_jobs SET heartbeat=?,updated=? WHERE id=? AND token=? AND owner=? AND status='running'",
                (time.time(), time.time(), job["id"], job["token"], job["owner"]),
            ).rowcount
        return changed == 1
    def model_path(self, identifier: str) -> Path:
        self.detail("models", identifier)
        return self.path(f"models/{self.identifier(identifier)}/model.json")
    @staticmethod
    def compatibility(taxonomy: dict[str, Any], features) -> tuple[str, tuple[str, ...]]:
        taxonomy_pairs(taxonomy)
        if (
            not isinstance(features, (list, tuple))
            or not features
            or any(not isinstance(key, str) for key in features)
            or len(features) != len(set(features))
            or set(features) - set(FEATURES)
        ):
            raise RegistryError("INCOMPATIBLE_FEATURES")
        return digest(taxonomy), tuple(features)
    def verified_artifact(self, model_id: str, taxonomy: dict[str, Any], features):
        """Validate complete trusted publication, not a taxonomy supplied by the artifact."""
        from app.domain.categorization_ml import load_model
        taxonomy_sha, expected_features = self.compatibility(taxonomy, features)
        entry = self.detail("models", model_id)
        summary = entry["summary"]
        if summary["taxonomy_sha256"] != taxonomy_sha or tuple(summary["features"]) != expected_features:
            raise RegistryError("INCOMPATIBLE_MODEL")
        directory = self.model_path(model_id).parent
        content = read_bounded(directory / "model.json", self.root)
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise RegistryError("ARTIFACT_CORRUPT")
        envelope = parse_json(content)
        report_bytes = read_bounded(directory / "report.json", self.root)
        report = parse_json(report_bytes)
        manifest = parse_json(read_bounded(directory / "manifest.json", self.root))
        if (
            manifest != {**summary, "model_sha256": entry["sha256"], "report_sha256": hashlib.sha256(report_bytes).hexdigest()}
            or digest(report) != envelope["payload"]["manifest"]["report_sha256"]
            or report["snapshot_sha256"] != summary["snapshot_sha256"]
            or envelope["payload"]["manifest"]["snapshot_sha256"] != summary["snapshot_sha256"]
        ):
            raise RegistryError("ARTIFACT_CORRUPT")
        key = (str(self.root), model_id, entry["sha256"])
        with _MODEL_LOCK:
            model = _MODELS.get(key)
            if model is None:
                model = load_model(directory / "model.json", self.root, taxonomy)
                if model.transform.features != expected_features:
                    raise RegistryError("INCOMPATIBLE_MODEL")
                _MODELS[key] = model
                if len(_MODELS) > 8:
                    _MODELS.popitem(last=False)
            else:
                _MODELS.move_to_end(key)
        return model, report, entry
    def deployment(self) -> dict[str, Any]:
        with self.connection() as db:
            row = db.execute("SELECT version,context FROM ml_deployment WHERE singleton=1").fetchone()
        return {**parse_json(row["context"].encode()), "version": row["version"]}
    def history(self, limit: int = 100) -> builtins.list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RegistryError("INVALID_PAGE")
        with self.connection() as db:
            rows = db.execute("SELECT * FROM ml_deployment_history ORDER BY version DESC LIMIT ?", (limit,)).fetchall()
        # Full reason/evidence are local audit data, not unconstrained HTTP strings.
        return [
            {
                "version": row["version"],
                "previous": parse_json(row["previous"].encode()),
                "current": parse_json(row["current"].encode()),
                "action": row["action"],
                "created": row["created"],
                "reason_sha256": digest(row["reason"]),
                "author_sha256": digest(row["author"]),
                "evidence_attested": row["evidence"] is not None,
            }
            for row in rows
        ]
    @staticmethod
    def audit_text(value: Any) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > 2048 or "\x00" in value:
            raise RegistryError("INVALID_AUDIT")
        return value
    def promote(
        self,
        *,
        expected_version: int,
        model_id: str | None,
        mode: str,
        taxonomy: dict[str, Any],
        features,
        author: str,
        reason: str,
        evidence: dict[str, Any] | None = None,
        rollback_version: int | None = None,
    ) -> dict[str, Any]:
        taxonomy_sha, features = self.compatibility(taxonomy, features)
        self.audit_text(author)
        self.audit_text(reason)
        if type(expected_version) is not int or expected_version < 0 or mode not in {"off", "shadow", "assist"}:
            raise RegistryError("INVALID_DEPLOYMENT")
        if rollback_version is not None:
            if type(rollback_version) is not int or rollback_version < 1 or rollback_version > expected_version:
                raise RegistryError("INVALID_ROLLBACK")
            with self.connection() as db:
                row = db.execute("SELECT current FROM ml_deployment_history WHERE version=?", (rollback_version,)).fetchone()
            if row is None:
                raise RegistryError("NOT_FOUND")
            previous_target = parse_json(row["current"].encode())
            if previous_target["model_id"] != model_id or previous_target["mode"] != mode:
                raise RegistryError("INVALID_ROLLBACK")
        entry = None
        if model_id is not None:
            _, _, entry = self.verified_artifact(model_id, taxonomy, features)
            snapshot = self.snapshot(entry["dataset_id"])
            if snapshot.sha256 != entry["summary"]["snapshot_sha256"]:
                raise RegistryError("DATASET_CORRUPT")
        elif mode != "off":
            raise RegistryError("MODEL_REQUIRED")
        if mode == "assist":
            keys = {
                "evaluation_reference",
                "criteria_reference",
                "approved_by",
                "independent_validation",
                "gain_approved",
                "critical_classes_approved",
                "model_id",
                "taxonomy_sha256",
                "features_sha256",
                "context_policy_reference",
                "confidentiality_approved",
            }
            if (
                not isinstance(evidence, dict)
                or set(evidence) != keys
                or any(
                    evidence[key] is not True
                    for key in ("independent_validation", "gain_approved", "critical_classes_approved", "confidentiality_approved")
                )
                or evidence["model_id"] != model_id
                or evidence["taxonomy_sha256"] != taxonomy_sha
                or evidence["features_sha256"] != digest(features)
            ):
                raise RegistryError("ASSIST_APPROVAL_REQUIRED")
            for key in ("evaluation_reference", "criteria_reference", "approved_by", "context_policy_reference"):
                self.audit_text(evidence[key])
        elif evidence is not None:
            raise RegistryError("INVALID_APPROVAL")
        context = {
            "mode": mode,
            "model_id": model_id,
            "taxonomy_sha256": taxonomy_sha,
            "features": list(features),
            "dataset_id": entry["dataset_id"] if entry else None,
            "snapshot_sha256": entry["summary"]["snapshot_sha256"] if entry else None,
        }
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                current = db.execute("SELECT * FROM ml_deployment WHERE singleton=1").fetchone()
                if current["version"] != expected_version:
                    raise RegistryError("DEPLOYMENT_CONFLICT")
                version = expected_version + 1
                db.execute(
                    "UPDATE ml_deployment SET version=?,context=? WHERE singleton=1 AND version=?",
                    (version, canonical(context), expected_version),
                )
                db.execute(
                    "INSERT INTO ml_deployment_history VALUES(?,?,?,?,?,?,?,?)",
                    (
                        version,
                        current["context"],
                        canonical(context),
                        author,
                        reason,
                        canonical(evidence) if evidence else None,
                        "rollback" if rollback_version is not None else "promotion",
                        time.time(),
                    ),
                )
                db.commit()
                return {**context, "version": version}
            except BaseException:
                db.rollback()
                raise
    def pin_campaign(
        self, campaign_id: str, taxonomy: dict[str, Any], features, *, context_scope: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Return a detached pin; stored JSON is immutable across promotions/restarts."""
        self.audit_text(campaign_id)
        taxonomy_sha, features = self.compatibility(taxonomy, features)
        # Detach and validate JSON before opening a transaction. Legacy pins with
        # no scope may only restart with no scope; never silently upgrade them.
        if context_scope is not None and not isinstance(context_scope, dict):
            raise RegistryError("INVALID_PIN")
        scope = parse_json(canonical(context_scope).encode())
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                saved = db.execute("SELECT pin FROM ml_campaigns WHERE campaign_id=?", (campaign_id,)).fetchone()
                if saved is not None:
                    existing = parse_json(saved["pin"].encode())
                    if (
                        existing["taxonomy_sha256"] != taxonomy_sha
                        or existing.get("available_features", existing["features"]) != list(features)
                        or existing.get("context_scope") != scope
                    ):
                        raise RegistryError("CAMPAIGN_CONTEXT_CONFLICT")
                    db.commit()
                    return existing
                row = db.execute("SELECT version,context FROM ml_deployment WHERE singleton=1").fetchone()
                deployment = parse_json(row["context"].encode())
                mode, model_id = deployment["mode"], deployment["model_id"]
                pin = {
                    "campaign_id": campaign_id,
                    "deployment_version": row["version"],
                    "mode": mode,
                    "model_id": model_id,
                    "dataset_id": deployment.get("dataset_id"),
                    "snapshot_sha256": deployment.get("snapshot_sha256"),
                    "taxonomy_sha256": taxonomy_sha,
                    "features": deployment.get("features", list(features)) if mode != "off" else list(features),
                    "available_features": list(features),
                    "index_id": deployment.get("dataset_id"),
                    "index_sha256": deployment.get("snapshot_sha256"),
                    "status": "off" if mode == "off" else "ready",
                    "error_code": None,
                    "context_scope": scope,
                }
                if mode != "off":
                    try:
                        if set(pin["features"]) - set(features):
                            raise RegistryError("INCOMPATIBLE_FEATURES")
                        self.verified_artifact(model_id, taxonomy, pin["features"])
                        self.snapshot(pin["dataset_id"])
                    except (RegistryError, ValueError, KeyError, TypeError, OSError, sqlite3.Error, ImportError) as exc:
                        pin["status"] = "unavailable"
                        pin["error_code"] = exc.code if isinstance(exc, RegistryError) else "ARTIFACT_UNAVAILABLE"
                db.execute("INSERT INTO ml_campaigns VALUES(?,?,?)", (campaign_id, canonical(pin), time.time()))
                db.commit()
                return pin
            except BaseException:
                db.rollback()
                raise
    def pin_temporal_context(self, campaign_id: str, context: dict[str, Any]) -> dict[str, Any]:
        """Freeze first-batch availability separately from the comparable scope.

        Return the persisted context on restart, including on mismatch, so callers
        can disable retrieval and trace the original cutoff without overwriting it.
        """
        self.audit_text(campaign_id)
        if not isinstance(context, dict) or set(context) != {"prediction_period", "prediction_date", "cutoff"}:
            raise RegistryError("INVALID_PIN")
        if any(value is not None and not isinstance(value, str) for value in context.values()):
            raise RegistryError("INVALID_PIN")
        encoded = canonical(context)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM ml_campaigns WHERE campaign_id=?", (campaign_id,)).fetchone() is None:
                    raise RegistryError("NOT_FOUND")
                db.execute("INSERT OR IGNORE INTO ml_campaign_temporal_contexts VALUES(?,?)", (campaign_id, encoded))
                saved = db.execute("SELECT context FROM ml_campaign_temporal_contexts WHERE campaign_id=?", (campaign_id,)).fetchone()
                db.commit()
                return parse_json(saved["context"].encode())
            except BaseException:
                db.rollback()
                raise
    def checked_pin(self, pin: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(pin, dict) or not isinstance(pin.get("campaign_id"), str):
            raise RegistryError("INVALID_PIN")
        with self.connection() as db:
            row = db.execute("SELECT pin FROM ml_campaigns WHERE campaign_id=?", (pin["campaign_id"],)).fetchone()
        if row is None or canonical(pin) != row["pin"]:
            raise RegistryError("INVALID_PIN")
        if pin["status"] != "ready":
            raise RegistryError("PIN_UNAVAILABLE")
        return pin
    def load_pinned_model(self, pin: dict[str, Any], taxonomy: dict[str, Any]):
        pin = self.checked_pin(pin)
        if digest(taxonomy) != pin["taxonomy_sha256"]:
            raise RegistryError("INCOMPATIBLE_MODEL")
        return self.verified_artifact(pin["model_id"], taxonomy, pin["features"])[0]
    def pinned_development_indices(self, pin: dict[str, Any]) -> tuple[int, ...]:
        pin = self.checked_pin(pin)
        snapshot = self.snapshot(pin["dataset_id"])
        if snapshot.sha256 != pin["snapshot_sha256"]:
            raise RegistryError("DATASET_CORRUPT")
        _, report, _ = self.verified_artifact(pin["model_id"], snapshot.taxonomy, pin["features"])
        indices = report["partition"]["development"]
        if (
            not isinstance(indices, list)
            or not indices
            or len(set(indices)) != len(indices)
            or any(type(i) is not int or not 0 <= i < len(snapshot.examples) for i in indices)
            or set(indices) & set(report["partition"]["test"])
        ):
            raise RegistryError("ARTIFACT_CORRUPT")
        return tuple(indices)
    def observe(self, campaign_id: str, metrics: dict[str, Any], author: str) -> dict[str, Any]:
        """Persist one immutable aggregate per campaign; no rows/text/category names."""
        self.audit_text(author)
        self.audit_text(campaign_id)
        required = {"rows", "residual_rows", "abstained", "unknown_features", "category_counts", "scope_sha256"}
        if not isinstance(metrics, dict) or set(metrics) != required:
            raise RegistryError("INVALID_METRICS")
        counts = (metrics["rows"], metrics["residual_rows"], metrics["abstained"])
        if any(type(n) is not int or not 0 <= n <= 20_000 for n in counts) or max(counts[1:]) > counts[0]:
            raise RegistryError("INVALID_METRICS")
        unknown, categories = metrics["unknown_features"], metrics["category_counts"]
        if (
            not isinstance(unknown, dict)
            or set(unknown) - set(FEATURES)
            or not isinstance(categories, dict)
            or len(categories) > 512
            or any(not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key) for key in categories)
            or any(type(n) is not int or not 0 <= n <= counts[0] for n in list(unknown.values()) + list(categories.values()))
            or sum(categories.values()) != counts[0] - counts[2]
            or not isinstance(metrics["scope_sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", metrics["scope_sha256"])
        ):
            raise RegistryError("INVALID_METRICS")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                pin = db.execute("SELECT pin FROM ml_campaigns WHERE campaign_id=?", (campaign_id,)).fetchone()
                if pin is None:
                    raise RegistryError("NOT_FOUND")
                context = parse_json(pin["pin"].encode())
                if set(unknown) - set(context["features"]):
                    raise RegistryError("INVALID_METRICS")
                previous = db.execute("SELECT metrics FROM ml_observations WHERE campaign_id=?", (campaign_id,)).fetchone()
                if previous and previous["metrics"] != canonical(metrics):
                    raise RegistryError("OBSERVATION_CONFLICT")
                db.execute("INSERT OR IGNORE INTO ml_observations VALUES(?,?,?,?)", (campaign_id, canonical(metrics), author, time.time()))
                db.commit()
                return {"campaign_sha256": digest(campaign_id), "metrics": metrics, "model_id": context["model_id"]}
            except BaseException:
                db.rollback()
                raise
    def observations(self, limit: int = 100) -> builtins.list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RegistryError("INVALID_PAGE")
        with self.connection() as db:
            rows = db.execute(
                "SELECT o.*,c.pin FROM ml_observations o JOIN ml_campaigns c USING(campaign_id) ORDER BY o.created DESC,o.campaign_id LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "campaign_sha256": digest(row["campaign_id"]),
                "created": row["created"],
                "model_id": parse_json(row["pin"].encode())["model_id"],
                "metrics": parse_json(row["metrics"].encode()),
            }
            for row in rows
        ]
    def drift(self, campaign_id: str, baseline_campaign_id: str | None = None, min_support: int = 30) -> dict[str, Any]:
        if type(min_support) is not int or not 1 <= min_support <= 20_000:
            raise RegistryError("INVALID_METRICS")
        with self.connection() as db:
            current = db.execute("SELECT metrics FROM ml_observations WHERE campaign_id=?", (campaign_id,)).fetchone()
            baseline = db.execute("SELECT metrics FROM ml_observations WHERE campaign_id=?", (baseline_campaign_id,)).fetchone()
        if current is None:
            raise RegistryError("NOT_FOUND")
        metrics = parse_json(current["metrics"].encode())
        result = {
            "campaign_sha256": digest(campaign_id),
            "rows": metrics["rows"],
            "residual_rows": metrics["residual_rows"],
            "abstention_rate": metrics["abstained"] / metrics["rows"] if metrics["rows"] else None,
            "unknown_rates": {
                key: count / metrics["rows"] if metrics["rows"] else None for key, count in metrics["unknown_features"].items()
            },
            "status": "baseline_absent",
            "total_variation": None,
            "automatic_action": False,
            "limits": [
                "Descriptive signal only; no universal alert threshold",
                "Scope fingerprint must include effective rules and population",
                "No automatic retraining or promotion",
            ],
        }
        if baseline is None:
            return result
        reference = parse_json(baseline["metrics"].encode())
        if reference["scope_sha256"] != metrics["scope_sha256"]:
            result["status"] = "scope_mismatch"
        elif min(reference["rows"], metrics["rows"]) < min_support:
            result["status"] = "insufficient_support"
        else:
            left, right = metrics["category_counts"], reference["category_counts"]
            # Distribution includes abstentions, so the masses sum to one.
            difference = sum(
                abs(left.get(key, 0) / metrics["rows"] - right.get(key, 0) / reference["rows"]) for key in set(left) | set(right)
            )
            difference += abs(metrics["abstained"] / metrics["rows"] - reference["abstained"] / reference["rows"])
            result["status"] = "descriptive"
            result["total_variation"] = difference / 2
        return result
    def run_once(self, owner: str, *, stale_seconds: float = 60, heartbeat_seconds: float = 5) -> bool:
        if stale_seconds < 10 or not 0 < heartbeat_seconds < stale_seconds / 2:
            raise RegistryError("INVALID_WORKER_OPTIONS")
        with self.worker_lock() as acquired:
            if not acquired:
                return False
            job = self.claim(owner, stale_seconds)
            if job is None:
                return False
            stop, lost = threading.Event(), threading.Event()
            def pulse():
                while not stop.wait(heartbeat_seconds):
                    try:
                        if not self.heartbeat(job):
                            lost.set()
                            return
                    except (RegistryError, OSError, sqlite3.Error):
                        lost.set()
                        return
            thread = threading.Thread(target=pulse, daemon=True)
            thread.start()
            try:
                self.train_job(job, lost)
            except (
                RegistryError,
                OSError,
                sqlite3.Error,
                ValueError,
                TypeError,
                KeyError,
                RuntimeError,
                MemoryError,
                ArithmeticError,
                ImportError,
            ):
                with self.connection() as db:
                    db.execute(
                        "UPDATE ml_jobs SET status='failed',step='failed',error_code='TRAINING_FAILED',updated=?,token=NULL "
                        "WHERE id=? AND owner=? AND token=? AND status='running'",
                        (time.time(), job["id"], job["owner"], job["token"]),
                    )
            finally:
                stop.set()
                thread.join()
            return True
    def train_job(self, job: dict[str, Any], lost: threading.Event) -> None:
        if not getattr(self._lock_owner, "held", False):
            raise RegistryError("WORKER_LOCK_REQUIRED")
        from app.domain.categorization_ml import load_model, save_model, train
        snapshot = self.snapshot(job["dataset_id"])
        model, report = train(snapshot, job["seed"])
        identifier = uuid.uuid4().hex
        stage = self.path(f"staging/{identifier}")
        stage.mkdir()
        try:
            save_model(model, stage / "model.json", self.root)
            loaded = load_model(stage / "model.json", self.root, snapshot.taxonomy)
            probe = [row.features for row in snapshot.examples]
            if loaded.predict(probe) != model.predict(probe):
                raise RegistryError("ARTIFACT_INVALID")
            report_checksum = self.write_json(stage / "report.json", report)
            content = read_bounded(stage / "model.json", self.root)
            checksum = hashlib.sha256(content).hexdigest()
            if model.manifest["report_sha256"] != hashlib.sha256(canonical(report).encode("utf-8")).hexdigest():
                raise RegistryError("ARTIFACT_INVALID")
            summary = {
                "snapshot_sha256": snapshot.sha256,
                "taxonomy_sha256": model.manifest["taxonomy_sha256"],
                "features": list(snapshot.features),
                "metrics": {
                    name: {key: value for key, value in report[name].items() if key != "classes"} if report[name] else None
                    for name in ("test", "residual")
                },
                "limits": report["limits"],
            }
            self.write_json(stage / "manifest.json", {**summary, "model_sha256": checksum, "report_sha256": report_checksum})
            with (stage / "model.json").open("r+b") as stream:
                os.fsync(stream.fileno())
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    current = db.execute(
                        "SELECT 1 FROM ml_jobs WHERE id=? AND token=? AND owner=? AND status='running'",
                        (job["id"], job["token"], job["owner"]),
                    ).fetchone()
                    if lost.is_set() or current is None:
                        raise RegistryError("CLAIM_LOST")
                    # Complete directory first; unreferenced crash leftovers never become candidates.
                    stage.rename(self.path(f"models/{identifier}"))
                    now = time.time()
                    db.execute(
                        "INSERT INTO ml_models VALUES(?,?,?,?,?,?)",
                        (identifier, job["id"], job["dataset_id"], checksum, canonical(summary), now),
                    )
                    db.execute(
                        "UPDATE ml_jobs SET status='succeeded',step='published',model_id=?,updated=?,token=NULL WHERE id=?",
                        (identifier, now, job["id"]),
                    )
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
        finally:
            if stage.exists():
                for name in ("model.json", "report.json", "manifest.json"):
                    (stage / name).unlink(missing_ok=True)
                stage.rmdir()

