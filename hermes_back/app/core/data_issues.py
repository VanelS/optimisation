"""Structured data failures and facts safe for issue explanations."""
from __future__ import annotations
import logging
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from typing import Any
class IssueCode(str, Enum):
    MISSING_SOURCES = "MISSING_SOURCES"
    MISSING_COLUMNS = "MISSING_COLUMNS"
    NON_UNIQUE_KEY = "NON_UNIQUE_KEY"
    CONTRADICTORY_USER_MAPPING = "CONTRADICTORY_USER_MAPPING"
    DUPLICATE_OD_KEYS = "DUPLICATE_OD_KEYS"
    EMPTY_SYNTHESIS = "EMPTY_SYNTHESIS"
    RESOURCE_LIMIT = "RESOURCE_LIMIT"
    UNKNOWN = "UNKNOWN"
PERSONAL_DATA_SOURCES = frozenset({"directory_windows", "directory_people", "mapping_user_department"})
MAX_EXAMPLES = 5
MAX_CONCERNED_KEYS = 20
logger = logging.getLogger(__name__)
@dataclass(frozen=True)
class DataIssue:
    code: IssueCode
    source: str | None = None
    columns: tuple[str, ...] = ()
    count: int | None = None
    examples: tuple[str, ...] = ()
    context: dict[str, Any] = field(default_factory=dict)
    technical_message: str = ""
    node: str | None = None
    # Local UI identifiers, never facts for the explanation supplier.
    concerned_keys: tuple[str, ...] = ()
    key_conflicts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["code"] = self.code.value
        result["columns"] = list(self.columns)
        result["examples"] = list(self.examples)
        result["concerned_keys"] = list(self.concerned_keys)
        result["key_conflicts"] = {key: list(columns) for key, columns in self.key_conflicts.items()}
        return result
    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> DataIssue:
        return cls(
            code=IssueCode(value["code"]),
            source=value.get("source"),
            columns=tuple(value.get("columns", ())),
            count=value.get("count"),
            examples=tuple(value.get("examples", ())),
            context=dict(value.get("context", {})),
            technical_message=value.get("technical_message", ""),
            node=value.get("node"),
            concerned_keys=tuple(value.get("concerned_keys", ())),
            key_conflicts={key: tuple(columns) for key, columns in value.get("key_conflicts", {}).items()},
        )
    def llm_facts(self) -> dict[str, Any]:
        facts = self.to_dict()
        del facts["technical_message"]
        del facts["concerned_keys"]
        del facts["key_conflicts"]
        facts["examples"] = [] if self.source in PERSONAL_DATA_SOURCES else [example[:80] for example in self.examples[:MAX_EXAMPLES]]
        return facts
def issues_from_exception(error: BaseException) -> list[DataIssue]:
    """Extract issues without letting reporting failures mask the original error."""
    node = None
    inner = error
    try:
        # Keep the graph dependency local to avoid the transformation import cycle.
        from app.main_pipeline_control.graph.nodes import NodeFailureError
        if isinstance(error, NodeFailureError):
            node = error.node
            inner = error.original
        issues = getattr(inner, "issues", None)
        if isinstance(issues, (list, tuple)) and issues and all(isinstance(issue, DataIssue) for issue in issues):
            return [replace(issue, node=node) if node is not None else issue for issue in issues]
        if isinstance(inner, MemoryError) and node == "data_ingestion":
            return [DataIssue(IssueCode.RESOURCE_LIMIT, node=node, technical_message=str(inner))]
        return [DataIssue(IssueCode.UNKNOWN, node=node, technical_message=f"{type(inner).__name__}: {inner}")]
    except BaseException:
        logger.warning("Structured issue extraction unavailable", exc_info=True)
        return [DataIssue(IssueCode.UNKNOWN, node=node, technical_message=type(inner).__name__)]

