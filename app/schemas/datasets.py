"""Contrat public - descripteurs de jeux de données."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.sources import CellValue


class DatasetColumnIO(BaseModel):
    name: str
    type: Literal["nombre", "texte"]


class DatasetDescriptorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    source: Literal["excel", "db"]
    filename_pattern: str = Field(min_length=1, max_length=255)
    sheet_name: str | None = None
    cell_range: str | None = None
    sql: str | None = None
    cols: list[DatasetColumnIO] = Field(default_factory=list)
    mapping: dict[str, str] = Field(default_factory=dict)


class DatasetDescriptorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    filename_pattern: str | None = Field(default=None, min_length=1, max_length=255)
    sheet_name: str | None = None
    cell_range: str | None = None
    sql: str | None = None
    cols: list[DatasetColumnIO] | None = None
    mapping: dict[str, str] | None = None


class DatasetDescriptorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    source: Literal["excel", "db"]
    filename_pattern: str
    sheet_name: str | None
    cell_range: str | None
    sql: str | None
    cols: list[DatasetColumnIO]
    mapping: dict[str, str]
    created_at: dt.datetime
    updated_at: dt.datetime


class DatasetApplyRun(BaseModel):
    workbook_id: str


class DatasetExtractionRead(BaseModel):
    descriptor_id: str
    name: str
    source_file: str
    cols: list[DatasetColumnIO]
    mapping: dict[str, str]
    rows: list[list[CellValue]]


class SourceContributionRead(BaseModel):
    filename: str
    rows: int


class DatasetConsolidationRead(BaseModel):
    descriptor_id: str
    name: str
    cols: list[DatasetColumnIO]
    mapping: dict[str, str]
    rows: list[list[CellValue]]
    sources: list[SourceContributionRead]
