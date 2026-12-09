"""Schémas et modèles Pydantic pour les calendriers et occurrences de contrôle."""

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from app.domain.scheduling.periods import Frequency


class DispositionPolicy(str, Enum):
    carry_over = "carry_over"
    per_period = "per_period"
    expire_after = "expire_after"


class DefaultPeriod(str, Enum):
    previous = "previous"
    current = "current"


class OccurrenceStatus(str, Enum):
    planned = "planned"
    open = "open"
    in_progress = "in_progress"
    to_judge = "to_judge"
    done = "done"
    validated = "validated"
    blocked = "blocked"
    late = "late"
    waived = "waived"


class ScheduleBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    frequency: Frequency
    interval: int = 1
    due_offset_days: int = 10
    due_in_business_days: bool = True
    default_period: DefaultPeriod = DefaultPeriod.previous
    default_owner_sub: str | None = None
    default_owner_name: str | None = None
    disposition_policy: DispositionPolicy = DispositionPolicy.carry_over
    disposition_validity_periods: int | None = None
    requires_validation: bool = False
    active: bool = True


class ScheduleRead(ScheduleBase):
    control_id: str
    updated_at: str | None = None
    updated_by: str | None = None


class ScheduleUpdate(BaseModel):
    frequency: Frequency | None = None
    interval: int | None = None
    due_offset_days: int | None = None
    due_in_business_days: bool | None = None
    default_period: DefaultPeriod | None = None
    default_owner_sub: str | None = None
    default_owner_name: str | None = None
    disposition_policy: DispositionPolicy | None = None
    disposition_validity_periods: int | None = None
    requires_validation: bool | None = None
    active: bool | None = None


class OccurrenceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    control_id: str
    period_key: str
    period_start: str
    period_end: str
    due_at: str
    owner_sub: str | None = None
    owner_name: str | None = None
    status: OccurrenceStatus
    control_version: str | None = None
    current_run_id: str | None = None
    ko_total: int | None = None
    ko_unjudged: int | None = None
    waived_reason: str | None = None
    closed_at: str | None = None
    closed_by: str | None = None
    validated_at: str | None = None
    validated_by: str | None = None
    created_at: str


class WaiveRequest(BaseModel):
    reason: str = Field(min_length=3, description="Motif obligatoire de dispense")

