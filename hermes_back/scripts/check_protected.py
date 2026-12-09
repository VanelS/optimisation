"""Bloque la modification des fichiers proteges (AGENTS.md) et du harnais lui-meme.

Validation humaine explicite requise : HERMES_ALLOW_PROTECTED=1.

Modes :
  --staged        fichiers de l'index (pre-commit)                     -> bloquant
  --range [ref]   ref...HEAD, base auto-detectee si absente (pre-push) -> bloquant
  (defaut)        modifications locales vs HEAD + non suivis           -> avertissement seul
"""
from __future__ import annotations
import json
import os
import re
import subprocess
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "scripts" / "protected-files.json"
KILO_CONFIG_PATH = ROOT / "kilo.jsonc"
BASE_CANDIDATES = ("@{u}", "origin/HEAD", "origin/main", "origin/master", "origin/develop")
ASK_RULE = re.compile(r'^\s*"([^"]+)"\s*:\s*"ask"', re.MULTILINE)
def load_patterns(config_path: Path = CONFIG_PATH) -> list[str]:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    return [*config["protected"], *config["harness"]]
def glob_to_regex(glob: str) -> re.Pattern[str]:
    """``**`` correspond a tout (separateurs inclus), ``*`` a un segment de chemin."""
    parts = re.split(r"(\*\*|\*)", glob)
    source = "".join(".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part) for part in parts)
    return re.compile(f"^{source}$")
def match_protected(files: list[str], patterns: list[str]) -> list[str]:
    regexes = [glob_to_regex(pattern) for pattern in patterns]
    normalized = [file.replace("\\", "/") for file in files]
    return [file for file in normalized if any(regex.match(file) for regex in regexes)]
def kilo_drift(kilo_text: str, patterns: list[str]) -> list[str]:
    """kilo.jsonc (permissions edit "ask") doit rester aligne sur protected-files.json."""
    asked = set(ASK_RULE.findall(kilo_text))
    expected = set(patterns)
    missing = sorted(expected - asked)
    extra = sorted(asked - expected)
    return [
        *(f"absent de kilo.jsonc (edit/ask) : {pattern}" for pattern in missing),
        *(f"absent de protected-files.json : {pattern}" for pattern in extra),
    ]
def git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
    return result.stdout.strip()
def try_git(*args: str) -> str | None:
    try:
        return git(*args)
    except (subprocess.CalledProcessError, OSError):
        return None
def lines(text: str | None) -> list[str]:
    return [line for line in (text or "").splitlines() if line]
def detect_base() -> str | None:
    for candidate in BASE_CANDIDATES:
        base = try_git("merge-base", candidate, "HEAD")
        if base:
            return base
    return None
def changed_files(mode: str, range_ref: str | None) -> list[str]:
    if mode == "staged":
        return lines(git("diff", "--cached", "--name-only", "--diff-filter=ACMRD"))
    if mode == "range":
        base = try_git("merge-base", range_ref, "HEAD") if range_ref else detect_base()
        if not base:
            print("check_protected : aucune branche de base detectee, controle de plage ignore.", file=sys.stderr)
            return []
        return lines(git("diff", "--name-only", f"{base}...HEAD"))
    tracked = lines(try_git("diff", "--name-only", "HEAD"))
    untracked = lines(try_git("ls-files", "--others", "--exclude-standard"))
    return [*tracked, *untracked]
def parse_args(argv: list[str]) -> tuple[str, str | None]:
    if "--staged" in argv:
        return "staged", None
    if "--range" in argv:
        index = argv.index("--range")
        following = argv[index + 1] if index + 1 < len(argv) else None
        return "range", following if following and not following.startswith("--") else None
    return "worktree", None
def main(argv: list[str]) -> int:
    mode, range_ref = parse_args(argv)
    patterns = load_patterns()
    drift = kilo_drift(KILO_CONFIG_PATH.read_text(encoding="utf-8"), patterns)
    if drift:
        print("check_protected : incoherence entre kilo.jsonc et scripts/protected-files.json", file=sys.stderr)
        print("\n".join(f"  - {entry}" for entry in drift), file=sys.stderr)
        return 1
    hits = match_protected(changed_files(mode, range_ref), patterns)
    if not hits:
        print(f"check_protected : OK (mode {mode})")
        return 0
    listing = "\n".join(f"  - {file}" for file in hits)
    if mode == "worktree":
        print(f"check_protected : fichiers proteges modifies (validation humaine requise) :\n{listing}")
        return 0
    if os.environ.get("HERMES_ALLOW_PROTECTED") == "1":
        print(f"check_protected : fichiers proteges autorises par HERMES_ALLOW_PROTECTED=1 :\n{listing}")
        return 0
    print(
        f"check_protected : fichiers proteges modifies sans validation humaine :\n{listing}\n"
        "Un humain peut valider en relancant avec HERMES_ALLOW_PROTECTED=1.",
        file=sys.stderr,
    )
    return 1
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

