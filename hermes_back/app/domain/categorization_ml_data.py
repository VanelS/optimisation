"""Bounded, offline-only import of independently validated categorization examples.

JSON is an array of flat records; CSV has the same named columns (UTF-8, comma).
All META columns below are mandatory. Feature columns must belong to FEATURES;
omitted features are empty. Review status is informational, never evidence.
Attestations are assertions by the importing party, not automatically verified
proof. No historical campaign joins or taxonomy formula evaluation occur here.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 20_000
MAX_TEXT = 2048
FEATURES = (
    "Ledger_Group",
    "Accounting_Entry_Comment",
    "PCI",
    "eMatch_Product",
    "Accounting_Application",
    "Accounting_Event_Code",
    "RDJ_Product_Code",
    "Management_Application",
    "Section",
    "BU3_BU5_ShortName",
    "Mnemo_External_Party_FM",
)
META = (
    "period",
    "entity",
    "document",
    "row_id",
    "source",
    "input_revision",
    "feature_source",
    "inputs_attestation",
    "macro",
    "submacro",
    "label_attestation",
    "validated_by",
    "validation_reference",
    "validated_at",
    "review_revision",
    "taxonomy_revision",
)
OPTIONAL = ("review_status", "residual", "residual_attestation")


class BatchError(ValueError):
    """Inference batch contract violation; a ValueError so existing handlers keep catching it."""

    error_code = "PREDICTION_UNAVAILABLE"


class BatchTooLargeError(BatchError):
    error_code = "BATCH_TOO_LARGE"


class BatchMisalignedError(BatchError):
    error_code = "BATCH_MISALIGNED"


class BatchResultIncompleteError(BatchError):
    error_code = "BATCH_RESULT_INCOMPLETE"


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def read_bounded(path: str | Path, root: str | Path, max_bytes: int = MAX_BYTES) -> bytes:
    """Resolve paths under an explicitly trusted local root; never fetch URLs."""
    base = Path(root).resolve(strict=True)
    target = Path(path)
    if not target.is_absolute():
        target = base / target
    target = target.resolve(strict=True)
    if not target.is_relative_to(base) or not target.is_file():
        raise ValueError("Input path must be a file inside root")
    with target.open("rb") as stream:
        content = stream.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError("Input exceeds byte limit")
    return content


def parse_json(content: bytes, max_bytes: int = MAX_BYTES) -> Any:
    if len(content) > max_bytes:
        raise ValueError("JSON exceeds byte limit")
    try:
        return json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Invalid UTF-8 JSON") from exc


def import_records(path: str | Path, root: str | Path) -> list[dict[str, Any]]:
    content = read_bounded(path, root)
    suffix = Path(path).suffix.lower()
    if suffix == ".json":
        records = parse_json(content)
    elif suffix == ".csv":
        try:
            reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")), strict=True)
            headers = reader.fieldnames or []
            if len(headers) != len(set(headers)) or set(headers) - set(META + OPTIONAL + FEATURES):
                raise ValueError("Duplicate or unknown CSV columns")
            records = []
            for record in reader:
                if None in record or any(value is None for value in record.values()):
                    raise ValueError("CSV row does not match header")
                records.append(record)
                if len(records) > MAX_ROWS:
                    raise ValueError("Too many rows")
        except (UnicodeError, csv.Error) as exc:
            raise ValueError("Invalid UTF-8 CSV") from exc
    else:
        raise ValueError("Only complete JSON/CSV inputs are supported")
    if not isinstance(records, list) or not records or len(records) > MAX_ROWS:
        raise ValueError("Expected a nonempty bounded array of complete records")
    if any(not isinstance(row, dict) for row in records):
        raise ValueError("Every input record must be an object")
    return records


def taxonomy_pairs(taxonomy: dict[str, Any]) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Effective taxonomy contract: revision + macro_submacro_mapping only.

    Empty lists mean a legitimate empty submacro. Dynamic-only macros have no
    learnable couple; mixed macros retain their static couples only.
    """
    if not isinstance(taxonomy, dict) or set(taxonomy) != {"revision", "macro_submacro_mapping"}:
        raise ValueError("Expected effective taxonomy revision and mapping")
    revision = taxonomy["revision"]
    mapping = taxonomy["macro_submacro_mapping"]
    if (
        not isinstance(revision, str)
        or not revision.strip()
        or len(revision) > MAX_TEXT
        or not isinstance(mapping, dict)
        or len(mapping) > 512
    ):
        raise ValueError("Invalid taxonomy")
    pairs = []
    for macro, subs in mapping.items():
        if not isinstance(macro, str) or not macro.strip() or len(macro) > MAX_TEXT:
            raise ValueError("Invalid macro")
        if not isinstance(subs, list) or len(subs) > 512 or any(not isinstance(sub, str) or len(sub) > MAX_TEXT for sub in subs):
            raise ValueError("Invalid submacro list")
        for sub in subs or [""]:
            if not sub.lstrip().lower().startswith("{dynamic:"):
                pairs.append((macro, sub))
    if not pairs or len(pairs) > 512 or len(pairs) != len(set(pairs)):
        raise ValueError("Empty, duplicate or oversized static taxonomy")
    return revision, tuple(sorted(pairs))


@dataclass(frozen=True)
class Example:
    provenance: dict[str, str]
    features: dict[str, str]
    label: tuple[str, str]
    fingerprint: str
    residual: bool | None
    duplicate_provenance: tuple[dict[str, str], ...] = ()

    @property
    def identity(self) -> tuple[str, ...]:
        return tuple(self.provenance[key] for key in ("period", "entity", "document", "row_id"))

    @property
    def document(self) -> tuple[str, ...]:
        return self.identity[:3]


@dataclass(frozen=True)
class Snapshot:
    examples: tuple[Example, ...]
    groups: tuple[str, ...]
    taxonomy: dict[str, Any]
    features: tuple[str, ...]
    excluded: tuple[dict[str, Any], ...]
    duplicates: int
    sha256: str


def prepare_snapshot(records: list[dict[str, Any]], taxonomy: dict[str, Any], features: tuple[str, ...] = FEATURES) -> Snapshot:
    if not records or len(records) > MAX_ROWS:
        raise ValueError("Expected 1..20000 rows")
    if not features or len(set(features)) != len(features) or set(features) - set(FEATURES):
        raise ValueError("Features must be a unique subset of the before-decision allowlist")
    revision, allowed = taxonomy_pairs(taxonomy)
    excluded: list[dict[str, Any]] = []
    candidates: dict[tuple[str, ...], list[Example]] = defaultdict(list)
    for number, raw in enumerate(records):
        if not isinstance(raw, dict) or set(raw) - set(META + OPTIONAL + FEATURES) or set(META) - set(raw):
            raise ValueError(f"Row {number}: incomplete record or unknown column (result fields forbidden)")
        if any(value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT or "\x00" in value) for value in raw.values()):
            raise ValueError(f"Row {number}: cells must be bounded strings or null")
        values = {key: (value if value is not None else "") for key, value in raw.items()}
        if any(not values[key].strip() for key in META if key != "submacro"):
            raise ValueError(f"Row {number}: missing provenance/label")
        period = values["period"]
        if not re.fullmatch(r"\d{4}-\d{2}", period):
            raise ValueError("Period must be YYYY-MM")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", values["validated_at"]):
            raise ValueError("Validation date must be YYYY-MM-DD")
        try:
            period_start = date.fromisoformat(period + "-01")
            validated = date.fromisoformat(values["validated_at"])
        except ValueError as exc:
            raise ValueError("Invalid period/validation date") from exc
        reason = None
        if values["inputs_attestation"] != "captured_before_decision":
            reason = "inputs_not_attested"
        elif values["label_attestation"] != "independent_business_validation":
            reason = "label_not_independently_attested"
        elif values["taxonomy_revision"] != revision:
            reason = "taxonomy_revision_mismatch"
        elif validated < period_start:
            reason = "validation_precedes_input_period"
        label = (values["macro"], values["submacro"])
        if label not in allowed:
            reason = "unknown_or_dynamic_label"
        if reason:
            excluded.append(
                {"row": number, "identity": [values[key] for key in ("period", "entity", "document", "row_id")], "reason": reason}
            )
            continue
        residual: bool | None = None
        if values.get("residual"):
            if values.get("residual_attestation") != "rules_q1_before_label" or values["residual"] not in {"true", "false"}:
                raise ValueError("Residual requires true/false and rules_q1_before_label attestation")
            residual = values["residual"] == "true"
        inputs = {key: values.get(key, "") for key in features}
        # Conservative template fingerprint: group, do not merge economic rows.
        # It is deliberately broader than exact identity; false positives reduce
        # usable data instead of leaking near duplicates into an evaluation.
        fingerprint_inputs = {key: " ".join(value.casefold().split()) for key, value in inputs.items()}
        if "Accounting_Entry_Comment" in fingerprint_inputs:
            fingerprint_inputs["Accounting_Entry_Comment"] = re.sub(r"\d+", "#", fingerprint_inputs["Accounting_Entry_Comment"])
        example = Example(
            {key: values[key] for key in META if key not in {"macro", "submacro"}}, inputs, label, digest(fingerprint_inputs), residual
        )
        candidates[example.identity].append(example)
    unique = []
    duplicates = 0
    for identity, rows in sorted(candidates.items()):
        if len({canonical([row.features, row.label, row.residual]) for row in rows}) != 1:
            excluded.append({"identity": list(identity), "reason": "contradictory_technical_identity", "count": len(rows)})
            continue
        duplicates += len(rows) - 1
        # Only independently attested, identical inputs/labels reach this point.
        # Availability uses the earliest evidence, never a source name ranking.
        ordered = sorted(rows, key=lambda row: (row.provenance["validated_at"], canonical(row.provenance)))
        unique.append(replace(ordered[0], duplicate_provenance=tuple(row.provenance for row in ordered) if len(rows) > 1 else ()))
    labels_by_fingerprint: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for row in unique:
        labels_by_fingerprint[row.fingerprint].add(row.label)
    examples = []
    for row in unique:
        if len(labels_by_fingerprint[row.fingerprint]) > 1:
            excluded.append({"identity": list(row.identity), "reason": "contradictory_template_cluster"})
        else:
            examples.append(row)
    if not examples:
        raise ValueError("No independently validated, noncontradictory examples")
    # Union document components connected by fingerprints, including transitive
    # links: neither document nor template may cross any split boundary.
    parents = list(range(len(examples)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    seen: dict[tuple[str, ...], int] = {}
    for index, row in enumerate(examples):
        for key in (row.document, (row.fingerprint,)):
            if key in seen:
                parents[find(index)] = find(seen[key])
            else:
                seen[key] = index
    members: dict[int, list[tuple[str, ...]]] = defaultdict(list)
    for index, row in enumerate(examples):
        members[find(index)].append(row.identity)
    groups = tuple(digest(sorted(members[find(index)])) for index in range(len(examples)))
    material = {"taxonomy": taxonomy, "features": features, "rows": [row.__dict__ for row in examples], "groups": groups}
    return Snapshot(tuple(examples), groups, json.loads(canonical(taxonomy)), features, tuple(excluded), duplicates, digest(material))


@dataclass(frozen=True)
class Partition:
    development: tuple[int, ...]
    test: tuple[int, ...]
    embargo: tuple[int, ...]
    protocol: str


def assert_no_leakage(snapshot: Snapshot, train: tuple[int, ...], test: tuple[int, ...], temporal: bool = False) -> None:
    if not train or not test or set(train) & set(test):
        raise ValueError("Empty or overlapping partitions")
    if any(index < 0 or index >= len(snapshot.examples) for index in train + test):
        raise ValueError("Invalid partition index")
    for selector in (lambda i: snapshot.groups[i], lambda i: snapshot.examples[i].document, lambda i: snapshot.examples[i].fingerprint):
        if {selector(i) for i in train} & {selector(i) for i in test}:
            raise ValueError("Document/template leakage")
    if temporal and max(snapshot.examples[i].provenance["period"] for i in train) >= min(
        snapshot.examples[i].provenance["period"] for i in test
    ):
        raise ValueError("Temporal leakage")
    if temporal and max(snapshot.examples[i].provenance["validated_at"] for i in train) >= min(
        snapshot.examples[i].provenance["period"] + "-01" for i in test
    ):
        raise ValueError("Future label validation leakage")


def split_snapshot(snapshot: Snapshot, seed: int = 17) -> Partition:
    periods = sorted({row.provenance["period"] for row in snapshot.examples})
    if len(periods) > 1:
        counts = {period: sum(row.provenance["period"] == period for row in snapshot.examples) for period in periods}
        cutoff = min(periods[1:], key=lambda period: abs(sum(counts[p] for p in periods if p < period) / len(snapshot.examples) - 0.7))
        sides: dict[str, set[bool]] = defaultdict(set)
        for row, group in zip(snapshot.examples, snapshot.groups, strict=True):
            sides[group].add(row.provenance["period"] < cutoff)
        crossing = {group for group, values in sides.items() if len(values) > 1}
        unavailable = {
            i
            for i, row in enumerate(snapshot.examples)
            if row.provenance["period"] < cutoff and row.provenance["validated_at"] >= cutoff + "-01"
        }
        dev = tuple(
            i
            for i, row in enumerate(snapshot.examples)
            if row.provenance["period"] < cutoff and snapshot.groups[i] not in crossing and i not in unavailable
        )
        test = tuple(
            i for i, row in enumerate(snapshot.examples) if row.provenance["period"] >= cutoff and snapshot.groups[i] not in crossing
        )
        embargo = tuple(i for i, group in enumerate(snapshot.groups) if group in crossing or i in unavailable)
        protocol = "temporal_with_template_embargo"
    else:
        groups = sorted(set(snapshot.groups), key=lambda group: digest([seed, group]))
        if len(groups) < 2:
            raise ValueError("At least two independent document/template groups required")
        test_groups = set(groups[: max(1, min(len(groups) - 1, round(len(groups) * 0.3)))])
        dev = tuple(i for i, group in enumerate(snapshot.groups) if group not in test_groups)
        test = tuple(i for i, group in enumerate(snapshot.groups) if group in test_groups)
        embargo = ()
        protocol = "deterministic_group_70_30_single_period"
    assert_no_leakage(snapshot, dev, test, temporal=len(periods) > 1)
    return Partition(dev, test, embargo, protocol)

