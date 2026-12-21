"""Import of the categorization mapping file into the application's rules (rules page, not at each run).

The file is compiled exactly as a run on the mapping compiles it (`read_mapping_source` then `compile_mapping`,
strict), so the imported rules are the ones a mapping run would have applied. The result becomes a new control
version whose rules are inline; runs then use the champion's rules without any mapping file.

A rule of the file is recognised by its content (`rule_fingerprint`: its two formulas), not by its row: a row
inserted in the mapping is one addition, and every other rule keeps its number and its status. A workbook exported
from the rules page (`categorization_rules_export`) also carries a `Rule_ID` and an `Active` column: the number says
which rule a retouched row replaces, the status is read back. The file either replaces the rules of the champion or
is merged into them (`plan_import`).
"""

from __future__ import annotations

import copy
import json
import math
import zipfile
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from app.main_pipeline_control.models.control_params import SourceParams
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    TranspilationError,
    compile_mapping,
)
from app.services.categorization_rules_export import ACTIVE_COLUMN, FORMAT, INFO_SHEET, RULE_ID_COLUMN, rule_fingerprint
from app.services.execution_manifest import manifest_digest, read_mapping_source, validate_inline_rules

DEFAULT_SHEET = "Mapping_Categorization_Formula"
_DIAGNOSTIC_KEYS = ("sheet", "row", "cell", "formula_type", "kind", "position", "message")
#: `replace`: the file's rules become the rules. `merge`: they are added to the champion's or update them.
MODES = ("replace", "merge")
_TRUE = ("oui", "yes", "true", "vrai", "1")
_FALSE = ("non", "no", "false", "faux", "0")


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


def read_export_info(path: Path) -> dict[str, Any] | None:
    """What a workbook exported from the rules page says about itself (version it comes from…); None for any other file."""
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return None
    try:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, InvalidFileException):
        return None  # unreadable: the mapping reader reports it
    try:
        if INFO_SHEET not in book.sheetnames:
            return None
        info: dict[str, Any] = {}
        for row in book[INFO_SHEET].iter_rows(max_col=2, values_only=True):
            if len(row) == 2 and isinstance(row[0], str) and row[1] is not None:
                info[row[0]] = row[1]
    finally:
        book.close()
    return info if info.get("format") == FORMAT else None


def _blank(value: Any) -> bool:
    return (
        value is None
        or value is pd.NA
        or (isinstance(value, float) and math.isnan(value))
        or (isinstance(value, str) and not value.strip())
    )


def _rule_number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        value = int(value.strip())
    return value if isinstance(value, int) and value >= 1 else None


def _rule_status(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    text = text.strip().lower()
    return True if text in _TRUE else False if text in _FALSE else None


def _row_hints(frame: pd.DataFrame, sheet: str, rule_rows: set[int]) -> tuple[dict[int, int] | None, dict[int, bool] | None]:
    """`Rule_ID` and `Active` of each rule row, by row number; None for a column the file does not have.

    One wrong cell and nothing is returned: its cell is named, as for a formula that does not compile.
    """
    columns = list(frame.columns)
    for name in (RULE_ID_COLUMN, ACTIVE_COLUMN):
        if columns.count(name) > 1:
            raise MappingImportError(f"La colonne {name} apparaît plusieurs fois dans le fichier.")
    if RULE_ID_COLUMN not in columns and ACTIVE_COLUMN not in columns:
        return None, None
    rows = list(frame.iloc[:, columns.index("_source_row")]) if "_source_row" in columns else list(range(2, len(frame) + 2))
    diagnostics: list[dict[str, Any]] = []

    def wrong(name: str, row: int, message: str) -> None:
        cell = f"{get_column_letter(columns.index(name) + 1)}{row}"
        diagnostics.append({"sheet": sheet, "row": row, "cell": cell, "kind": "value", "message": message})

    numbers: dict[int, int] | None = None
    if RULE_ID_COLUMN in columns:
        numbers = {}
        holders: dict[int, int] = {}
        for row, value in zip(rows, frame.iloc[:, columns.index(RULE_ID_COLUMN)], strict=True):
            if row not in rule_rows or _blank(value):
                continue
            number = _rule_number(value)
            if number is None:
                wrong(
                    RULE_ID_COLUMN, row, f"{RULE_ID_COLUMN} : un entier positif est attendu, ou une cellule vide pour une nouvelle règle."
                )
            elif number in holders:
                wrong(RULE_ID_COLUMN, row, f"{RULE_ID_COLUMN} : le numéro {number} est déjà celui de la ligne {holders[number]}.")
            else:
                holders[number] = row
                numbers[row] = number
    statuses: dict[int, bool] | None = None
    if ACTIVE_COLUMN in columns:
        statuses = {}
        for row, value in zip(rows, frame.iloc[:, columns.index(ACTIVE_COLUMN)], strict=True):
            if row not in rule_rows or _blank(value):
                continue
            status = _rule_status(value)
            if status is None:
                wrong(ACTIVE_COLUMN, row, f"{ACTIVE_COLUMN} : Oui ou Non est attendu.")
            else:
                statuses[row] = status
    if diagnostics:
        raise MappingImportError(f"{len(diagnostics)} cellule(s) de numéro ou de statut illisible(s).", diagnostics)
    return numbers, statuses


def rules_digest(rules: list[dict[str, Any]]) -> str:
    """Fingerprint of a rule list, so the saved rules are the ones the user saw in the preview."""
    return manifest_digest(json.loads(json.dumps(rules, ensure_ascii=False, allow_nan=False)))


def compile_mapping_file(path: Path, source: SourceParams) -> dict[str, Any]:
    """Rules of a mapping file, compiled strictly: one bad formula and nothing is returned.

    `numbers` and `statuses` give, by rule row, the `Rule_ID` and `Active` cells of a file that has those columns
    (None otherwise): hints for `plan_import`, never part of the compiled rules.
    """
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
    numbers, statuses = _row_hints(frame, source.sheet or DEFAULT_SHEET, {rule["rule_id"] for rule in rules})
    return {
        "rules": rules,
        "numbers": numbers,
        "statuses": statuses,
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


def plan_import(
    current: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    *,
    numbers: dict[int, int] | None = None,
    statuses: dict[int, bool] | None = None,
    mode: str = "replace",
) -> dict[str, Any]:
    """Rules after the import of `rules` (compiled from a file, `rule_id` = row) over `current`, and the difference.

    1. A rule of the file whose content is a rule of the application is that rule: it keeps its number, and its
       status unless the file gives one (`statuses`). Its row does not matter.
    2. Any other rule of the file whose number (`numbers`, the `Rule_ID` column) names a rule of the application
       not recognised in step 1 replaces it: same number, new content.
    3. The rest is new. A new rule keeps the number the file gives it (its `Rule_ID`, or its row when the file has
       no such column) unless the application already uses that number; it then takes the next free one.

    `replace` keeps the rules of the file, in the order of the file: the application's other rules are removed.
    `merge` keeps every rule of the application in place and adds the new ones at the end.
    """
    if mode not in MODES:
        raise ValueError(f"mode d'import inconnu : {mode!r} (attendu : {', '.join(MODES)})")
    by_number = {rule["rule_id"]: rule for rule in current}
    available: dict[str, list[dict[str, Any]]] = {}
    for rule in current:
        available.setdefault(rule_fingerprint(rule), []).append(rule)
    #: By row of the file: the rule after import, and the rule of the application it takes the place of.
    outcome: dict[int, tuple[dict[str, Any], dict[str, Any] | None]] = {}
    claimed: set[int] = set()
    pending: list[dict[str, Any]] = []
    for rule in rules:
        row = rule["rule_id"]
        candidates = available.get(rule_fingerprint(rule), [])
        if not candidates:
            pending.append(rule)
            continue
        number = (numbers or {}).get(row)
        match = next((candidate for candidate in candidates if candidate["rule_id"] == number), candidates[0])
        candidates.remove(match)
        claimed.add(match["rule_id"])
        after = copy.deepcopy(match)
        status = (statuses or {}).get(row)
        if status is not None and status != match.get("enabled", True):
            after["enabled"] = status
        outcome[row] = (after, match)
    taken = set(by_number)
    #: New rules whose number is already used, or that came without one: numbered last, after the wished numbers.
    unnumbered: list[dict[str, Any]] = []
    for rule in pending:
        row = rule["rule_id"]
        number, status = (numbers or {}).get(row), (statuses or {}).get(row)
        after = copy.deepcopy(rule)
        before = by_number.get(number) if number is not None and number not in claimed else None
        if before is not None:
            claimed.add(before["rule_id"])
            after["rule_id"] = before["rule_id"]
            enabled = before.get("enabled", True) if status is None else status
            if not enabled or "enabled" in before:
                after["enabled"] = enabled
            outcome[row] = (after, before)
            continue
        if status is False:
            after["enabled"] = False
        preferred = number if number is not None else row if numbers is None else None
        if preferred is None or preferred in taken:
            unnumbered.append(after)
        else:
            taken.add(preferred)
            after["rule_id"] = preferred
        outcome[row] = (after, None)
    for after in unnumbered:
        after["rule_id"] = max(taken, default=0) + 1
        taken.add(after["rule_id"])

    in_file = [outcome[rule["rule_id"]] for rule in rules]
    added = sorted(after["rule_id"] for after, before in in_file if before is None)
    changed = sorted(after["rule_id"] for after, before in in_file if before is not None and _comparable(after) != _comparable(before))
    left = [rule for rule in current if rule["rule_id"] not in claimed]
    if mode == "merge":
        replaced = {before["rule_id"]: after for after, before in in_file if before is not None}
        result = [replaced.get(rule["rule_id"]) or copy.deepcopy(rule) for rule in current]
        result += [after for after, before in in_file if before is None]
    else:
        result = [after for after, _ in in_file]
    removed = [] if mode == "merge" else sorted(rule["rule_id"] for rule in left)
    after_by_number = {after["rule_id"]: after for after, _ in in_file}
    details: list[dict[str, Any]] = [
        {"rule_id": rule_id, "kind": "changed", "before": _summary(by_number[rule_id]), "after": _summary(after_by_number[rule_id])}
        for rule_id in changed
    ]
    details += [{"rule_id": rule_id, "kind": "added", "before": None, "after": _summary(after_by_number[rule_id])} for rule_id in added]
    details += [{"rule_id": rule_id, "kind": "removed", "before": _summary(by_number[rule_id]), "after": None} for rule_id in removed]
    return {
        "rules": result,
        "diff": {
            "added": added,
            "changed": changed,
            "removed": removed,
            "unchanged": len(in_file) - len(added) - len(changed),
            "kept": len(left) if mode == "merge" else 0,
            "details": details,
        },
    }


def diff_rules(current: list[dict[str, Any]], proposed: list[dict[str, Any]]) -> dict[str, Any]:
    """Difference when `proposed` (rules of a file, `rule_id` = row) replaces `current`: rules are recognised by
    their content, not by their row (`plan_import`). Added, changed, removed, and how many stay identical."""
    return plan_import(current, proposed)["diff"]


def imported_definition(champion: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
    """The champion document with the imported rules inline; every other block is kept as it is."""
    document = copy.deepcopy(champion)
    params = document.setdefault("data_transformation", {}).setdefault("params", {})
    params["categorization_rules"] = copy.deepcopy(rules)
    params["rules_source"] = "inline"
    params.pop("rules_path", None)
    return document
