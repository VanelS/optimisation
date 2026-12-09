"""Startup-only verification and private retention; never publish, attach or purge.

All I/O is synchronous and must run before submissions, outside the event loop.
Only SQLite references define publication visibility. Inventory results are private
retention hints, not references that a reader or terminal transition may consume.
"""

import asyncio
import os
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any

from loguru import logger

from app.core import repository
from app.core.utils_io import clean_filename
from app.services.audit_publication import VERSION, AuditPublicationError, _confined, _decode, _hash_file, read_publication_manifest

MAX_INTERNAL_MANIFEST_BYTES = 16 * 1024 * 1024
# Below the minimal fixture (~5 KiB) and oldest on-disk capture (~6.7 KiB).
# Tiny resources cannot grant retention; they are skipped without diagnostics.
MIN_CAPTURE_RESOURCE_BYTES = 1024
Report = Callable[[dict[str, str]], None]


class AuditReconciliationError(ValueError):
    """Unsafe or unavailable inventory forbids the subsequent legacy cleanup."""


def report_reconciliation(event: dict[str, str]) -> None:
    """Log invariant codes only, never paths, input values or exception messages."""
    logger.info("{}", event["code"])


def require_reconciliation_worker() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AuditReconciliationError("audit.reconciliation_requires_worker")


def _document(path: Path) -> dict[str, Any]:
    if path.stat().st_size > MAX_INTERNAL_MANIFEST_BYTES:
        raise AuditReconciliationError("audit.internal_manifest_too_large")
    value = _decode(path.read_bytes())
    if not isinstance(value, dict):
        raise AuditReconciliationError("audit.internal_manifest_invalid")
    return value


def _directories(root: Path) -> Iterator[Path]:
    if root.is_symlink() or root.is_junction():
        raise AuditReconciliationError("audit.linked_inventory_root")
    if not root.exists():
        return
    for child in root.iterdir():
        if child.is_symlink() or child.is_junction():
            continue
        if child.is_dir():
            yield child


def _capture_root(archive: Path, manifest: Mapping[str, Any], root: Path, *, capture_id: str | None = None) -> Path:
    """Bind even an internal hashed resource to this run and the trusted archive."""
    from app.services.execution_manifest import verify_execution_capture

    control, run = manifest["control_id"], manifest["run_id"]
    if not isinstance(control, str) or not isinstance(run, str) or root.parts[-2:] != (control, clean_filename(run)):
        raise AuditReconciliationError("audit.capture_run_mismatch")
    raw = Path(manifest["capture_root"])
    expected_id = capture_id or raw.name
    if not isinstance(expected_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", expected_id) is None:
        raise AuditReconciliationError("audit.capture_identity_invalid")
    expected = _confined(archive, f"{control}/{run}/{expected_id}")
    if raw != expected or raw.resolve() != expected:
        raise AuditReconciliationError("audit.capture_scope_invalid")
    _confined(expected, "capture.json")
    for entry in [manifest["definition"], *manifest["inputs"].values()]:
        path = Path(entry["archived_path"])
        _confined(expected, path.relative_to(expected).as_posix())
    verify_execution_capture(dict(manifest))
    return expected


def _publication_capture(archive: Path, root: Path, manifest: dict[str, Any]) -> Path:
    ref = manifest["input_manifest_ref"]
    if not isinstance(ref, str) or re.fullmatch(r"resources/[a-f0-9]{64}\.bin", ref) is None:
        raise AuditReconciliationError("audit.input_manifest_reference_invalid")
    snapshot = manifest["execution_snapshot"]
    if snapshot["manifeste_entree_ref"] != ref:
        raise AuditReconciliationError("audit.input_manifest_reference_invalid")
    if any(snapshot[name] != manifest[name] for name in ("execution_id", "generation_id", "capture_id", "audit_statut")):
        raise AuditReconciliationError("audit.snapshot_identity_invalid")
    entries = [entry for entry in manifest["files"] if entry.get("resource_ref") == ref]
    if len(entries) != 1:
        raise AuditReconciliationError("audit.input_manifest_unresolved")
    entry = entries[0]
    if entry["path"] != f"audit/{manifest['generation_id']}/{ref}" or entry["sha256"] != Path(ref).stem:
        raise AuditReconciliationError("audit.input_manifest_digest_invalid")
    path = _confined(root, entry["path"])
    if _hash_file(path) != entry["sha256"] or path.stat().st_size != entry["size"]:
        raise AuditReconciliationError("audit.input_manifest_digest_invalid")
    capture = _document(path)
    if capture["run_id"] != manifest["execution_id"] or capture["control_id"] != snapshot["controle_id"]:
        raise AuditReconciliationError("audit.input_manifest_run_invalid")
    return _capture_root(archive, capture, root, capture_id=manifest["capture_id"])


def _reference(root: Path, reference: Mapping[str, Any]) -> dict[str, Any]:
    generation = reference["generation_id"]
    if not isinstance(generation, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", generation) is None:
        raise AuditReconciliationError("audit.generation_identity_invalid")
    if reference["manifest_path"] != f"audit/{generation}/manifest.json":
        raise AuditReconciliationError("audit.manifest_scope_invalid")
    _confined(root, reference["manifest_path"])
    manifest = read_publication_manifest(root, reference)
    if clean_filename(manifest["execution_id"]) != root.name or manifest["execution_snapshot"]["controle_id"] != root.parent.name:
        raise AuditReconciliationError("audit.publication_run_invalid")
    return manifest


def reconcile_audit_artifacts(archive_root: Path, *, db_path: Path | None = None, report: Report = report_reconciliation) -> set[str]:
    """Return private capture retention roots, checking SQLite then private files.

    A missing/corrupt publication is reported without dropping its SQLite capture.
    Failure to read references or inventory aborts cleanup. Invalid orphan metadata
    never grants retention. No filesystem or SQLite mutation occurs here.
    """
    require_reconciliation_worker()
    archive = archive_root.resolve()
    runs = archive.parent / "runs"
    retained: set[str] = set()
    referenced: set[tuple[Path, str]] = set()
    try:
        metrics = repository.list_capture_manifests(db_path) if db_path is not None else []
        if any(not isinstance(item, dict) for item in metrics):
            raise AuditReconciliationError("audit.reconciliation_references_unavailable")
    except (OSError, ValueError, TypeError, sqlite3.Error):
        raise AuditReconciliationError("audit.reconciliation_references_unavailable") from None

    invalid_metadata = (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError)
    for item in metrics:
        capture = item.get("execution_manifest")
        if isinstance(capture, dict) and isinstance(capture.get("capture_root"), str):
            # SQLite remains the retention authority even if captured bytes were lost.
            retained.add(capture["capture_root"])
        if "audit_publication" not in item:
            continue
        try:
            reference = item["audit_publication"]
            if not isinstance(capture, dict):
                raise AuditReconciliationError("audit.publication_capture_unavailable")
            root = _confined(runs, f"{capture['control_id']}/{clean_filename(capture['run_id'])}")
            referenced.add((root, reference["generation_id"]))
            manifest = _reference(root, reference)
            retained.add(str(_publication_capture(archive, root, manifest)))
        except invalid_metadata:
            report({"code": "audit.publication_invalid"})
        else:
            report({"code": "audit.publication_verified"})

    try:
        for control in _directories(runs):
            for root in _directories(control):
                for generation in _directories(root / "audit"):
                    if (root, generation.name) in referenced:
                        continue
                    report({"code": "audit.orphan_preserved"})
                    try:
                        marker = _confined(root, f"audit/{generation.name}/manifest.json")
                        value = _document(marker)
                        reference = {
                            "schema_version": VERSION,
                            "manifest_path": marker.relative_to(root).as_posix(),
                            "manifest_sha256": _hash_file(marker),
                            **{name: value[name] for name in ("execution_id", "generation_id", "audit_statut", "counts")},
                        }
                        manifest = _reference(root, reference)
                        retained.add(str(_publication_capture(archive, root, manifest)))
                    except invalid_metadata:
                        report({"code": "audit.orphan_invalid"})
                    else:
                        report({"code": "audit.capture_retained"})
                for staging_run in _directories(root / ".audit-staging"):
                    for staging in _directories(staging_run):
                        report({"code": "audit.staging_preserved"})
                        resources = _confined(root, f".audit-staging/{staging_run.name}/{staging.name}/resources", exists=False)
                        if not resources.exists():
                            continue
                        with os.scandir(resources) as entries:
                            for entry in entries:
                                if re.fullmatch(r"[a-f0-9]{64}\.bin", entry.name) is None:
                                    continue
                                try:
                                    path = Path(entry.path)
                                    is_junction = getattr(entry, "is_junction", path.is_junction)
                                    if entry.is_symlink() or is_junction():
                                        raise AuditReconciliationError("audit.staging_resource_invalid")
                                    size = entry.stat(follow_symlinks=False).st_size
                                    if size < MIN_CAPTURE_RESOURCE_BYTES:
                                        continue
                                    if size > MAX_INTERNAL_MANIFEST_BYTES:
                                        raise AuditReconciliationError("audit.internal_manifest_too_large")
                                    _confined(root, path.relative_to(root).as_posix())
                                    content = path.read_bytes()
                                    if len(content) > MAX_INTERNAL_MANIFEST_BYTES:
                                        raise AuditReconciliationError("audit.internal_manifest_too_large")
                                    if sha256(content).hexdigest() != path.stem:
                                        raise AuditReconciliationError("audit.staging_resource_invalid")
                                    value = _decode(content)
                                    if not isinstance(value, dict):
                                        raise AuditReconciliationError("audit.internal_manifest_invalid")
                                    if "capture_root" not in value:
                                        continue
                                    if value["run_id"] != staging_run.name:
                                        raise AuditReconciliationError("audit.staging_run_invalid")
                                    retained.add(str(_capture_root(archive, value, root)))
                                except invalid_metadata:
                                    report({"code": "audit.staging_resource_invalid"})
                                else:
                                    report({"code": "audit.capture_retained"})
                for _work_run in _directories(root / ".audit-work"):
                    report({"code": "audit.work_preserved"})
    except (OSError, AuditPublicationError, AuditReconciliationError):
        raise AuditReconciliationError("audit.reconciliation_inventory_unavailable") from None
    return retained
