"""Active les hooks git versionnes (.githooks). Idempotent.

Appele a la main (`python scripts/install_hooks.py`) et par .kilo/setup-script.ps1.
Ne fait rien en CI ni hors depot git.
"""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = ".githooks"
def git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
    return result.stdout.strip()
def current_hooks_path() -> str | None:
    try:
        return git("config", "--local", "--get", "core.hooksPath")
    except subprocess.CalledProcessError:
        return None
def main() -> int:
    if os.environ.get("CI"):
        print("install_hooks : CI detectee, hooks non installes.")
        return 0
    if not (ROOT / ".git").exists():
        print("install_hooks : pas de depot git ici, hooks non installes.", file=sys.stderr)
        return 1
    if current_hooks_path() == HOOKS_DIR:
        print(f"install_hooks : core.hooksPath deja positionne sur {HOOKS_DIR}.")
        return 0
    try:
        git("config", "--local", "core.hooksPath", HOOKS_DIR)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"install_hooks : echec de la configuration git ({error})", file=sys.stderr)
        return 1
    print(f"install_hooks : core.hooksPath = {HOOKS_DIR}")
    return 0
if __name__ == "__main__":
    sys.exit(main())

