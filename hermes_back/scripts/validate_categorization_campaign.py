"""Local synchronous Rules > Q1 validation; never use application routes or actions."""
from __future__ import annotations
import argparse
import ast
import ctypes
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
import pandas as pd
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
history = import_module("scripts.validation_history")
report = import_module("scripts.validation_report")
IDENTITY = ["Key", history.SOURCE_ROW]
FORBIDDEN = re.compile(r"definitive|recategorization|stats|_q1", re.IGNORECASE)
CORRECTIONS = re.compile(r"^(?:Submacro|Macro)_Category.*(?:Manual|Accounting|Equivalent)", re.IGNORECASE)
SEMANTICS = "compiled-assignments-v1; rules1 > rules2 > Q1 > AI(disabled) > preexisting-pair-fallback; reevaluation"
EVIDENCE_POLICY = (
    "Embedded OD *_Q1, all comparable context before FDI filtering; no definitive or Manual/Accounting/Equivalent candidates. "
    "CCC is human, not AI. Final resolved_by origins are preserved. Computed/workflow dimension origins use final origins only "
    "when not PREEXISTING; before-fallback provenance is not exposed for overwritten origins: non-Missing values are "
    "UNOBSERVED_BEFORE_FALLBACK, Missing values are NONE. workflow_source is row-level evidence (RULE/Q1 when available), "
    "not proof of a dimension origin. Fallback counts apply only to final; final_pair_fallback counts distinct rows. "
    "Stage order is checked in the aggregate summary only; per-line priority and stage snapshots are not verified."
)
class CampaignError(ValueError):
    """Invalid campaign contract, without business values in the error message."""
def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
def write_json(path: Path, value: object) -> None:
    with path.open("xb") as stream:
        stream.write(json_bytes(value))
def read_champion_options(path: Path, expected: str) -> dict:
    history.verify_source(path, expected)
    pointer = path.parent / "CHAMPION"
    version = pointer.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"v\d+", version) or path.name != version + ".json":
        raise CampaignError("Explicit champion JSON disagrees with CHAMPION pointer")
    document = json.loads(path.read_text(encoding="utf-8"))
    transformation = document["data_transformation"]
    if transformation["transform_ref"] != "manual_entries_categorization.apply_rules@v1":
        raise CampaignError("Unsupported champion transform_ref")
    allowed = {"location_apac_entities", "default_category", "enable_ai_submacro_completion", "ai_confidence_threshold", "ai_batch_size"}
    params = transformation["params"]
    options = {key: value for key, value in params.items() if key in allowed}
    key_columns = params.get("q1_key_columns", ["AlternativeKey"])
    if not isinstance(key_columns, list) or not key_columns or any(not isinstance(key, str) or not key.strip() for key in key_columns):
        raise CampaignError("Invalid champion Q1 key columns")
    if options.get("default_category", "Missing") != "Missing":
        raise CampaignError("Compiled mapping requires Missing default category")
    options.update(default_category="Missing", q1_key_columns=key_columns, reevaluate_preexisting=True, enable_ai_fallback=False)
    history.verify_source(path, expected)
    return {"version": version, "pointer_sha256": sha256(pointer), "transform_ref": transformation["transform_ref"], "options": options}
def compiled_references(compiled: dict) -> list[str]:
    """Inspect every AST and legacy condition, including category guard references."""
    references = {item["column"] for item in compiled["criteria_columns"]}
    pending = list(compiled["rules"])
    while pending:
        node = pending.pop()
        if "column" in node:
            references.add(node["column"])
        if node.get("type") == "column":
            references.add(node["value"])
        for value in node.values():
            if isinstance(value, dict):
                pending.append(value)
            elif isinstance(value, list):
                pending.extend(item for item in value if isinstance(item, dict))
    if any(FORBIDDEN.search(column) or CORRECTIONS.search(column) for column in references):
        raise CampaignError("Reference leakage in compiled criteria or AST")
    return sorted(references)
def compile_rules(path: Path, expected: str) -> dict:
    from app.main_pipeline_control.step2_data_transformation.transform import categorization_mapping_compiler as compiler
    history.verify_source(path, expected)
    frame = pd.read_excel(path, sheet_name="Mapping_Categorization_Formula", dtype=str, keep_default_na=False)
    if len(frame) != 112:
        raise CampaignError("Frozen mapping must have exactly 112 rows")
    if frame.astype(str).map(lambda value: bool(FORBIDDEN.search(value))).any().any():
        raise CampaignError("Reference leakage in mapping cells")
    try:
        compiled = compiler.compile_mapping(frame, strict=True)
    except (ValueError, KeyError) as error:
        raise CampaignError("Strict mapping compilation failed; no inline fallback") from error
    if compiled["diagnostics"] or len(compiled["rules"]) != 112:
        raise CampaignError("Strict mapping did not produce exactly 112 rules")
    compiled_references(compiled)
    history.verify_source(path, expected)
    return compiled
def prepare_engine_frame(comparable: pd.DataFrame, required: list[str]) -> tuple[pd.DataFrame, list[str]]:
    removed = [column for column in comparable if "definitive" in column.lower() or CORRECTIONS.search(column)]
    result = comparable.drop(columns=removed).copy(deep=True)
    missing = set(required) - set(result) - {"Macro_Category", "Submacro_Category"}
    if missing or history.MC not in result or any(column not in result for column in IDENTITY):
        raise CampaignError("Required engine criteria, Q1 or identity columns missing")
    return result, removed
@contextmanager
def muted_engine_logging():
    previous = logging.root.manager.disable
    logging.disable(sys.maxsize)
    try:
        yield
    finally:
        logging.disable(previous)
def run_engine(frame: pd.DataFrame, compiled: dict, options: dict) -> tuple[pd.DataFrame, dict]:
    from app.main_pipeline_control.step2_data_transformation.transform.manual_entries_categorization import apply_rules
    fingerprint = hashlib.sha256(pd.util.hash_pandas_object(frame, index=True).values.tobytes()).hexdigest()
    with muted_engine_logging():
        result, stats = apply_rules({"synthese_od": frame}, categorization_rules=compiled["rules"], **options)
    after = hashlib.sha256(pd.util.hash_pandas_object(frame, index=True).values.tobytes()).hexdigest()
    if after != fingerprint:
        raise CampaignError("Engine mutated its input")
    summary = stats["campaign_summary"]
    if [step["id"] for step in summary["steps"]] != ["rules_pass1", "rules_pass2", "q1", "ai", "preexisting"]:
        raise CampaignError("Unexpected engine summary stage order")
    if not all(check["ok"] for check in summary["checks"]):
        raise CampaignError("Engine aggregate reconciliation failed")
    if result.ai_solicited.any() or summary["ai"]["enabled"]:
        raise CampaignError("AI was solicited in a no-AI campaign")
    if stats["total_rows"] != len(frame) or stats["fdi_rows"] != len(result) or stats["blank_rows"] != 0:
        raise CampaignError("Engine volumetry mismatch")
    return result, stats
def compare_results(comparable: pd.DataFrame, result: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, pd.DataFrame]]:
    reference = comparable.loc[comparable.Department.str.strip().eq("FDI"), [*IDENTITY, history.MC, history.SMC, *history.DEFINITIVE]]
    if not result.columns.is_unique or any(column not in result for column in IDENTITY):
        raise CampaignError("Engine output identity missing")
    if reference.Key.duplicated().any() or result.Key.duplicated().any() or reference[history.SOURCE_ROW].duplicated().any():
        raise CampaignError("Duplicate business or source-row identity")
    output_columns = [column for column in result if column not in reference or column in IDENTITY]
    try:
        joined = reference.merge(result[output_columns], on=IDENTITY, how="outer", validate="one_to_one", indicator=True)
    except pd.errors.MergeError as error:
        raise CampaignError("Engine join is not one-to-one") from error
    if not joined._merge.eq("both").all():
        raise CampaignError("Engine/reference identity populations differ")
    joined = joined.drop(columns="_merge")
    joined["final_pair_fallback"] = joined.categorization_source.eq("PREEXISTING")
    aggregates, confusion = [], {}
    for phase, prefix in (("final", ""), ("computed", "computed_"), ("workflow", "workflow_")):
        for dimension, category, definitive, historical in (
            ("macro", "macro_category", history.DEFINITIVE[0], history.MC),
            ("submacro", "submacro_category", history.DEFINITIVE[1], history.SMC),
        ):
            actual = joined[prefix + category].fillna("").astype(str).str.strip()
            missing = actual.str.lower().isin(history.SENTINELS)
            joined[f"{phase}_{dimension}_agreement"] = actual.eq(joined[definitive].str.strip()) & ~missing
            joined[f"{phase}_{dimension}_missing"] = missing
            origin = joined[f"{dimension}_resolved_by"].astype(str)
            fallback = origin.eq("PREEXISTING")
            origin_column = f"{phase}_{dimension}_origin"
            joined[origin_column] = (
                origin if phase == "final" else origin.mask(fallback, "UNOBSERVED_BEFORE_FALLBACK").mask(missing, "NONE")
            )
            joined[f"{phase}_{dimension}_fallback"] = fallback if phase == "final" else False
            if phase == "final":
                joined[f"{dimension}_fallback"] = fallback
                computed = joined[f"computed_{category}"].fillna("").astype(str).str.strip()
                joined[f"{dimension}_fallback_changed_value"] = fallback & actual.ne(computed)
            confusion[f"{phase}_{dimension}"] = pd.crosstab(joined[definitive], actual, dropna=False)
            for group_name, groups in (
                ("all", [("all", joined)]),
                ("historic", joined.groupby(historical, sort=True)),
                ("origin", joined.groupby(origin_column, sort=True)),
                ("historic_origin", joined.groupby([historical, origin_column], sort=True)),
            ):
                for group, subset in groups:
                    aggregates.append(
                        {
                            "phase": phase,
                            "dimension": dimension,
                            "stratum": group_name,
                            "group": json.dumps(group, ensure_ascii=True),
                            "total": len(subset),
                            "agreement": int(subset[f"{phase}_{dimension}_agreement"].sum()),
                            "missing": int(subset[f"{phase}_{dimension}_missing"].sum()),
                            "conflict": int(subset[f"{dimension}_conflict"].sum()),
                            "fallback": int(subset[f"{phase}_{dimension}_fallback"].sum()),
                        }
                    )
        joined[f"{phase}_pair_agreement"] = joined[f"{phase}_macro_agreement"] & joined[f"{phase}_submacro_agreement"]
        joined[f"{phase}_pair_missing"] = joined[f"{phase}_macro_missing"] | joined[f"{phase}_submacro_missing"]
        pair_origins = [f"{phase}_macro_origin", f"{phase}_submacro_origin"]
        joined[f"{phase}_pair_origin"] = joined[pair_origins].apply(lambda row: json.dumps(row.tolist()), axis=1)
        pair_reference = joined[list(history.DEFINITIVE)].apply(lambda row: json.dumps(row.tolist()), axis=1)
        pair_actual = joined[[prefix + "macro_category", prefix + "submacro_category"]].apply(lambda row: json.dumps(row.tolist()), axis=1)
        confusion[f"{phase}_pair"] = pd.crosstab(pair_reference, pair_actual, dropna=False)
        for group_name, groups in (
            ("all", [("all", joined)]),
            ("historic", joined.groupby([history.MC, history.SMC], sort=True)),
            ("origin", joined.groupby(pair_origins, sort=True)),
            ("historic_origin", joined.groupby([history.MC, history.SMC, *pair_origins], sort=True)),
        ):
            for group, subset in groups:
                aggregates.append(
                    {
                        "phase": phase,
                        "dimension": "pair",
                        "stratum": group_name,
                        "group": json.dumps(group),
                        "total": len(subset),
                        "agreement": int(subset[f"{phase}_pair_agreement"].sum()),
                        "missing": int(subset[f"{phase}_pair_missing"].sum()),
                        "conflict": int(subset.rule_conflict.sum()),
                        "fallback": int(subset.final_pair_fallback.sum()) if phase == "final" else 0,
                    }
                )
    metrics = pd.DataFrame(aggregates)
    metrics["divergence"] = metrics.total - metrics.agreement
    for (phase, dimension, stratum), group in metrics.groupby(["phase", "dimension", "stratum"]):
        if group.total.sum() != len(joined) or (group.agreement + group.divergence).sum() != len(joined):
            raise CampaignError("Comparison strata do not reconcile")
    if any(int(matrix.to_numpy().sum()) != len(joined) for matrix in confusion.values()):
        raise CampaignError("Confusion matrix population mismatch")
    return joined, metrics, confusion
def git_output(*arguments: str) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *arguments], text=True, encoding="utf-8").strip()
def verify_private_parent(parent: Path) -> None:
    if os.name == "nt":
        escaped = str(parent).replace("'", "''")
        command = f"$ErrorActionPreference='Stop'; $a=Get-Acl -LiteralPath '{escaped}'; $u=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
        command += "@{user=$u; owner=$a.Owner; access=@($a.Access|ForEach-Object {@{sid=$_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value; type=[string]$_.AccessControlType}})}|ConvertTo-Json -Depth 4"
        acl = json.loads(subprocess.check_output(["powershell", "-NoProfile", "-Command", command], text=True, stderr=subprocess.PIPE))
        allowed = {acl["user"], "S-1-5-18", "S-1-5-32-544"}
        if any(item["type"] == "Allow" and item["sid"] not in allowed for item in acl["access"]):
            raise CampaignError("Sensitive output parent grants access to other principals")
    elif parent.stat().st_mode & 0o077:
        raise CampaignError("Sensitive output parent must be private")
    if not os.access(parent, os.W_OK | os.X_OK):
        raise CampaignError("Sensitive output parent is not writable")
def create_campaign_directory(campaign: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", campaign):
        raise CampaignError("Invalid campaign directory name")
    parent = ROOT / "untracked"
    if not parent.is_dir() or parent.is_symlink() or parent.resolve() != parent:
        raise CampaignError("Existing local untracked parent required, without path redirection")
    verify_private_parent(parent)
    validation = parent / "validation"
    if validation.exists() and (validation.is_symlink() or validation.resolve() != validation):
        raise CampaignError("Validation parent redirects outside local output")
    validation.mkdir(mode=0o700, exist_ok=True)
    verify_private_parent(validation)
    output = validation / campaign
    relative = output.relative_to(ROOT).as_posix()
    for candidate in (relative + "/report.xlsx", relative + "/compiled_rules.json"):
        if subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", candidate], check=False).returncode != 0:
            raise CampaignError("Sensitive validation artifacts must be git ignored")
    if git_output("ls-files", "--", relative):
        raise CampaignError("Sensitive validation directory contains tracked files")
    output.mkdir(mode=0o700, exist_ok=False)
    verify_private_parent(output)
    return output
def source_constant(path: Path, name: str) -> str:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == name for target in node.targets):
            value = ast.literal_eval(node.value)
            if isinstance(value, str) and value:
                return value
    raise CampaignError(f"Missing literal source declaration: {name}")
def engine_source_version(path: Path) -> str:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if not isinstance(node, ast.FunctionDef) or node.name != "apply_rules":
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Name) or decorator.func.id != "register":
                continue
            reference = ast.literal_eval(decorator.args[0])
            version = next(ast.literal_eval(item.value) for item in decorator.keywords if item.arg == "version")
            if isinstance(reference, str) and isinstance(version, str):
                return f"{reference}@{version}"
    raise CampaignError("Missing engine source registration")
def engine_evidence() -> dict:
    transform = ROOT / "app/main_pipeline_control/step2_data_transformation/transform"
    files = [
        transform / name
        for name in (
            "manual_entries_categorization.py",
            "categorization_mapping_compiler.py",
            "categorization_summary.py",
            "easymorph_expression.py",
            "rule_activity.py",
            "registry.py",
        )
    ]
    files.extend([ROOT / "app/config.py", ROOT / "app/services/execution_manifest.py"])
    evidence = {str(path.relative_to(ROOT)): sha256(path) for path in files}
    # Include uncommitted source semantics, rather than pretending HEAD certifies this engine.
    diff = subprocess.check_output(["git", "-C", str(ROOT), "diff", "HEAD", "--", *evidence])
    return {
        "source_sha256": evidence,
        "git_revision": git_output("rev-parse", "HEAD"),
        "git_engine_diff_sha256": hashlib.sha256(diff).hexdigest(),
        "semantics": SEMANTICS,
        "semantics_revision": source_constant(ROOT / "app/services/execution_manifest.py", "SEMANTICS_REVISION"),
        "engine_version_declaration": engine_source_version(transform / "manual_entries_categorization.py"),
        "dependencies": {name: importlib.metadata.version(name) for name in ("pandas", "openpyxl", "pyxlsb")},
        "python": sys.version,
        "validation_sources": {
            name: sha256(ROOT / "scripts" / name)
            for name in (
                "validate_categorization_campaign.py",
                "validation_report.py",
                "validation_history.py",
            )
        },
    }
def peak_memory_bytes() -> int:
    if os.name != "nt":
        import resource
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024))
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t)
            for name in (
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
            )
        ]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(counters.PeakWorkingSetSize)
def run_campaign(args: argparse.Namespace) -> dict:
    started, cpu = time.perf_counter(), time.process_time()
    sources = {
        name: history.verify_source(getattr(args, name), getattr(args, name + "_sha256")) for name in ("od", "mapping", "stats", "champion")
    }
    champion = read_champion_options(Path(args.champion), args.champion_sha256)
    compiled = compile_rules(Path(args.mapping), args.mapping_sha256)
    source = history.read_od_csv(args.od, args.od_sha256)
    comparable, exclusions = history.prepare_comparable(source)
    reference = history.read_stats_reference(args.stats, args.stats_sha256)
    historical = history.compute_history(comparable, reference)
    plan = history.assert_plan_history(historical, exclusions)
    reconciliation = history.reconcile_history(comparable, reference)
    if not reconciliation.matches.all():
        raise CampaignError("Historical STATS caches do not reconcile")
    required = compiled_references(compiled) + champion["options"]["q1_key_columns"] + ["Macro_Category_Q1", "Submacro_Category_Q1"]
    engine_frame, removed = prepare_engine_frame(comparable, required)
    output = create_campaign_directory(args.campaign)
    write_json(output / "compiled_rules.json", compiled)
    evidence = engine_evidence()
    evidence.update(
        sources=sources,
        champion=champion,
        compiled_rules_sha256=sha256(output / "compiled_rules.json"),
        removed_columns=removed,
        criteria=compiled_references(compiled),
        policy=EVIDENCE_POLICY,
    )
    write_json(output / "sources.json", evidence)
    result, stats = run_engine(engine_frame, compiled, champion["options"])
    joined, metrics, confusion = compare_results(comparable, result)
    if len(joined) != plan["FDI"] or stats["not_fdi_rows"] != plan["Not FDI"]:
        raise CampaignError("Frozen engine population mismatch")
    write_json(output / "engine_summary.json", stats)
    joined.to_csv(output / "comparison.csv", index=False, mode="x")
    metrics.to_csv(output / "metrics.csv", index=False, mode="x")
    for name, matrix in confusion.items():
        matrix.to_csv(output / ("confusion_" + name + ".csv"), mode="x")
    exclusions.to_csv(output / "exclusions.csv", index=False, mode="x")
    reconciliation.to_csv(output / "reconciliation.csv", index=False, mode="x")
    expectations = report.create_report(output / "report.xlsx", evidence, historical, reconciliation, metrics, joined, exclusions)
    write_json(output / "formula_expectations.json", expectations)
    report_status = report.recalculate_report(output / "report.xlsx", expectations)
    for name, record in sources.items():
        history.verify_source(record["path"], record["sha256"])
    current_evidence = engine_evidence()
    if current_evidence != {key: evidence[key] for key in current_evidence}:
        raise CampaignError("Engine or validation sources changed during campaign")
    if sha256(Path(args.champion).parent / "CHAMPION") != champion["pointer_sha256"]:
        raise CampaignError("Champion pointer changed during campaign")
    agreements = metrics.loc[metrics.stratum.eq("all")].to_dict("records")
    summary = {
        "status": "verified" if report_status["status"] == "verified" else "blocked_report_recalculation",
        "output": str(output),
        "plan": plan,
        "historical_matches": int(reconciliation.matches.sum()),
        "agreements": agreements,
        "final_fallback_rows": int(joined.final_pair_fallback.sum()),
        "report": report_status,
        "resources": {
            "wall_seconds": time.perf_counter() - started,
            "cpu_seconds": time.process_time() - cpu,
            "peak_working_set_bytes": peak_memory_bytes(),
        },
        "hashes": {name: record["sha256"] for name, record in sources.items()},
        "artifact_sha256": {path.name: sha256(path) for path in output.iterdir() if path.is_file()},
    }
    write_json(output / "campaign_summary.json", summary)
    return summary
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("od", "mapping", "stats", "champion"):
        parser.add_argument("--" + name, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--campaign", required=True)
    args = parser.parse_args()
    try:
        summary = run_campaign(args)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        # Third-party compiler/engine errors may contain individual business data.
        print(json.dumps({"status": "failed", "error_type": type(error).__name__}))
        return 1
    print(json.dumps(summary, ensure_ascii=True, allow_nan=False))
    return 0 if summary["status"] == "verified" else 2
if __name__ == "__main__":
    raise SystemExit(main())

