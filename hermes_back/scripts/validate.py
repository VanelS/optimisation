"""Gate de validation unique : appele par l'agent, les hooks git et (a terme) la CI.

  python scripts/validate.py --fast  hygiene, protections, ruff, logging, collecte pytest, tests cibles
  python scripts/validate.py --full  (defaut) fast + mypy cliquet + pytest complet
  --staged | --range [ref]           fichiers de l'index / de la plage, check_protected bloquant (hooks)

Options reservees aux humains (denied cote agent, voir kilo.jsonc) :
  --write-baseline         regenere scripts/quality-baseline.json (ruff + mypy)
  --update-known-failures  retire de tests/known-failures.txt les tests repares

Arret au premier echec, code retour != 0. Stdlib uniquement.
"""
from __future__ import annotations
import ast
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from collections import Counter
from collections.abc import Callable
from pathlib import Path
import check_protected
ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = ROOT / "scripts" / "quality-baseline.json"
KNOWN_FAILURES_PATH = ROOT / "tests" / "known-failures.txt"
FAILURE_TAIL_LINES = 30
MAX_ADDED_FILE_BYTES = 500 * 1024
STRICT_RUFF_RULES = "E4,E7,E9,F,ASYNC"
INFO_MARKERS = ("NOUVELLES", "amelioration", "informatif", "quarantaine", "connue(s)")
PYTEST_NOISE = ("Flushing the async trace logging queue",)
PYTEST_NO_TESTS_COLLECTED = 5
DEBUGGER_MODULES = ("pdb", "ipdb", "pudb")
PROTECTED_BRANCHES = ("main", "master")
FULL_RUN_TRIGGERS = ("app/", "tests/", "requirements", "pyproject.toml", "pytest.ini", "conftest.py")
TEXT_EXTENSIONS = {".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".ps1", ".sh", ".jsonc"}
MYPY_ERROR_LINE = re.compile(r"^(?P<file>[^:\n]+):\d+(?::\d+)?: error: .*?(?:\s+\[(?P<code>[\w-]+)\])?$")
PYTEST_FAILED_LINE = re.compile(r"^FAILED (?P<id>\S+)")
StepResult = tuple[bool, str]
class Step:
    def __init__(self, name: str, run: Callable[[], StepResult]) -> None:
        self.name = name
        self.run = run
# --------------------------------------------------------------------------- pur : baselines
def compare_counts(current: dict[str, int], baseline: dict[str, int]) -> tuple[list[str], list[str]]:
    """Retourne (regressions, ameliorations). Regression : compte en hausse ou cle nouvelle."""
    regressions = [f"{key} : {baseline.get(key, 0)} -> {count}" for key, count in sorted(current.items()) if count > baseline.get(key, 0)]
    improvements = [f"{key} : {count} -> {current.get(key, 0)}" for key, count in sorted(baseline.items()) if current.get(key, 0) < count]
    return regressions, improvements
def relative_posix(path: str) -> str:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            candidate = candidate.relative_to(ROOT)
        except ValueError:
            return candidate.as_posix()
    return candidate.as_posix()
def count_ruff_violations(ruff_json: str) -> dict[str, int]:
    counter = Counter(f"{relative_posix(item['filename'])}::{item['code']}" for item in json.loads(ruff_json) if item.get("code"))
    return dict(counter)
def count_mypy_errors(mypy_output: str) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for line in mypy_output.splitlines():
        match = MYPY_ERROR_LINE.match(line.strip())
        if match:
            counter[f"{relative_posix(match['file'])}::{match['code'] or 'error'}"] += 1
    return dict(counter)
def load_baseline(path: Path = BASELINE_PATH) -> dict[str, dict[str, int]]:
    if not path.exists():
        return {"ruff": {}, "mypy": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {"ruff": data.get("ruff", {}), "mypy": data.get("mypy", {})}
def save_baseline(ruff: dict[str, int], mypy: dict[str, int], path: Path = BASELINE_PATH) -> None:
    payload = {
        "_comment": "Cliquet qualite : compte par fichier::regle. Une hausse ou une cle nouvelle echoue. Regenere par un humain (--write-baseline).",
        "ruff": dict(sorted(ruff.items())),
        "mypy": dict(sorted(mypy.items())),
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
# --------------------------------------------------------------------------- pur : tests
def parse_known_failures(text: str) -> list[str]:
    stripped = (line.strip() for line in text.splitlines())
    return [line for line in stripped if line and not line.startswith("#")]
def read_known_failures(path: Path = KNOWN_FAILURES_PATH) -> list[str]:
    return parse_known_failures(path.read_text(encoding="utf-8")) if path.exists() else []
def parse_failed_ids(pytest_output: str) -> list[str]:
    matches = (PYTEST_FAILED_LINE.match(line) for line in pytest_output.splitlines())
    return [match["id"] for match in matches if match]
def read_collect_ignore(path: Path = ROOT / "conftest.py") -> list[str]:
    """Lit la liste litterale racine sans executer le bootstrap de conftest."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "collect_ignore" for target in node.targets):
            try:
                ignored = ast.literal_eval(node.value)
            except (ValueError, TypeError) as error:
                raise ValueError("collect_ignore doit etre une liste litterale de chemins") from error
            if not isinstance(ignored, list) or not all(isinstance(entry, str) for entry in ignored):
                raise ValueError("collect_ignore doit etre une liste litterale de chemins")
            return ignored
    return []
def app_module_name(source: str) -> str | None:
    """`app/a/b/x.py` -> `a.b.x` (pytest.ini : pythonpath = app). `__init__` ignore."""
    path = Path(source)
    if path.parts[:1] != ("app",) or path.suffix != ".py" or path.stem == "__init__":
        return None
    return ".".join(path.relative_to("app").with_suffix("").parts)
def imports_module(test_text: str, module: str) -> bool:
    pattern = rf"(?:from|import)\s+(?:app\.)?{re.escape(module)}\b"
    return re.search(pattern, test_text) is not None
def is_test_file(path: str) -> bool:
    return path.startswith("tests/") and Path(path).name.startswith("test_") and path.endswith(".py")
def select_tests(changed: list[str], test_files: dict[str, str], ignored: list[str] | None = None) -> tuple[list[str], list[str]]:
    """Retourne (tests a lancer, sources modifiees sans test correspondant).

    `test_files` : chemin relatif -> contenu. Correspondance par nom (`test_<stem>*.py`) ou par import du module.
    `ignored` : chemins de fichiers ou repertoires exclus de la selection.
    """
    ignored_paths = [Path(path) for path in ignored or []]
    def is_ignored(path: str) -> bool:
        return any(Path(path).is_relative_to(excluded) for excluded in ignored_paths)
    test_files = {path: text for path, text in test_files.items() if not is_ignored(path)}
    selected = {path for path in changed if is_test_file(path) and not is_ignored(path)}
    untested: list[str] = []
    for source in changed:
        module = app_module_name(source)
        if module is None:
            continue
        stem = Path(source).stem
        matches = {path for path, text in test_files.items() if Path(path).name.startswith(f"test_{stem}") or imports_module(text, module)}
        selected |= matches
        if not matches:
            untested.append(source)
    return sorted(selected), sorted(untested)
def requires_full_run(changed: list[str]) -> bool:
    return any(file.startswith(FULL_RUN_TRIGGERS) for file in changed)
# --------------------------------------------------------------------------- pur : hygiene
def read_text_if_textual(path: Path) -> str | None:
    if path.suffix not in TEXT_EXTENSIONS:
        return None
    data = path.read_bytes()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None
def hygiene_problems(name: str, text: str) -> list[str]:
    problems = []
    for number, line in enumerate(text.splitlines(), start=1):
        if line != line.rstrip():
            problems.append(f"{name}:{number} : espace en fin de ligne")
            break
    if text and (not text.endswith("\n") or text.endswith(("\n\n", "\r\n\r\n"))):
        problems.append(f"{name} : le fichier doit se terminer par exactement un saut de ligne")
    if re.search(r"^(<{7}|>{7})( |$)", text, re.MULTILINE):
        problems.append(f"{name} : marqueur de conflit de fusion")
    return problems
def syntax_problems(name: str, text: str) -> list[str]:
    suffix = Path(name).suffix
    try:
        if suffix == ".json":
            json.loads(text)
        elif suffix == ".toml":
            tomllib.loads(text)
        elif suffix in (".yaml", ".yml"):
            return yaml_problems(name, text)
        elif suffix == ".py":
            return debug_statement_problems(name, text)
    except (json.JSONDecodeError, tomllib.TOMLDecodeError, SyntaxError) as error:
        return [f"{name} : syntaxe invalide ({error})"]
    return []
def yaml_problems(name: str, text: str) -> list[str]:
    try:
        import yaml
    except ImportError:
        return []
    try:
        list(yaml.safe_load_all(text))
    except yaml.YAMLError as error:
        return [f"{name} : YAML invalide ({str(error).splitlines()[0]})"]
    return []
def imported_modules(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module:
        return [node.module]
    return []
def debug_statement_problems(name: str, text: str) -> list[str]:
    problems = []
    for node in ast.walk(ast.parse(text)):
        if any(module in DEBUGGER_MODULES for module in imported_modules(node)):
            problems.append(f"{name}:{node.lineno} : import de debogueur")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "breakpoint":
            problems.append(f"{name}:{node.lineno} :  oublie")
    return problems
# --------------------------------------------------------------------------- environnement
def python_executable() -> str:
    for candidate in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if candidate.exists():
            return str(candidate)
    return sys.executable
def child_env() -> dict[str, str]:
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "IS_DEV_MODE": "true", "NO_COLOR": "1"}
def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=ROOT, env=child_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
def filter_noise(output: str) -> str:
    return "\n".join(line for line in output.splitlines() if not any(noise in line for noise in PYTEST_NOISE))
def combined_output(result: subprocess.CompletedProcess[str]) -> str:
    return filter_noise((result.stdout or "") + (result.stderr or ""))
def existing_files(files: list[str]) -> list[str]:
    return sorted({file.replace("\\", "/") for file in files if (ROOT / file).is_file()})
def changed_files(args: list[str]) -> list[str]:
    mode, range_ref = check_protected.parse_args(args)
    return existing_files(check_protected.changed_files(mode, range_ref))
def repo_test_files() -> dict[str, str]:
    tests = (path for path in (ROOT / "tests").rglob("test_*.py"))
    return {path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8", errors="replace") for path in tests}
# --------------------------------------------------------------------------- etapes
def step_check_protected(args: list[str]) -> StepResult:
    flags = [flag for flag in ("--staged", "--range") if flag in args]
    if "--range" in args:
        index = args.index("--range")
        if index + 1 < len(args) and not args[index + 1].startswith("--"):
            flags.append(args[index + 1])
    result = run_command([sys.executable, "scripts/check_protected.py", *flags])
    return result.returncode == 0, combined_output(result)
def step_hygiene(files: list[str], staged: bool) -> StepResult:
    problems: list[str] = []
    for file in files:
        text = read_text_if_textual(ROOT / file)
        if text is None:
            continue
        problems += hygiene_problems(file, text)
        problems += syntax_problems(file, text)
        if is_new_large_file(file):
            problems.append(f"{file} : fichier ajoute de plus de {MAX_ADDED_FILE_BYTES // 1024} Ko")
    if staged:
        branch = check_protected.try_git("branch", "--show-current")
        if branch in PROTECTED_BRANCHES:
            problems.append(f"commit direct interdit sur la branche {branch}")
    return not problems, "\n".join(problems)
def is_new_large_file(file: str) -> bool:
    if (ROOT / file).stat().st_size <= MAX_ADDED_FILE_BYTES:
        return False
    return check_protected.try_git("cat-file", "-e", f"HEAD:{file}") is None
def step_ruff_strict() -> StepResult:
    result = run_command([python_executable(), "-m", "ruff", "check", "--no-cache", "--select", STRICT_RUFF_RULES])
    return result.returncode == 0, combined_output(result)
def step_ruff_format() -> StepResult:
    result = run_command([python_executable(), "-m", "ruff", "format", "--check", "--no-cache"])
    return result.returncode == 0, combined_output(result)
def run_ruff_json() -> subprocess.CompletedProcess[str]:
    return run_command([python_executable(), "-m", "ruff", "check", "--no-cache", "--output-format", "json"])
def step_ruff_baseline() -> StepResult:
    result = run_ruff_json()
    try:
        current = count_ruff_violations(result.stdout)
    except json.JSONDecodeError:
        return False, combined_output(result)
    return report_ratchet("ruff", current, load_baseline()["ruff"])
def run_mypy() -> subprocess.CompletedProcess[str]:
    return run_command([python_executable(), "-m", "mypy", "app", "--no-pretty", "--no-color-output", "--show-error-codes"])
def step_mypy_baseline() -> StepResult:
    result = run_mypy()
    if result.returncode not in (0, 1):
        return False, combined_output(result)
    return report_ratchet("mypy", count_mypy_errors(result.stdout), load_baseline()["mypy"])
def report_ratchet(tool: str, current: dict[str, int], baseline: dict[str, int]) -> StepResult:
    regressions, improvements = compare_counts(current, baseline)
    lines = [f"{tool} : {sum(current.values())} erreur(s) connue(s), baseline {sum(baseline.values())}"]
    if improvements:
        lines.append(f"{tool} : {len(improvements)} amelioration(s), a elaguer par un humain (--write-baseline)")
    if regressions:
        lines.append(f"{tool} : NOUVELLES violations (fichier::regle : baseline -> actuel)")
        lines += [f"  - {entry}" for entry in regressions]
    return not regressions, "\n".join(lines)
def step_logging_pattern(files: list[str]) -> StepResult:
    if not files:
        return True, "aucun fichier app/ a verifier"
    result = run_command([python_executable(), "scripts/check_logging_pattern.py", *files])
    return result.returncode == 0, combined_output(result)
def pytest_command(extra: list[str]) -> list[str]:
    deselect = [part for test_id in read_known_failures() for part in ("--deselect", test_id)]
    return [python_executable(), "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short", "-rf", *deselect, *extra]
def step_pytest(extra: list[str]) -> StepResult:
    result = run_command(pytest_command(extra))
    output = combined_output(result)
    note = f"{len(read_known_failures())} test(s) en quarantaine (tests/known-failures.txt)"
    return result.returncode in (0, PYTEST_NO_TESTS_COLLECTED), f"{output}\n{note}"
def step_pytest_collect() -> StepResult:
    result = run_command([python_executable(), "-m", "pytest", "-p", "no:cacheprovider", "--collect-only", "-q"])
    return result.returncode == 0, combined_output(result)
def app_files(files: list[str]) -> list[str]:
    return [file for file in files if file.startswith("app/") and file.endswith(".py")]
def build_steps(args: list[str], files: list[str], skip_heavy: bool) -> list[Step]:
    fast = "--fast" in args
    staged = "--staged" in args
    steps = [
        Step("check_protected", lambda: step_check_protected(args)),
        Step(f"hygiene ({len(files)} fichier(s))", lambda: step_hygiene(files, staged)),
        Step(f"ruff strict ({STRICT_RUFF_RULES})", step_ruff_strict),
        Step("ruff format --check", step_ruff_format),
        Step("ruff cliquet", step_ruff_baseline),
        Step("logging pattern", lambda: step_logging_pattern(app_files(files) if fast else all_app_files())),
    ]
    if fast:
        if requires_full_run(files):
            steps.append(Step("pytest collecte", step_pytest_collect))
        steps.append(targeted_tests_step(files))
    elif skip_heavy:
        steps.append(Step("mypy + pytest complet (ignores : aucun fichier concerne)", lambda: (True, "")))
    else:
        steps += [Step("mypy cliquet", step_mypy_baseline), Step("pytest complet", lambda: step_pytest([]))]
    return steps
def all_app_files() -> list[str]:
    return sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "app").rglob("*.py"))
def targeted_tests_step(files: list[str]) -> Step:
    selected, untested = select_tests(files, repo_test_files(), ignored=read_collect_ignore())
    def run() -> StepResult:
        notes = [f"  - {source} : aucun test correspondant (informatif)" for source in untested]
        if not selected:
            return True, "\n".join(["aucun test cible", *notes])
        ok, output = step_pytest(selected)
        return ok, "\n".join([output, *notes])
    return Step(f"pytest cible ({len(selected)} fichier(s))", run)
# --------------------------------------------------------------------------- modes humains
def write_baseline() -> int:
    ruff_result = run_ruff_json()
    mypy_result = run_mypy()
    save_baseline(count_ruff_violations(ruff_result.stdout), count_mypy_errors(mypy_result.stdout))
    print(f"validate : {BASELINE_PATH.relative_to(ROOT)} regenere")
    return 0
def update_known_failures() -> int:
    known = read_known_failures()
    if not known:
        print("validate : aucune entree en quarantaine")
        return 0
    result = run_command([python_executable(), "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=no", "-rf", *known])
    still_failing = set(parse_failed_ids(combined_output(result)))
    kept = [test_id for test_id in known if test_id in still_failing]
    header = [line for line in KNOWN_FAILURES_PATH.read_text(encoding="utf-8").splitlines() if line.startswith("#")]
    KNOWN_FAILURES_PATH.write_text("\n".join([*header, *kept]) + "\n", encoding="utf-8")
    print(f"validate : {len(known) - len(kept)} test(s) repare(s) retire(s), {len(kept)} restant(s)")
    return 0
# --------------------------------------------------------------------------- orchestration
def format_duration(seconds: float) -> str:
    return f"{seconds:.1f}s"
def print_summary(results: list[tuple[str, bool, float]]) -> None:
    print("\nResume :")
    for name, ok, duration in results:
        print(f"  {'OK  ' if ok else 'FAIL'}  {name}  ({format_duration(duration)})")
def should_skip_heavy_steps(args: list[str]) -> bool:
    """Pre-push : rien a tester si aucun fichier concerne n'a change depuis la base."""
    if "--fast" in args or "--range" not in args:
        return False
    _, range_ref = check_protected.parse_args(args)
    base = check_protected.try_git("merge-base", range_ref, "HEAD") if range_ref else check_protected.detect_base()
    if not base:
        return False
    changed = check_protected.lines(check_protected.try_git("diff", "--name-only", f"{base}...HEAD"))
    return not requires_full_run([file.replace("\\", "/") for file in changed])
def run_steps(steps: list[Step]) -> int:
    results: list[tuple[str, bool, float]] = []
    for step in steps:
        print(f"> {step.name} ... ", end="", flush=True)
        started = time.monotonic()
        ok, output = step.run()
        duration = time.monotonic() - started
        results.append((step.name, ok, duration))
        print(f"OK ({format_duration(duration)})" if ok else "ECHEC", flush=True)
        if output.strip() and (not ok or any(marker in output for marker in INFO_MARKERS)):
            tail = "\n".join(output.strip().splitlines()[-FAILURE_TAIL_LINES:])
            print(f"\n--- {step.name} : {FAILURE_TAIL_LINES} dernieres lignes ---\n{tail}\n", file=sys.stdout if ok else sys.stderr)
        if not ok:
            print_summary(results)
            return 1
    print_summary(results)
    return 0
def main(argv: list[str]) -> int:
    if "--write-baseline" in argv:
        return write_baseline()
    if "--update-known-failures" in argv:
        return update_known_failures()
    mode = "fast" if "--fast" in argv else "full"
    args = [*argv] if "--fast" in argv or "--full" in argv else [*argv, "--full"]
    started = time.monotonic()
    print(f"validate : mode {mode}")
    files = changed_files(args)
    skip_heavy = should_skip_heavy_steps(args)
    code = run_steps(build_steps(args, files, skip_heavy))
    if code == 0:
        print(f"\nvalidate {mode} : OK en {format_duration(time.monotonic() - started)}")
    return code
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

