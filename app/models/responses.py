"""Modèles Pydantic v2 pour les réponses sortantes."""

from typing import Any

from pydantic import BaseModel, Field


class SourceFileInfo(BaseModel):
    filename: str
    size_bytes: int
    md5: str


class AnomalyItem(BaseModel):
    section: str | None
    sub_section: str | None
    service: str | None
    unit_manager: str | None
    section_manager: str | None
    accounting_entity: str | None
    anomaly_type: str
    anomaly_code: str
    description: str


class RunMetrics(BaseModel):
    nb_struct: int = Field(description="Anomalies structurelles (STRUCT-*)")
    nb_service: int = Field(description="Anomalies service (SEC-C03-*)")
    nb_unit_mgr: int = Field(description="Anomalies Unit Manager (SEC-C02-*)")
    nb_sec_mgr: int = Field(description="Anomalies Section Manager")
    nb_total: int = Field(description="Total d'anomalies")


class RunResult012(BaseModel):
    run_id: str = Field(description="Identifiant unique de l'exécution (UUID)")
    period: str
    status: str = Field(description="'OK' ou 'KO_PROVISOIRE' ou 'ERROR'")
    error_code: str | None = Field(default=None)
    error_detail: str | None = Field(default=None)
    metrics: RunMetrics | None = Field(default=None)
    anomalies: list[AnomalyItem] = Field(default_factory=list)
    sources: dict[str, SourceFileInfo | None] = Field(default_factory=dict)
    sun_template_url: str | None = Field(
        default=None,
        description="URL de téléchargement du SUN_Template généré",
    )
    comment: str | None = Field(default=None)


class RunSummary(BaseModel):
    run_id: str
    period: str
    status: str
    nb_total: int
    created_at: str


class PeriodsResponse(BaseModel):
    periods: list[str]


class ErrorResponse(BaseModel):
    error_code: str
    detail: str
    missing_columns: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)
