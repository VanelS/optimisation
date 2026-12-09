"""Run a local ML worker separately from the API; no production deployment."""
from __future__ import annotations
import argparse
import sqlite3
import sys
import threading
import uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import configure_categorization_ml_worker_threads, settings
from app.services.categorization_ml_registry import Registry, RegistryError
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="Existing absolute, trusted local directory")
    parser.add_argument("--storage", choices=("local", "production"), default="local")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-seconds", type=float, default=5)
    args = parser.parse_args()
    if args.storage != "local" or not settings.categorization_ml_enabled or args.poll_seconds < 1:
        parser.error("Local storage and CATEGORIZATION_ML_ENABLED=true required; production is deferred")
    configure_categorization_ml_worker_threads()
    try:
        store = Registry(args.root)
        owner = uuid.uuid4().hex
        while True:
            store.run_once(owner)
            if args.once:
                return 0
            threading.Event().wait(args.poll_seconds)
    except KeyboardInterrupt:
        return 130
    except (RegistryError, OSError, sqlite3.Error):
        print("Local ML worker unavailable", file=sys.stderr)
        return 1
if __name__ == "__main__":
    raise SystemExit(main())

