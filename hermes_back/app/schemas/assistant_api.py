"""Public assistant contracts, deliberately separate from persistence DTOs."""
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
Identifier = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Version = Annotated[str, Field(pattern=r"^v[0-9]{3}$")]
Revision = Annotated[int, Field(strict=True, ge=1)]
InputRef = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
class PublicDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
class Issue(PublicDTO):
    code: str
    message: str
    source: str | None = None
    recovery: str = "review_selection"
class Capabilities(PublicDTO):
    enabled: bool
    csrf_cookie_name: str
    can_read: Literal[True] = True
    can_prepare: bool
    can_confirm: bool = False
    can_chat: bool = False
    chat_notice_version: Literal["chat-paid-v1"] = "chat-paid-v1"
    chat_notice: str = "assistant.chat_paid_notice"
    chat_requires_acknowledgement: Literal[True] = True
    artifact_generation: list[str] = Field(default_factory=list)
    models: list[str] = Field(default_factory=list)
    limits: dict[str, int] = Field(default_factory=dict)
    business_ai_calls: Literal[0] = 0
class ControlSummary(PublicDTO):
    control_id: str
    label: str
    champion: str | None
    versions: list[str]
    source_names: list[str]
class SourceRequirement(PublicDTO):
    name: str
    mode: str
    required: bool
    sheet: str | None
class ExpectedExport(PublicDTO):
    kind: str
    format: str
class ControlDetail(PublicDTO):
    control_id: str
    version: str
    label: str
    definition_sha: str
    sources: list[SourceRequirement]
    blockers: list[Issue]
    warnings: list[Issue]
    expected_exports: list[ExpectedExport]
class InputEntry(PublicDTO):
    ref: InputRef
    name: str
    size: int
    modified_at: datetime
class ConversationCreate(PublicDTO):
    pass
class MessageRead(PublicDTO):
    id: str
    sequence: int
    role: str
    content: str
    created_at: datetime
class ConversationRead(PublicDTO):
    id: str
    mode: Literal["assistant"] = "assistant"
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[MessageRead] = Field(default_factory=list)
    can_chat: bool = False
    chat_acknowledged: bool = False
class ConversationList(PublicDTO):
    items: list[ConversationRead]
    total: int
    limit: int
    offset: int
class OperationCreate(PublicDTO):
    conversation_id: UUID
    control_id: Identifier
    version: Version
    control_date: date | None = None
class SourceSelection(PublicDTO):
    revision: Revision
    refs: dict[Identifier, InputRef] = Field(max_length=32)
class PrepareRequest(PublicDTO):
    revision: Revision
class ConfirmationRequest(PublicDTO):
    revision: Revision
    preparation_fingerprint: InputRef
    key: UUID
class PreparationRead(PublicDTO):
    fingerprint: str
    definition_sha: str
    transformation_sha: str
    template_sha: str | None = None
    source_sha: dict[str, str]
    row_counts: dict[str, int]
    expected_exports: list[ExpectedExport]
    warnings: list[Issue]
    business_ai_calls: Literal[0] = 0
    business_ai_cost_eur: Literal[0] = 0
class OperationRead(PublicDTO):
    id: UUID
    conversation_id: UUID
    control_id: str
    version: str
    control_date: date | None
    revision: int
    state: Literal["draft", "prepared", "submitted", "expired"]
    sources: dict[str, InputRef]
    preparation: PreparationRead | None
    expires_at: datetime | None
    run_id: str | None
    created_at: datetime
    updated_at: datetime
    can_confirm: bool = False
class ConfirmationRead(PublicDTO):
    operation: OperationRead
    status: Literal["submitted"] = "submitted"
    replayed: bool
class OperationStatus(PublicDTO):
    operation: OperationRead
    run_status: Literal["queued", "running", "succeeded", "failed"] | None = None
    is_terminal: bool = False
    error_code: str | None = None
class ExecutionSummary(OperationStatus):
    status_counts: dict[str, int] = Field(default_factory=dict)
    n_rows: int | None = None
    n_new_ko: int | None = None
    links: dict[str, str] = Field(default_factory=dict)
    business_ai_calls: Literal[0] = 0
class PreparationResult(PublicDTO):
    operation: OperationRead
    ready: bool
    blockers: list[Issue]
    warnings: list[Issue]
    expected_exports: list[ExpectedExport]
    business_ai_calls: Literal[0] = 0
    business_ai_cost_eur: Literal[0] = 0
class ErrorDetail(PublicDTO):
    code: str
    message: str
    blockers: list[Issue] = Field(default_factory=list)
    warnings: list[Issue] = Field(default_factory=list)
    recovery: str = "retry_read"
class ChatAcknowledgement(PublicDTO):
    notice_version: Literal["chat-paid-v1"]
    acknowledged: Literal[True]
class MessageCreate(PublicDTO):
    request_id: UUID
    content: str = Field(min_length=1, max_length=4000)
    # Any key of the chat catalogue (wired or added in the admin console); availability is checked at send time.
    model: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")] = "gpt-5.6-sol"
class ChatAction(PublicDTO):
    tool: str
    result: dict | list
    id: str | None = None
    state: Literal["attempting", "completed", "failed"] | None = None
class TurnDiagnostic(PublicDTO):
    phase: Literal["init", "oauth", "generation", "tool_execution", "terminal"] = "init"
    provider_outcome: Literal["not_sent", "response_received", "unknown"] = "unknown"
    error_code: str | None = None
    protocol: Literal["json", "native"] = "json"
    requires_review: bool = False
class ChatUsage(PublicDTO):
    provider_calls: int = 0
    tool_calls: int = 0
    input_tokens_estimated: int = 0
    output_tokens_limit: int = 0
    provider_tokens_in: int | None = None
    provider_tokens_out: int | None = None
    cached_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    duration_ms: int = 0
    billed_cost: None = None
class TurnRead(PublicDTO):
    request_id: UUID
    conversation_id: UUID
    state: Literal["pending", "completed", "ambiguous"]
    replayed: bool = False
    messages: list[MessageRead] = Field(default_factory=list)
    actions: list[ChatAction] = Field(default_factory=list)
    usage: ChatUsage = Field(default_factory=ChatUsage)
    error: ErrorDetail | None = None
    diagnostic: TurnDiagnostic | None = None
    sequence: int = 0
class ArtifactRead(PublicDTO):
    artifact_id: UUID
    name: str
    size: int
