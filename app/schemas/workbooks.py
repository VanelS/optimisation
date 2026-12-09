"""Contrat public - classeurs téléversés."""

import datetime as dt

from pydantic import BaseModel, ConfigDict

from app.schemas.sources import CellValue, DbTableRead, SheetRead, SqlColumnRead


class WorkbookSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    fichier: str
    taille: str
    feuilles: list[str]
    uploaded_at: dt.datetime


class UploadedWorkbookRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    fichier: str
    taille: str
    feuilles: list[SheetRead]


class DatabaseSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    fichier: str
    taille: str
    tables: list[str]
    uploaded_at: dt.datetime


class UploadedDatabaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    fichier: str
    taille: str
    tables: list[DbTableRead]


class UploadedQueryResultRead(BaseModel):
    colonnes: list["SqlColumnRead"]
    lignes: list[list[CellValue]]
    duree_ms: int
    tronque: bool


class RejectedUploadRead(BaseModel):
    fichier: str
    motif: str


class BatchUploadRead(BaseModel):
    acceptes: list["WorkbookSummaryRead"]
    refuses: list[RejectedUploadRead]
