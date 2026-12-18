"""Import of the categorization mapping file into the application's rules (rules page, not at each run).

The file is compiled exactly as a run on the mapping compiles it (`read_mapping_source` then `compile_mapping`,
strict), so the imported rules are the ones a mapping run would have applied. The result becomes a new control
version whose rules are inline; runs then use the champion's rules without any mapping file.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from app.main_pipeline_control.models.control_params import SourceParams
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    TranspilationError,
    compile_mapping,
)
from app.services.execution_manifest import manifest_digest, read_mapping_source, validate_inline_rules

DEFAULT_SHEET = "Mapping_Categorization_Formula"
_DIAGNOSTIC_KEYS = ("sheet", "row", "cell", "formula_type", "kind", "position", "message")


class MappingImportError(ValueError):
    """The file cannot become rules; `diagnostics` names the cells when the formulas are at fault."""

    def __init__(self, message: str, diagnostics: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics or []


def default_mapping_source(path: Path) -> SourceParams:
    """How to read the file when the champion no longer declares the mapping source."""
    if path.suffix.lower() == ".csv":
        return SourceParams.model_validate({"mode": "csv", "separator": ";"})
    return SourceParams.model_validate(
        {"mode": "xlsx", "sheet": DEFAULT_SHEET, "instruction": "Feuille de mapping entière, formules lues comme du texte."}
    )


def rules_digest(rules: list[dict[str, Any]]) -> str:
    """Fingerprint of a rule list, so the saved rules are the ones the user saw in the preview."""
    return manifest_digest(json.loads(json.dumps(rules, ensure_ascii=False, allow_nan=False)))


def compile_mapping_file(path: Path, source: SourceParams) -> dict[str, Any]:
    """Rules of a mapping file, compiled strictly: one bad formula and nothing is returned."""
    try:
        frame = read_mapping_source(source, path)
    except KeyError as error:
        raise MappingImportError(f"Feuille {source.sheet!r} absente du fichier.") from error
    except (OSError, ValueError) as error:
        raise MappingImportError(f"Fichier de mapping illisible : {error}") from error
    try:
        compiled = compile_mapping(frame, sheet_name=source.sheet or DEFAULT_SHEET, strict=True)
    except TranspilationError as error:
        diagnostics = [{key: item[key] for key in _DIAGNOSTIC_KEYS if key in item} for item in error.diagnostics]
        raise MappingImportError(f"{len(diagnostics)} formule(s) du mapping ne se compilent pas.", diagnostics) from error
    except ValueError as error:
        raise MappingImportError(str(error)) from error
    rules = compiled["rules"]
    validate_inline_rules(rules)
    return {
        "rules": rules,
        "rules_digest": rules_digest(rules),
        "macro_categories": compiled["macro_categories"],
        "macro_submacro_mapping": compiled["macro_submacro_mapping"],
        "criteria_columns": compiled["criteria_columns"],
    }


def _comparable(rule: dict[str, Any]) -> str:
    return json.dumps(rule, sort_keys=True, ensure_ascii=False)


def _summary(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "macro_category": rule.get("macro_category"),
        "submacro_category": rule.get("submacro_category"),
        "enabled": rule.get("enabled", True),
    }


def diff_rules(current: list[dict[str, Any]], proposed: list[dict[str, Any]]) -> dict[str, Any]:
    """Difference by rule_id (the mapping row): added, changed, removed, and how many stay identical."""
    before = {rule["rule_id"]: rule for rule in current}
    after = {rule["rule_id"]: rule for rule in proposed}
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    common = sorted(set(before) & set(after))
    changed = [rule_id for rule_id in common if _comparable(before[rule_id]) != _comparable(after[rule_id])]
    details: list[dict[str, Any]] = [
        {"rule_id": rule_id, "kind": "changed", "before": _summary(before[rule_id]), "after": _summary(after[rule_id])}
        for rule_id in changed
    ]
    details += [{"rule_id": rule_id, "kind": "added", "before": None, "after": _summary(after[rule_id])} for rule_id in added]
    details += [{"rule_id": rule_id, "kind": "removed", "before": _summary(before[rule_id]), "after": None} for rule_id in removed]
    return {
        "added": added,
        "changed": changed,
        "removed": removed,
        "unchanged": len(common) - len(changed),
        "details": details,
    }


def imported_definition(champion: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
    """The champion document with the imported rules inline; every other block is kept as it is."""
    document = copy.deepcopy(champion)
    params = document.setdefault("data_transformation", {}).setdefault("params", {})
    params["categorization_rules"] = copy.deepcopy(rules)
    params["rules_source"] = "inline"
    params.pop("rules_path", None)
    return document
