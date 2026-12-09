"""Contrat public de l'API - sources de données du chargeur."""

from pydantic import BaseModel, ConfigDict, StrictFloat, StrictInt, StrictStr

CellValue = StrictInt | StrictFloat | StrictStr


class SheetRead(BaseModel):
    nom: str
    rows: list[list[CellValue]]


class WorkbookRead(BaseModel):
    fichier: str
    taille: str
    feuilles: list[SheetRead]


class DbColumnRead(BaseModel):
    nom: str
    type: str
    cle: str | None = None


class DbTableRead(BaseModel):
    nom: str
    cols: list[DbColumnRead]
    lignes: int


class DatabaseRead(BaseModel):
    fichier: str
    taille: str
    tables: list[DbTableRead]


class SqlColumnRead(BaseModel):
    nom: str
    type: str


class SqlQueryRun(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=False)
    sql: str


class SqlResultRead(BaseModel):
    colonnes: list[SqlColumnRead]
    lignes: list[list[CellValue]]
    duree_ms: int


class DefaultSqlRead(BaseModel):
    sql: str
