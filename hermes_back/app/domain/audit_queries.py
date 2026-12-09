"""Read-side contracts; authorization stays with the execution route."""

from dataclasses import dataclass
from typing import Literal


class AuditQueryError(RuntimeError):
    """Stable, non-sensitive error suitable for an additive API response."""

    code = "audit_query_failed"


class AuditIncompleteError(AuditQueryError):
    code = "audit_incomplete"


class AuditQueryInputError(AuditQueryError):
    code = "audit_query_invalid"


class AuditQueryTimeoutError(AuditQueryError):
    code = "audit_query_timeout"


class AuditQueryBudgetError(AuditQueryError):
    code = "audit_query_budget_exceeded"


class AuditQueryIntegrityError(AuditQueryError):
    code = "audit_query_integrity"


class AuditComparisonError(AuditQueryError):
    code = "audit_comparison_incompatible"


@dataclass(frozen=True)
class LineSearch:
    """Exactly one search mode; provenance never accepts a filesystem path.

    Column matching is case-insensitive/trimmed literal substring search, not
    business-key identity normalization. Business-key matching uses its digest.
    """

    business_key_hash: str | None = None
    source: str | None = None
    sheet: str | None = None
    ordinal: int | None = None
    physical_line: int | None = None
    column: str | None = None
    value: str | None = None


DimensionFilter = Literal["macro", "sous_macro"]

