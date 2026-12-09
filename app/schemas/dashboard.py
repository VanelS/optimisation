"""Schémas Pydantic pour les tableaux de bord (sur les occurrences) et les jalons de clôture."""

from typing import Literal

from pydantic import BaseModel, Field


class ControlOwner(BaseModel):
    sub: str | None = None
    name: str = "Non assigné"


class LastRunInfo(BaseModel):
    run_id: str
    at: str
    status: str


class OccRow(BaseModel):
    occurrence_id: int
    control_id: str
    name: str
    version: str | None = None
    frequency: str
    period_key: str
    period_label: str
    status: str
    ko_unjudged: int = 0
    due_at: str
    owner: ControlOwner
    last_run: LastRunInfo | None = None
    primary_action: Literal["judge", "run", "rerun", "close", "validate", "view"]


# Pour compatibilité ascendante avec d'anciens imports de test / typages
ControlRow = OccRow


class ControllerKpis(BaseModel):
    assigned: int = 0
    ko_to_judge: int = 0
    due_48h: int = 0
    runs_30d: int = 0


class AnomalyRuleCount(BaseModel):
    rule: str
    count: int


class ControllerAnomalies(BaseModel):
    occurrence_id: int | None = None
    run_id: str | None = None
    control_id: str | None = None
    by_rule: list[AnomalyRuleCount] = Field(default_factory=list)


class ControllerDashboardResponse(BaseModel):
    period: str
    kpis: ControllerKpis
    today: list[OccRow]
    all: list[OccRow]
    this_week: list[OccRow] = Field(default_factory=list)
    anomalies: ControllerAnomalies | None = None


class ManagerKpis(BaseModel):
    planned: int = 0
    done: int = 0
    in_progress: int = 0
    blocked_or_late: int = 0
    ko_to_judge: int = 0
    progress_pct: int = 0
    to_validate: int = 0


class ManagerProgress(BaseModel):
    done: int = 0
    in_progress: int = 0
    blocked: int = 0
    todo: int = 0


class FrequencyBreakdown(BaseModel):
    frequency: str
    planned: int = 0
    done: int = 0


class MilestoneItem(BaseModel):
    id: int
    period: str
    label: str
    due_date: str
    status: str = "pending"
    sort_order: int = 0


class UpdateMilestoneRequest(BaseModel):
    label: str | None = None
    due_date: str | None = None
    status: str | None = None
    sort_order: int | None = None


class ManagerAlert(BaseModel):
    kind: Literal["ko_unjudged", "late", "blocked"]
    control_id: str
    owner: ControlOwner
    message: str
    action: Literal["judge", "rerun", "open"]


class TeamMemberProgress(BaseModel):
    owner: ControlOwner
    assigned: int = 0
    done: int = 0
    ko_to_judge: int = 0
    late: int = 0


class ManagerDashboardResponse(BaseModel):
    period: str
    kpis: ManagerKpis
    progress: ManagerProgress
    by_frequency: list[FrequencyBreakdown] = Field(default_factory=list)
    milestones: list[MilestoneItem]
    alerts: list[ManagerAlert]
    team: list[TeamMemberProgress]
    rows: list[OccRow]
    this_week: list[OccRow] = Field(default_factory=list)
