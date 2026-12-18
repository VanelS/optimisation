"""Dedicated API contracts for per-occurrence categorization evaluations."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
class EvaluationPatch(BaseModel):
    """Partial update; callers must dump with exclude_unset=True before merging."""
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    expected_version: int = Field(ge=0)
    status: Literal["new", "accepted", "to_follow"] = "new"
    business_macro: str | None = Field(default=None, min_length=1, max_length=200)
    business_submacro: str | None = Field(default=None, min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=2000)
    comment_code: str | None = None
    ticket_link: str | None = Field(default=None, max_length=2000)
    macro: str | None = Field(default=None, min_length=1, max_length=200)
    submacro: str | None = Field(default=None, min_length=1, max_length=200)
    as_profile: Literal["ccc", "datr"] | None = None
    @field_validator("reason", "ticket_link", mode="before")
    @classmethod
    def normalize_reason(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value
class _EvaluationModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
class RationaleStep(_EvaluationModel):
    """One non-sensitive pipeline step that evaluated the occurrence (no rule operands or values)."""
    stage: Literal["regles", "historique", "ia", "ml"]
    strategy: str
    dimension: str
    status: str
    proposed_macro: str | None = None
    proposed_submacro: str | None = None
    reason_code: str | None = None
    rule_id: str | None = None
    confidence: float | None = None
    threshold: float | None = None
    decision: str | None = None
class ApplicationProposal(_EvaluationModel):
    """Entry key and application rationale read from the verified processed file; available is false when unavailable."""
    entry_key: str | None = None
    rationale: str | None = None
    macro_category: str | None = None
    submacro_category: str | None = None
    macro_resolved_by: str | None = None
    submacro_resolved_by: str | None = None
    available: bool = False
class TaxonomyMacro(_EvaluationModel):
    macro: str
    submacros: list[str]
    dynamic_submacro: bool
class EvaluationRationale(_EvaluationModel):
    """Why the pipeline proposed this macro / sub-macro; steps is empty on legacy publications."""
    run_id: str
    row_uid: str
    steps: list[RationaleStep]
    truncated: bool = False
class EvaluationRow(_EvaluationModel):
    """Public provenance and full state, including unsaved rows at version zero."""
    run_id: str
    row_uid: str
    source_name: str | None = None
    source_sheet: str | None = None
    source_record_ordinal: int | None = None
    source_physical_line: int | None = None
    business_key_hash: str | None = None
    macro_origin: str | None = None
    submacro_origin: str | None = None
    operator_id: str | None = None
    operator_name: str | None = None
    initial_macro: str | None
    initial_submacro: str | None
    business_macro: str | None = None
    business_submacro: str | None = None
    effective_macro: str | None
    effective_submacro: str | None
    status: Literal["new", "accepted", "rejected", "to_follow"] = "new"
    reason: str | None = None
    comment_code: str | None = None
    comment_label: str | None = None
    categories_modified: bool
    version: int = Field(default=0, ge=0)
    author: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    datr_macro: str | None = None
    datr_submacro: str | None = None
    datr_reason: str | None = None
    datr_comment_code: str | None = None
    datr_author: str | None = None
    datr_updated_at: str | None = None
    datr_ticket_link: str | None = None
    ticket_link: str | None = None
    final_macro: str | None = None
    final_submacro: str | None = None
    final_comment: str | None = None
    validated_by: str | None = None
    validated_at: str | None = None
    ccc_author_email: str | None = None
    entry_key: str | None = None
    application_rationale: str | None = None
class WorkflowDecision(BaseModel):
    """DATR decision on one row: validate CC&C, keep the application proposal, or return the row to CC&C."""
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    decision: Literal["ccc", "app", "return"]
    reason: str | None = Field(default=None, max_length=2000)
class WorkflowBulkTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    row_uid: str = Field(min_length=1)
class WorkflowBulkDecision(WorkflowDecision):
    targets: list[WorkflowBulkTarget] = Field(min_length=1, max_length=100)
class WorkflowDecisionResult(_EvaluationModel):
    run_id: str
    row_uids: list[str]
    decision: Literal["ccc", "app", "return"]
class ReopenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=2000)
class AnalysisState(_EvaluationModel):
    run_id: str
    status: Literal["ouverte", "cloturee"]
    closed_by: str | None = None
    closed_by_name: str | None = None
    closed_at: str | None = None
    reopened_by: str | None = None
    reopened_by_name: str | None = None
    reopened_at: str | None = None
    reopen_reason: str | None = None
    total_count: int = Field(ge=0)
    validated_count: int = Field(ge=0)
    proposed_count: int = Field(ge=0)
    pending_count: int = Field(ge=0)
class WorkflowRow(_EvaluationModel):
    run_id: str
    row_uid: str
    workflow_state: Literal["a_traiter", "proposee_ccc", "validee"]
    decision: Literal["ccc", "app"] | None = None
    decided_by_name: str | None = None
    decided_at: str | None = None
    author_name: str | None = None
class RevisionItem(_EvaluationModel):
    kind: str
    at: str
    version: int | None = None
    actor: str
    actor_name: str | None = None
    actor_profile: str | None = None
    business_macro: str | None = None
    business_submacro: str | None = None
    reason: str | None = None
    status: str | None = None
    detail: dict | None = None
class UserProfile(_EvaluationModel):
    id: int
    email: str
    profile: Literal["ccc", "datr"]
    granted_by: str
    granted_at: str
class UserProfileGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    email: str = Field(min_length=3, max_length=320)
    profile: Literal["ccc", "datr"]
class ProcessedRow(_EvaluationModel):
    """One processed row; evaluation fields are null when it cannot be linked to an audit occurrence."""
    values: dict[str, str | int | float | bool | None]
    row_uid: str | None = None
    version: int | None = Field(default=None, ge=0)
    status: Literal["new", "accepted", "rejected", "to_follow"] | None = None
    categories_modified: bool | None = None
    linked: bool = False
class ProcessedRowsPage(_EvaluationModel):
    run_id: str
    columns: list[str]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    rows: list[ProcessedRow]
class EvaluationPage(_EvaluationModel):
    run_id: str
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    rows: list[EvaluationRow]
class EvaluationSummary(_EvaluationModel):
    """Run-wide counts; rate is null when no row has been evaluated."""
    run_id: str
    total: int = Field(ge=0)
    counts: dict[Literal["new", "accepted", "rejected", "to_follow"], int]
    evaluated_count: int = Field(ge=0)
    modified_evaluated_count: int = Field(ge=0)
    modified_rate: float | None = Field(default=None, ge=0, le=1)
class CommentOption(_EvaluationModel):
    code: str
    label: str
class EvaluationBulkTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    row_uid: str = Field(min_length=1)
    expected_version: int = Field(ge=0)
class EvaluationBulk(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    targets: list[EvaluationBulkTarget] = Field(min_length=1, max_length=100)
    business_macro: str = Field(min_length=1, max_length=200)
    business_submacro: str = Field(min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=2000)
    comment_code: str | None = None
    ticket_link: str | None = Field(default=None, max_length=2000)
    clear_fields: list[Literal["reason", "ticket_link"]] = Field(default_factory=list, max_length=2)
    @field_validator("ticket_link", mode="before")
    @classmethod
    def normalize_ticket_link(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value
    @field_validator("targets")
    @classmethod
    def unique_targets(cls, targets: list[EvaluationBulkTarget]) -> list[EvaluationBulkTarget]:
        if len({target.row_uid for target in targets}) != len(targets):
            raise ValueError("bulk targets must be distinct")
        return targets
    @model_validator(mode="after")
    def clear_fields_are_unambiguous(self) -> "EvaluationBulk":
        if len(set(self.clear_fields)) != len(self.clear_fields):
            raise ValueError("clear_fields must be distinct")
        for name in self.clear_fields:
            value = getattr(self, name)
            if value is not None and value.strip():
                raise ValueError(f"{name} cannot be both set and cleared")
        return self
class EvaluationBulkResponse(_EvaluationModel):
    run_id: str
    rows: list[EvaluationRow]
class ColumnFilterSpec(BaseModel):
    """One filter of the lines table, the rows explorer's form; checked column by column against the processed file."""
    model_config = ConfigDict(extra="forbid", strict=True)
    column: str = Field(min_length=1, max_length=200)
    op: Literal["in", "not_in", "contains", "between", "empty", "not_empty"]
    # ``null`` in the list stands for empty cells, as in the explorer.
    values: list[str | bool | None] | None = Field(default=None, max_length=1000)
    value: str | None = Field(default=None, max_length=200)
    min: float | str | None = None
    max: float | str | None = None
class EvaluationFilters(BaseModel):
    """Same filters as the evaluation list; they select the whole matching population server-side."""
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    status: Literal["new", "accepted", "rejected", "to_follow"] | None = None
    categories_modified: bool | None = None
    origins: str | None = Field(default=None, max_length=30)
    operator_id: str | None = Field(default=None, min_length=1, max_length=200)
    # Data table column filters, AND: the former {column: text} (case-insensitive contains) or the rows explorer list;
    # validated against the processed file.
    column_filters: Annotated[dict[str, str], Field(max_length=30)] | Annotated[list[ColumnFilterSpec], Field(max_length=40)] | None = None
class EvaluationBulkByFilter(BaseModel):
    """CC&C edit of every evaluation matching ``filters``; ``expected_count`` is the count the user confirmed."""
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    filters: EvaluationFilters = Field(default_factory=EvaluationFilters)
    expected_count: int = Field(ge=1)
    business_macro: str = Field(min_length=1, max_length=200)
    business_submacro: str = Field(min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=2000)
    comment_code: str | None = None
    ticket_link: str | None = Field(default=None, max_length=2000)
    clear_fields: list[Literal["reason", "ticket_link"]] = Field(default_factory=list, max_length=2)
    @field_validator("ticket_link", mode="before")
    @classmethod
    def normalize_ticket_link(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value
    @model_validator(mode="after")
    def clear_fields_are_unambiguous(self) -> "EvaluationBulkByFilter":
        if len(set(self.clear_fields)) != len(self.clear_fields):
            raise ValueError("clear_fields must be distinct")
        for name in self.clear_fields:
            value = getattr(self, name)
            if value is not None and value.strip():
                raise ValueError(f"{name} cannot be both set and cleared")
        return self
class WorkflowDecisionByFilter(WorkflowDecision):
    """DATR decision on every evaluation matching ``filters``; ``expected_count`` is the count the user confirmed."""
    filters: EvaluationFilters = Field(default_factory=EvaluationFilters)
    expected_count: int = Field(ge=1)
class BulkJob(_EvaluationModel):
    """Progress of a bulk-by-filter job; poll until ``status`` is succeeded or failed."""
    job_id: str
    run_id: str
    action: Literal["ccc", "decision"]
    status: Literal["queued", "running", "succeeded", "failed"]
    total: int = Field(ge=0)
    processed: int = Field(ge=0)
    # Matching rows left out because their state cannot take the change (e.g. already accepted by DATR).
    skipped: int = Field(default=0, ge=0)
    error_code: str | None = None
    error_detail: dict | None = None
    created_at: str
    started_at: str | None = None
    updated_at: str
    ended_at: str | None = None
class ExportJob(_EvaluationModel):
    """Progress of a full read-only export; download once ``status`` is succeeded."""
    job_id: str
    run_id: str
    status: Literal["queued", "running", "succeeded", "failed"]
    total: int = Field(ge=0)
    processed: int = Field(ge=0)
    error_code: str | None = None
    created_at: str
    started_at: str | None = None
    updated_at: str
    ended_at: str | None = None
class EvaluationOperator(_EvaluationModel):
    operator_id: str
    operator_name: str | None = None
class EvaluationOperators(_EvaluationModel):
    operators: list[EvaluationOperator]
    my_operator_id: str | None = None

