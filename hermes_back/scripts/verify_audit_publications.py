"""Verification complete explicite des publications d'audit referencees en SQLite.

Les lectures courantes ne verifient qu'une fois chaque publication par processus (cache) et le demarrage
ne hache plus rien. Ce script rejoue `read_publication_manifest` en entier (empreinte de chaque fichier
liste) sur toutes les publications referencees, y compris les parquets, et affiche un rapport ok/invalide.
Il n'ecrit rien et n'est jamais lance au demarrage.

Usage : python scripts/verify_audit_publications.py [--db CHEMIN] [--untracked-dir CHEMIN]
Code de sortie : 0 si tout est valide, 1 si une publication est invalide, 2 si les references sont illisibles.
"""
from __future__ import annotations
import argparse
import sys
from collections.abc import Callable
from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
def verify_publications(db_path: Path, untracked_dir: Path, report: Callable[[str, str], None]) -> tuple[int, int]:
    """Verify every referenced publication; return ``(valid, invalid)``. ``report(run_id, "ok" | "invalide")``."""
    from app.core import repository
    from app.core.utils_io import clean_filename
    from app.services.audit_publication import AuditPublicationError, read_publication_manifest
    valid = invalid = 0
    for item in repository.list_capture_manifests(db_path):
        reference = item.get("audit_publication") if isinstance(item, dict) else None
        if reference is None:
            continue
        capture = item.get("execution_manifest")
        run_id = str(reference.get("execution_id")) if isinstance(reference, dict) else "?"
        try:
            root = untracked_dir / "runs" / capture["control_id"] / clean_filename(capture["run_id"])
            read_publication_manifest(root, reference)
        except (AuditPublicationError, OSError, KeyError, TypeError, ValueError):
            invalid += 1
            report(run_id, "invalide")
        else:
            valid += 1
            report(run_id, "ok")
    return valid, invalid
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=None, help="base SQLite (defaut : configuration de l'application)")
    parser.add_argument("--untracked-dir", type=Path, default=None, help="racine untracked (defaut : configuration)")
    args = parser.parse_args(argv)
    from app.config import get_db_path, get_untracked_dir
    db_path: Path = args.db or get_db_path()
    untracked_dir: Path = args.untracked_dir or get_untracked_dir()
    try:
        valid, invalid = verify_publications(db_path, untracked_dir, lambda run_id, status: print(f"{status}\t{run_id}"))
    except (OSError, ValueError, TypeError) as error:
        print(f"references illisibles : {type(error).__name__}", file=sys.stderr)
        return 2
    print(f"{valid} valide(s), {invalid} invalide(s)")
    return 1 if invalid else 0
if __name__ == "__main__":
    sys.exit(main())

