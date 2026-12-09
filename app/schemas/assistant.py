"""Server-side persistence DTOs; snapshot paths must not be exposed to the LLM."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
NonEmpty = Annotated[str, Field(min_length=1)]
OperationState = Literal["draft", "prepared", "submitted", "expired"]


class PersistenceDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OperationDraft(PersistenceDTO):
    control_id: NonEmpty
    control_version: NonEmpty
    definition_sha: Sha256
    sources: dict[str, str] = Field(default_factory=dict)
    control_date: date | None = None


class SourceSnapshot(PersistenceDTO):
    path: NonEmpty
    sha256: Sha256


class OperationPreparation(PersistenceDTO):
    definition_sha: Sha256
    fingerprint: Sha256
    snapshots: dict[str, SourceSnapshot] = Field(default_factory=dict)
    content: dict[str, Any] = Field(default_factory=dict)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    estimation: dict[str, Any] = Field(default_factory=dict)


class OperationConfirmation(PersistenceDTO):
    operation_id: UUID
    revision: Annotated[int, Field(strict=True, ge=1)]
    preparation_fingerprint: Sha256
    request_fingerprint: Sha256
    key: UUID


class AssistantOperation(OperationDraft):
    id: UUID
    owner_id: str
    conversation_id: str
    revision: int
    state: OperationState
    snapshots: dict[str, SourceSnapshot]
    preparation: dict[str, Any] | None
    preparation_fingerprint: str | None
    capabilities: dict[str, Any]
    warnings: list[dict[str, Any]]
    estimation: dict[str, Any]
    expires_at: datetime | None
    idempotency_key: UUID | None
    request_fingerprint: str | None
    run_id: str | None
    created_at: datetime
    updated_at: datetime
    prepared_at: datetime | None
    submitted_at: datetime | None
    submission_error: str | None


class OperationReservation(PersistenceDTO):
    operation: AssistantOperation
    replayed: bool
