"""Independent audit configuration, disabled by default with explicit budgets.

Operations must validate the target environment before enabling the exact pilot.
HERMES_AUDIT_RESOURCE_LIMITS is a JSON object containing every budget field.
query_timeout_seconds currently bounds the whole publication DuckDB session;
the measured 16,000-row/100-rule scenario needs more than 300 seconds.
"""
import json
import os
from dataclasses import asdict, dataclass
from typing import Literal, cast
from app import config
from app.domain.audit_identity import BusinessKeyDeclaration, PeriodDeclaration
from app.main_pipeline_control.step1_data_ingestion.column_aliases import COLUMN_ALIASES_FR_TO_EN
PILOT_ALLOWLIST = ("manual_entries_categorization@v001",)
QUALIFIED_ALLOWLIST = (*PILOT_ALLOWLIST, "manual_entries_categorization@v004")
ADAPTER_VERSION = "categorization-ingestion@2"
def audit_capture_eligible(control_id: str, control_version: str, allowlist: tuple[str, ...] = QUALIFIED_ALLOWLIST) -> bool:
    """Exact qualified identities only; a frozen legacy list cannot acquire v004."""
    return f"{control_id}@{control_version}" in allowlist and f"{control_id}@{control_version}" in QUALIFIED_ALLOWLIST
class AuditSettingsError(ValueError):
    """Audit activation or declaration is unsafe; never silently disable it."""
@dataclass(frozen=True)
class AuditResourceLimits:
    """Measured limits to be supplied by operations, not selected by Lot1."""
    batch_rows: int
    batch_bytes: int
    resource_bytes: int
    staging_bytes: int
    duckdb_memory_bytes: int
    duckdb_temp_bytes: int
    duckdb_threads: int
    query_timeout_seconds: int
    page_rows: int
    response_bytes: int
    concurrent_runs: int
    def __post_init__(self) -> None:
        if any(type(value) is not int or value <= 0 for value in asdict(self).values()):
            raise AuditSettingsError("audit resource limits require explicit positive integers")
@dataclass(frozen=True)
class AuditSettings:
    enabled: bool = False
    allowlist: tuple[str, ...] = QUALIFIED_ALLOWLIST
    resource_limits: AuditResourceLimits | None = None
    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise AuditSettingsError("audit enabled requires a boolean")
        if self.allowlist not in (PILOT_ALLOWLIST, QUALIFIED_ALLOWLIST) or not isinstance(self.allowlist, tuple):
            raise AuditSettingsError("audit allowlist must be exactly the legacy pilot or qualified v001/v004 captures")
        if self.resource_limits is not None and not isinstance(self.resource_limits, AuditResourceLimits):
            raise AuditSettingsError("audit resource limits require a validated declaration")
        if self.enabled and self.resource_limits is None:
            raise AuditSettingsError("audit activation requires complete explicit resource limits")
def _setting(name: str, dotenv_value: str | None, default: str) -> str:
    """Process environment first, then the .env value loaded by app.config, then the default."""
    value = os.environ.get(name)
    if value is not None:
        return value
    return default if dotenv_value is None else dotenv_value
_ENABLED_VARIABLE_ERROR = "HERMES_AUDIT_ENABLED must be exactly 'true' or 'false' (any other value is rejected, never read as false)"
def load_audit_flag() -> bool:
    """Read only HERMES_AUDIT_ENABLED, with the same sources and strict parsing as the settings.

    Runtime kill switch: a worker calls it only when the frozen capture enabled the audit, to
    let operations cut the audit for runs captured earlier. It never reads the resource limits
    and never enables anything by itself. An invalid value raises: it is never a silent disable.
    """
    raw = _setting("HERMES_AUDIT_ENABLED", config.settings.hermes_audit_enabled, "false")
    if raw not in ("true", "false"):
        raise AuditSettingsError(_ENABLED_VARIABLE_ERROR)
    return raw == "true"
def load_audit_settings() -> AuditSettings:
    """Read the independent flag and budgets at submission/capture.

    Workers never rebuild settings from the environment: they use the frozen capture. The only
    runtime read allowed in a worker is ``load_audit_flag``, the kill switch, which can only
    suppress an audit that the capture enabled.
    """
    if not load_audit_flag():
        return AuditSettings()
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise AuditSettingsError("duplicate audit resource limit")
            result[key] = value
        return result
    try:
        raw_limits = _setting("HERMES_AUDIT_RESOURCE_LIMITS", config.settings.hermes_audit_resource_limits, "null")
        limits = json.loads(raw_limits, object_pairs_hook=unique_fields)
        if type(limits) is not dict:
            raise AuditSettingsError("audit activation requires complete explicit resource limits")
        return AuditSettings(enabled=True, resource_limits=AuditResourceLimits(**limits))
    except (ValueError, TypeError):
        raise AuditSettingsError("HERMES_AUDIT_RESOURCE_LIMITS requires every budget as a positive integer") from None
def _declared_aliases(column: str) -> tuple[str, ...]:
    return tuple(alias for alias, target in COLUMN_ALIASES_FR_TO_EN.items() if target == column)
def source_audit_declaration(role: Literal["ecriture", "contexte"]) -> dict:
    """Snapshot exact FR/EN declarations; do not infer roles from file names."""
    key = BusinessKeyDeclaration("categorization-business-key@2")
    key = BusinessKeyDeclaration(key.version, key.columns, tuple((name, _declared_aliases(name)) for name in key.columns))
    period = PeriodDeclaration(
        year_columns=("Closing_Year", *_declared_aliases("Closing_Year")),
        month_columns=("Closing_Month", *_declared_aliases("Closing_Month")),
    )
    return {
        "role": role,
        "business_key": json.loads(json.dumps(asdict(key))) if role == "ecriture" else None,
        "period": json.loads(json.dumps(asdict(period))) if role == "ecriture" else None,
        "searchable_columns": list(key.columns) if role == "ecriture" else [],
    }
def capture_audit_settings(
    control_id: str,
    control_version: str,
    source_names: tuple[str, ...],
    settings: AuditSettings,
    *,
    include_chatbot_policy: bool = False,
) -> dict:
    """Keep legacy captures identical; version-aware callers opt into chat permissions."""
    eligible = audit_capture_eligible(control_id, control_version, settings.allowlist)
    captured = {
        "schema_version": 1,
        "enabled": settings.enabled and eligible,
        "requested_enabled": settings.enabled,
        "eligible": eligible,
        "allowlist": list(settings.allowlist),
        "adapter_version": ADAPTER_VERSION,
        "resource_limits": asdict(settings.resource_limits) if settings.resource_limits is not None else None,
        "sources": {
            name: source_audit_declaration("ecriture" if eligible and name == "synthese_od" else "contexte") for name in source_names
        },
    }
    if include_chatbot_policy:
        chat_eligible = eligible and f"{control_id}@{control_version}" in PILOT_ALLOWLIST
        policy = capture_audit_chat_policy() if chat_eligible else {}
        if chat_eligible:
            validate_audit_chat_policy(policy)
            policy["sources"] = {name: source for name, source in policy["sources"].items() if name in source_names}
        captured["chatbot_policy"] = policy
    return captured
def capture_audit_chat_policy() -> dict:
    """Explicit versioned pilot permissions, also used as the current revocation ceiling.

    Capture this document under ``audit.settings.chatbot_policy`` only through a
    version-aware capture validator. Legacy settings never acquire permissions.
    Amount/date columns deliberately remain disabled until their real formats
    are approved; Arrow inference is not a permission declaration.
    """
    explicit = os.environ.get("HERMES_AUDIT_CHAT_POLICY")
    if explicit is not None:
        try:
            policy = json.loads(explicit)
            validate_audit_chat_policy(policy)
            return policy
        except (ValueError, TypeError):
            raise AuditSettingsError("invalid explicit audit chatbot policy") from None
    return {
        "version": "audit-chat-projection@1",
        "control": "manual_entries_categorization@v001",
        "sources": {
            "synthese_od": {
                "columns": {
                    column: {"type": "identifier", "normalization": "trim@1", "aliases": list(_declared_aliases(column))}
                    for column in BusinessKeyDeclaration("categorization-business-key@2").columns
                },
                "display_columns": list(BusinessKeyDeclaration("categorization-business-key@2").columns),
            }
        },
        "display_categories": ["macro", "sous_macro"],
        "rule_explanation_columns": [],
    }
def validate_audit_chat_policy(policy: object) -> None:
    """Validate the frozen v1 contract, not today's revocable permission ceiling."""
    def require(condition: bool) -> None:
        if not condition:
            raise AuditSettingsError("audit chatbot policy contract invalid")
    def names(value: object) -> list[str]:
        require(type(value) is list)
        items = cast(list[str], value)
        require(all(type(item) is str and bool(item) and item == item.strip() for item in items))
        require(len(items) == len(set(items)))
        return items
    if type(policy) is not dict:
        raise AuditSettingsError("audit chatbot policy contract invalid")
    require(set(policy) == {"version", "control", "sources", "display_categories", "rule_explanation_columns"})
    require(policy["version"] == "audit-chat-projection@1")
    require(policy["control"] == "manual_entries_categorization@v001")
    require(type(policy["sources"]) is dict)
    require(set(policy["sources"]).issubset({"synthese_od", "synthese_od_q1"}))
    require(set(names(policy["display_categories"])).issubset({"macro", "sous_macro"}))
    declared_columns = set()
    for source in policy["sources"].values():
        require(type(source) is dict)
        require(set(source) == {"columns", "display_columns"})
        require(type(source["columns"]) is dict)
        for column, spec in source["columns"].items():
            require(type(column) is str and bool(column) and column == column.strip())
            require(type(spec) is dict)
            kind = spec.get("type")
            require(type(kind) is str and kind in ("identifier", "text", "decimal", "date"))
            extra = {"decimal_separator", "group_separator"} if kind == "decimal" else {"formats"} if kind == "date" else set()
            require(set(spec) == {"type", "normalization", "aliases"} | extra)
            require(
                spec["normalization"]
                == {"identifier": "trim@1", "text": "space-casefold@1", "decimal": "decimal@1", "date": "date@1"}[kind]
            )
            names(spec["aliases"])
            if kind == "decimal":
                require(type(spec["decimal_separator"]) is str and spec["decimal_separator"] in (".", ","))
                require(type(spec["group_separator"]) is str and spec["group_separator"] in ("", " ", ".", ","))
                require(spec["decimal_separator"] != spec["group_separator"])
            elif kind == "date":
                require(bool(names(spec["formats"])))
            declared_columns.add(column)
        require(set(names(source["display_columns"])).issubset(source["columns"]))
    require(set(names(policy["rule_explanation_columns"])).issubset(declared_columns))
