"""Purge et detachement des artefacts d'audit (exploitation, hors ligne, application ARRÊTEE).

NE PAS EXECUTER EN PRODUCTION AVANT LE LOT 3 (source d'evaluation « run-outputs »). Tant que les routes
d'evaluation, le workflow CC&C/DATR, processed-rows et les sources ML lisent encore la publication d'audit,
detacher une publication les rend indisponibles (409 audit_unavailable). Ce script ne rend rien de plus
lisible : il retire la dependance a l'audit dans SQLite et libere le disque.

Par defaut c'est un DRY-RUN : rien n'est ecrit, ni en base ni sur disque. `--apply` agit :

  1. copie `hermes.db` vers `hermes.db.bak-<horodatage>` (API de sauvegarde SQLite, verifiee) ;
  2. pour chaque run portant `transform_metrics.audit_publication`, verifie que le parquet `processed` existe
     sous le dossier du run, que le lien `control-trace` est `verified` et que les empreintes concordent ;
     sinon le run reste INTACT et est signale (`skipped`). Le lien n'est pas regenere ;
  3. dans une seule transaction `BEGIN IMMEDIATE` : retire `audit_publication` des metriques et ajoute
     `audit_suppressed: "purged"` ; reecrit `categorization_evaluations.publication_json` et les `state_json`
     des revisions vers `{"schema_version": "run-outputs@1", execution_id, processed_sha256,
     control_trace_manifest_sha256}` ; toute erreur annule tout et rien n'est supprime sur disque ;
  4. APRES le commit, supprime `audit`, `.audit-staging` et `.audit-work` des runs detaches, et seulement
     `.audit-staging` / `.audit-work` des runs non references. Chemins confines sous `<untracked>/runs`,
     liens symboliques et jonctions refuses (jamais suivis) ;
  5. imprime un rapport : runs detaches, ignores, dossiers refuses, octets liberes.

Idempotent : un second `--apply` ne trouve plus rien a faire. Un run marque `purged` dont le dossier
`audit` subsisterait (arret entre commit et suppression) est nettoye au passage suivant.

Les attestations ML `review_revision` sont le condense de l'etat de la revision : reecrire l'etat les
invalide. Le script les SIGNALE (`ml_attestations_invalid`, anciennes et nouvelles empreintes) sans les
recalculer ni les modifier : a refaire par les personnes qui les ont emises.

Usage :
  python scripts/purge_audit_artifacts.py --db CHEMIN --untracked-dir CHEMIN [--apply] [--json]
         [--allow-active-runs]
`--db` et `--untracked-dir` sont obligatoires : aucune valeur par defaut n'est lue dans la configuration,
pour ne jamais viser une base par accident. `--apply` refuse de tourner s'il existe des executions
`queued`/`running` (sauf `--allow-active-runs`, qui laisse tout de meme intacts les dossiers de ces runs).
Code de sortie : 0 rien a signaler, 1 runs ignores ou dossiers refuses, 2 base/references inutilisables.

Script d'exploitation synchrone, hors boucle evenementielle : ne jamais l'appeler depuis l'application.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
AUDIT_DIRECTORIES = ("audit", ".audit-staging", ".audit-work")
TRANSIENT_DIRECTORIES = (".audit-staging", ".audit-work")
ACTIVE_STATUSES = ("queued", "running")
REFERENCE_VERSION = "run-outputs@1"
TRACE_MANIFEST = "control-trace/manifest.json"
HASH_CHUNK = 1024 * 1024
_RUNS_SQL = (
    "SELECT run_id, control_id, status, processed_path, "
    "json_type(transform_metrics_json, '$.audit_publication') IS NOT NULL AS published, "
    "json_extract(transform_metrics_json, '$.audit_suppressed') AS suppressed, "
    "json_extract(transform_metrics_json, '$.control_trace') AS trace "
    "FROM executions"
)
class PurgeError(RuntimeError):
    """The purge cannot proceed safely; nothing was changed."""
@dataclass
class _Detach:
    run_id: str
    run_dir: Path
    reference: dict[str, Any]
@dataclass
class _Target:
    key: str
    path: Path
    size: int
    deleted: bool = False
@dataclass
class _Plan:
    detach: list[_Detach] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    refused: list[dict[str, str]] = field(default_factory=list)
    targets: list[_Target] = field(default_factory=list)
    active: int = 0
def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()
def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
def _begin_immediate(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
def _open(db_path: Path, *, write: bool) -> sqlite3.Connection:
    if not db_path.is_file():
        raise PurgeError("base SQLite introuvable")
    uri = f"{db_path.resolve().as_uri()}?mode={'rw' if write else 'ro'}"
    connection = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection
def _backup(db_path: Path) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = db_path.with_name(f"{db_path.name}.bak-{stamp}")
    if target.exists():
        raise PurgeError("sauvegarde deja presente")
    with closing(_open(db_path, write=False)) as source, closing(sqlite3.connect(target)) as copy:
        source.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise PurgeError("sauvegarde invalide")
    return target.name
def _measure(directory: Path) -> int | None:
    """Total size of regular files, or None as soon as any entry is a symbolic link or junction."""
    total = 0
    pending = [directory]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_symlink() or entry.is_junction():
                    return None
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                else:
                    total += entry.stat(follow_symlinks=False).st_size
    return total
def _scan_runs(runs_root: Path) -> tuple[dict[tuple[str, str], Path], list[dict[str, str]]]:
    """Real run directories ``runs/<control>/<run>``; linked entries are refused and never entered."""
    found: dict[tuple[str, str], Path] = {}
    refused: list[dict[str, str]] = []
    if not runs_root.exists():
        return found, refused
    if _is_link(runs_root):
        raise PurgeError("le dossier runs est un lien symbolique ou une jonction : refus")
    for control in sorted(runs_root.iterdir()):
        if _is_link(control):
            refused.append({"path": control.name, "reason": "link"})
            continue
        if not control.is_dir():
            continue
        for run in sorted(control.iterdir()):
            if _is_link(run):
                refused.append({"path": f"{control.name}/{run.name}", "reason": "link"})
            elif run.is_dir():
                found[(control.name, run.name)] = run
    return found, refused
def _verify_outputs(run_dir: Path, row: sqlite3.Row) -> tuple[dict[str, Any] | None, str | None]:
    """Build the run-outputs reference when processed and the control-trace link are intact, else the reason."""
    root = run_dir.resolve()
    if not row["processed_path"]:
        return None, "processed_missing"
    processed = Path(row["processed_path"]).resolve()
    if not processed.is_relative_to(root):
        return None, "processed_outside_run"
    if not processed.is_file():
        return None, "processed_missing"
    try:
        trace = json.loads(row["trace"]) if row["trace"] else None
    except ValueError:
        trace = None
    if (
        not isinstance(trace, dict)
        or trace.get("status") != "complete"
        or trace.get("path") != TRACE_MANIFEST
        or not isinstance(trace.get("sha256"), str)
    ):
        return None, "control_trace_missing"
    manifest_path = (root / TRACE_MANIFEST).resolve()
    if not manifest_path.is_relative_to(root) or not manifest_path.is_file():
        return None, "control_trace_missing"
    manifest_sha = _file_sha256(manifest_path)
    if manifest_sha != trace["sha256"]:
        return None, "control_trace_digest_mismatch"
    try:
        manifest = json.loads(manifest_path.read_bytes())
    except ValueError:
        return None, "control_trace_unreadable"
    if (
        not isinstance(manifest, dict)
        or manifest.get("execution_id") != row["run_id"]
        or manifest.get("status") != "complete"
        or manifest.get("categorization_link") != "verified"
    ):
        return None, "control_trace_not_verified"
    processed_sha = _file_sha256(processed)
    if manifest.get("processed_sha256") != processed_sha:
        return None, "processed_digest_mismatch"
    return {
        "schema_version": REFERENCE_VERSION,
        "execution_id": row["run_id"],
        "processed_sha256": processed_sha,
        "control_trace_manifest_sha256": manifest_sha,
    }, None
def _rewrite_references(connection: sqlite3.Connection, run_id: str, reference: dict[str, Any], *, write: bool) -> dict[str, Any]:
    """Point evaluations and their revisions at ``reference``; counts what changes, writes only if ``write``.

    Review attestations hash the revision state: for the latest revision of each row the previous and the
    new hash are reported, never recomputed on the attestations themselves.
    """
    from app.domain.categorization_ml_data import digest
    evaluations = revisions = 0
    attestations: list[dict[str, Any]] = []
    encoded = json.dumps(reference, ensure_ascii=False)
    latest = {
        row["row_uid"]: row["version"]
        for row in connection.execute("SELECT row_uid, version FROM categorization_evaluations WHERE run_id = ?", (run_id,)).fetchall()
    }
    for row in connection.execute(
        "SELECT row_uid, publication_json FROM categorization_evaluations WHERE run_id = ?", (run_id,)
    ).fetchall():
        if json.loads(row["publication_json"]) != reference:
            evaluations += 1
            if write:
                connection.execute(
                    "UPDATE categorization_evaluations SET publication_json = ? WHERE run_id = ? AND row_uid = ?",
                    (encoded, run_id, row["row_uid"]),
                )
    for row in connection.execute(
        "SELECT row_uid, version, state_json FROM categorization_evaluation_revisions WHERE run_id = ? ORDER BY row_uid, version",
        (run_id,),
    ).fetchall():
        state = json.loads(row["state_json"])
        if not isinstance(state, dict) or "publication" not in state or state["publication"] == reference:
            continue
        updated = {**state, "publication": reference}
        revisions += 1
        if write:
            connection.execute(
                "UPDATE categorization_evaluation_revisions SET state_json = ? WHERE run_id = ? AND row_uid = ? AND version = ?",
                (json.dumps(updated, ensure_ascii=False), run_id, row["row_uid"], row["version"]),
            )
        if latest.get(row["row_uid"]) == row["version"]:
            attestations.append(
                {
                    "run_id": run_id,
                    "row_uid": row["row_uid"],
                    "version": row["version"],
                    "previous_review_revision": digest(state),
                    "new_review_revision": digest(updated),
                }
            )
    return {"evaluations": evaluations, "revisions": revisions, "attestations": attestations}
def _detach_metrics(connection: sqlite3.Connection, run_id: str) -> bool:
    row = connection.execute("SELECT transform_metrics_json FROM executions WHERE run_id = ?", (run_id,)).fetchone()
    metrics = json.loads(row["transform_metrics_json"] or "{}") if row is not None else {}
    if "audit_publication" not in metrics:
        return False
    metrics.pop("audit_publication")
    metrics["audit_suppressed"] = "purged"
    connection.execute(
        "UPDATE executions SET transform_metrics_json = ? WHERE run_id = ?", (json.dumps(metrics, ensure_ascii=False), run_id)
    )
    return True
def _plan(connection: sqlite3.Connection, runs_root: Path) -> _Plan:
    from app.core.utils_io import clean_filename, confine
    plan = _Plan()
    rows = connection.execute(_RUNS_SQL).fetchall()
    plan.active = sum(1 for row in rows if row["status"] in ACTIVE_STATUSES)
    by_directory = {(row["control_id"], clean_filename(row["run_id"])): row for row in rows}
    found, plan.refused = _scan_runs(runs_root)
    for (control, name), run_dir in sorted(found.items()):
        row = by_directory.get((control, name))
        label = f"{control}/{name}"
        present = [directory for directory in AUDIT_DIRECTORIES if (run_dir / directory).exists() or _is_link(run_dir / directory)]
        names: tuple[str, ...]
        if row is not None and row["published"]:
            reference, reason = _verify_outputs(run_dir, row)
            if reference is None or row["status"] in ACTIVE_STATUSES:
                plan.skipped.append({"run_id": row["run_id"], "reason": reason or "run_active"})
                continue
            plan.detach.append(_Detach(row["run_id"], run_dir, reference))
            names = tuple(present)
        else:
            names = tuple(
                directory
                for directory in present
                if directory in TRANSIENT_DIRECTORIES or (row is not None and row["suppressed"] == "purged")
            )
            if row is not None and row["status"] in ACTIVE_STATUSES:
                if names:
                    plan.skipped.append({"run_id": row["run_id"], "reason": "run_active"})
                continue
        for directory in names:
            try:
                path = confine(runs_root, control, name, directory)
                size = None if _is_link(run_dir / directory) else _measure(path)
            except (OSError, ValueError):
                plan.refused.append({"path": f"{label}/{directory}", "reason": "unreadable_or_outside"})
                continue
            if size is None:
                plan.refused.append({"path": f"{label}/{directory}", "reason": "link_in_tree"})
            else:
                plan.targets.append(_Target(f"{label}/{directory}", path, size))
    return plan
def _apply_database(db_path: Path, plan: _Plan, allow_active_runs: bool) -> dict[str, int]:
    writer = _open(db_path, write=True)
    changed = {"evaluations": 0, "revisions": 0}
    try:
        _begin_immediate(writer)
        try:
            if not allow_active_runs and any(
                row[0] for row in writer.execute("SELECT count(*) FROM executions WHERE status IN ('queued', 'running')")
            ):
                raise PurgeError("des executions actives sont apparues : arret sans modification")
            for item in plan.detach:
                if not _detach_metrics(writer, item.run_id):
                    continue
                counts = _rewrite_references(writer, item.run_id, item.reference, write=True)
                changed["evaluations"] += counts["evaluations"]
                changed["revisions"] += counts["revisions"]
            writer.execute("COMMIT")
        except BaseException:
            if writer.in_transaction:
                writer.execute("ROLLBACK")
            raise
    finally:
        writer.close()
    return changed
def _delete_targets(plan: _Plan) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    for target in plan.targets:
        if _is_link(target.path):
            failures.append({"path": target.key, "reason": "link"})
            continue
        try:
            shutil.rmtree(target.path)
        except OSError:
            failures.append({"path": target.key, "reason": "delete_failed"})
        else:
            target.deleted = True
    return failures
def purge(db_path: Path, untracked_dir: Path, *, apply: bool = False, allow_active_runs: bool = False) -> dict[str, Any]:
    """Plan (always), then detach and delete when ``apply``. Returns the report."""
    db_path, untracked_dir = Path(db_path), Path(untracked_dir)
    if _is_link(untracked_dir):
        raise PurgeError("le dossier untracked est un lien symbolique ou une jonction : refus")
    runs_root = untracked_dir / "runs"
    with closing(_open(db_path, write=False)) as reader:
        plan = _plan(reader, runs_root)
        counts = {item.run_id: _rewrite_references(reader, item.run_id, item.reference, write=False) for item in plan.detach}
    report: dict[str, Any] = {
        "mode": "apply" if apply else "dry-run",
        "backup": None,
        "active_runs": plan.active,
        "detached": [
            {"run_id": item.run_id, "evaluations": counts[item.run_id]["evaluations"], "revisions": counts[item.run_id]["revisions"]}
            for item in plan.detach
        ],
        "skipped": plan.skipped,
        "refused": plan.refused,
        "evaluations_rewritten": sum(item["evaluations"] for item in counts.values()),
        "revisions_rewritten": sum(item["revisions"] for item in counts.values()),
        "ml_attestations_invalid": [attestation for item in counts.values() for attestation in item["attestations"]],
        "bytes_reclaimable": sum(target.size for target in plan.targets),
        "bytes_freed": 0,
    }
    if apply:
        if plan.active and not allow_active_runs:
            raise PurgeError(
                f"{plan.active} execution(s) active(s) (queued/running) : arreter l'application ou utiliser --allow-active-runs"
            )
        if plan.detach:
            report["backup"] = _backup(db_path)
            changed = _apply_database(db_path, plan, allow_active_runs)
            report["evaluations_rewritten"], report["revisions_rewritten"] = changed["evaluations"], changed["revisions"]
        report["refused"] = [*plan.refused, *_delete_targets(plan)]
        report["bytes_freed"] = sum(target.size for target in plan.targets if target.deleted)
    report["directories"] = [{"path": target.key, "bytes": target.size, "deleted": target.deleted} for target in plan.targets]
    return report
def _print(report: dict[str, Any]) -> None:
    print(f"mode : {report['mode']}" + (f" (sauvegarde : {report['backup']})" if report["backup"] else ""))
    if report["active_runs"]:
        print(f"execution(s) active(s) : {report['active_runs']}")
    print(f"runs detaches : {len(report['detached'])}")
    for item in report["detached"]:
        print(f"  {item['run_id']}\tevaluations={item['evaluations']}\trevisions={item['revisions']}")
    print(f"runs ignores : {len(report['skipped'])}")
    for item in report["skipped"]:
        print(f"  {item['run_id']}\t{item['reason']}")
    print(f"dossiers refuses : {len(report['refused'])}")
    for item in report["refused"]:
        print(f"  {item['path']}\t{item['reason']}")
    print(f"attestations ML invalidees a refaire : {len(report['ml_attestations_invalid'])}")
    print(f"octets a liberer : {report['bytes_reclaimable']} ; liberes : {report['bytes_freed']}")
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="base SQLite hermes.db (obligatoire)")
    parser.add_argument("--untracked-dir", type=Path, required=True, help="racine untracked contenant runs/ (obligatoire)")
    parser.add_argument("--apply", action="store_true", help="agir (defaut : dry-run)")
    parser.add_argument("--allow-active-runs", action="store_true", help="ne pas refuser en presence d'executions actives")
    parser.add_argument("--json", action="store_true", dest="as_json", help="rapport JSON sur la sortie standard")
    args = parser.parse_args(argv)
    try:
        report = purge(args.db, args.untracked_dir, apply=args.apply, allow_active_runs=args.allow_active_runs)
    except (PurgeError, OSError, ValueError, sqlite3.Error) as error:
        print(f"purge impossible : {type(error).__name__} : {error}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print(report)
    return 1 if report["skipped"] or report["refused"] else 0
if __name__ == "__main__":
    sys.exit(main())

