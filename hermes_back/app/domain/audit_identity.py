"""Pure audit identities, independent of legacy grouping and matching keys."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

PILOT_BUSINESS_KEY_COLUMNS = ("Entity", "Accounting_Application", "Document_Nb", "Writing_Ledger_Row_Nb")


class AuditIdentityError(ValueError):
    """An identity declaration or component violates its explicit contract."""


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AuditIdentityError(f"{field} requires nonblank text")
    return value


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class BusinessKeyDeclaration:
    """Identifiers are text: trim only, preserving case and leading zeroes.

    Business period is supplied explicitly; neither a grouping Key nor an input
    ordinal can replace a missing component. Column order belongs to the version.
    """

    version: str
    columns: tuple[str, ...] = PILOT_BUSINESS_KEY_COLUMNS
    aliases: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.version, "business key version")
        if not isinstance(self.columns, tuple) or not self.columns:
            raise AuditIdentityError("business key columns require a nonempty tuple")
        for column in self.columns:
            _require_text(column, "business key column")
        if len(set(self.columns)) != len(self.columns) or "periode_metier" in self.columns:
            raise AuditIdentityError("business key columns must be unique and exclude periode_metier")
        if not isinstance(self.aliases, tuple):
            raise AuditIdentityError("business key aliases require a tuple")
        targets = []
        source_names = list(self.columns)
        for target, aliases in self.aliases:
            if target not in self.columns:
                raise AuditIdentityError("business key alias target must be declared")
            _validate_column_names(aliases)
            targets.append(target)
            source_names.extend(aliases)
        if len(set(targets)) != len(targets) or len(set(source_names)) != len(source_names):
            raise AuditIdentityError("business key aliases must be unique")


def _validate_column_names(columns: tuple[str, ...]) -> None:
    if not isinstance(columns, tuple) or not columns or len(set(columns)) != len(columns):
        raise AuditIdentityError("identity source columns require a unique nonempty tuple")
    for name in columns:
        _require_text(name, "identity source column")


@dataclass(frozen=True)
class PeriodDeclaration:
    """v1 accepts Python integers and trimmed ASCII digit strings, never floats.

    All present declared aliases must agree, including null/blank aliases. No
    date, filename, run period or undeclared column is used as a fallback.
    """

    version: str = "closing-year-month@1"
    year_columns: tuple[str, ...] = ("Closing_Year",)
    month_columns: tuple[str, ...] = ("Closing_Month",)

    def __post_init__(self) -> None:
        if self.version != "closing-year-month@1":
            raise AuditIdentityError("unsupported period normalization version")
        _validate_column_names(self.year_columns)
        _validate_column_names(self.month_columns)
        if set(self.year_columns) & set(self.month_columns):
            raise AuditIdentityError("period year and month columns must be distinct")


@dataclass(frozen=True)
class BusinessKey:
    """A nullable key is an explicit absence, never an ordinal-based substitute.

    Equal hashes can represent several occurrences. Ambiguity is a population
    property to resolve during publication/query, not by this per-row operation.
    """

    version: str
    components_json: str
    sha256: str | None
    missing_components: tuple[str, ...]
    unavailable_reasons: tuple[str, ...] = ()


def build_business_key(row: Mapping[str, object], declaration: BusinessKeyDeclaration, *, business_period: str | None) -> BusinessKey:
    """Build typed canonical components without guessing types or lost zeroes.

    Missing/null/blank text makes the key unavailable. Non-text identifiers are
    rejected rather than silently converted; callers must declare normalization
    upstream. Errors deliberately omit financial values.
    """
    components = []
    missing = []
    for name in ("periode_metier", *declaration.columns):
        value = business_period if name == "periode_metier" else row.get(name)
        if value is not None and not isinstance(value, str):
            raise AuditIdentityError(f"business key component {name} requires text or null")
        normalized = value.strip() if isinstance(value, str) else None
        if not normalized:
            normalized = None
            missing.append(name)
        components.append({"name": name, "type": "text", "value": normalized})
    canonical = _canonical_json({"version": declaration.version, "components": components})
    return BusinessKey(declaration.version, canonical, None if missing else _digest(canonical), tuple(missing))


def _period_integer(value: object) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}", value.strip()):
        return int(value.strip())
    return None


def _resolve_aliases(
    row: Mapping[str, object], columns: tuple[str, ...], *, component: str, is_period: bool = False
) -> tuple[str | int | None, tuple[str, ...]]:
    present = [row[name] for name in columns if name in row]
    if not present:
        return None, (f"missing_component:{component}",)
    normalized: list[str | int | None] = []
    reasons = []
    for value in present:
        if value is None or isinstance(value, str) and not value.strip():
            normalized.append(None)
            reasons.append(f"missing_component:{component}")
        elif is_period:
            integer = _period_integer(value)
            normalized.append(integer)
            if integer is None:
                reasons.append(f"invalid_period:{component}")
        elif isinstance(value, str):
            normalized.append(value.strip())
        else:
            normalized.append(None)
            reasons.append(f"invalid_identifier:{component}")
    if len(set(normalized)) > 1:
        reasons.append(f"contradictory_alias:{component}")
    return (None if reasons else normalized[0]), tuple(dict.fromkeys(reasons))


def resolve_business_identity(row: Mapping[str, object], declaration: BusinessKeyDeclaration, period: PeriodDeclaration) -> BusinessKey:
    """Resolve raw observations without mutating legacy data or exposing values.

    Unavailable reasons are versioned provenance within components JSON, not an
    admission/exclusion reason. Original values remain in the source Arrow struct.
    """
    reasons: list[str] = []
    period_parts: dict[str, int | None] = {}
    for name, columns, upper in (("Closing_Year", period.year_columns, 9999), ("Closing_Month", period.month_columns, 12)):
        value, failures = _resolve_aliases(row, columns, component=name, is_period=True)
        reasons.extend(failures)
        integer = value if type(value) is int else None
        if integer is not None and not 1 <= integer <= upper:
            reasons.append(f"invalid_period:{name}")
            integer = None
        period_parts[name] = integer
    year, month = period_parts["Closing_Year"], period_parts["Closing_Month"]
    normalized_period = f"{year:04d}-{month:02d}" if year is not None and month is not None else None
    identifiers = {}
    alias_map = dict(declaration.aliases)
    for name in declaration.columns:
        value, failures = _resolve_aliases(row, (name, *alias_map.get(name, ())), component=name)
        identifiers[name] = value
        reasons.extend(failures)
    key = build_business_key(identifiers, declaration, business_period=normalized_period)
    if not reasons:
        return key
    codes = tuple(dict.fromkeys(reasons))
    provenance = json.loads(key.components_json)
    provenance["unavailable_reasons"] = {"version": "audit-identity-reasons@1", "codes": codes}
    return BusinessKey(key.version, _canonical_json(provenance), None, key.missing_components, codes)


def occurrence_uid(*, capture_id: str, source_name: str, actual_sheet: str | None, record_ordinal: int) -> str:
    """Opaque run-local identity assigned before exclusions (ordinal is 1-based).

    None denotes a format without a sheet, not a guessed worksheet name. Changing
    the capture changes identity; this is not an inter-execution business key.
    """
    _require_text(capture_id, "capture_id")
    _require_text(source_name, "source_name")
    if actual_sheet is not None:
        _require_text(actual_sheet, "actual_sheet")
    if type(record_ordinal) is not int or record_ordinal < 1:
        raise AuditIdentityError("record_ordinal requires a positive integer")
    return _digest(
        _canonical_json(
            {"version": 1, "capture_id": capture_id, "source_name": source_name, "actual_sheet": actual_sheet, "ordinal": record_ordinal}
        )
    )

