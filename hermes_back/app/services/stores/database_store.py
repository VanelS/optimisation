"""Enregistrement et interrogation des bases SQLite téléversées.

Comme `workbook_store`, toutes les fonctions **reçoivent** leur `Session` : aucune
connexion ouverte en interne, donc aucune substitution par monkeypatch dans les tests.
"""
from __future__ import annotations
import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.database import DatabaseFile
from app.services.readers import sqlite_reader
from app.services.readers.sqlite_reader import ParsedDatabase, QueryResult, SqliteLimits
def save(
    db: Session,
    filename: str,
    content: bytes,
    limits: SqliteLimits = sqlite_reader.DEFAULT_LIMITS,
) -> DatabaseFile:
    """Valide puis enregistre. Un fichier illisible ne laisse rien en base."""
    schema = sqlite_reader.read_schema(content, limits)
    enregistre = DatabaseFile(
        id=str(uuid.uuid4()),
        filename=filename,
        size_bytes=len(content),
        content=content,
        table_names=[t.nom for t in schema.tables],
    )
    db.add(enregistre)
    db.commit()
    db.refresh(enregistre)
    return enregistre
def list_all(db: Session) -> list[DatabaseFile]:
    stmt = select(DatabaseFile).order_by(DatabaseFile.uploaded_at.desc(), DatabaseFile.id.desc())
    return list(db.execute(stmt).scalars())
def get(db: Session, database_id: str) -> DatabaseFile | None:
    return db.get(DatabaseFile, database_id)
def schema(db: Session, database_id: str, limits: SqliteLimits = sqlite_reader.DEFAULT_LIMITS) -> ParsedDatabase | None:
    enregistre = get(db, database_id)
    return sqlite_reader.read_schema(enregistre.content, limits) if enregistre else None
def query(
    db: Session,
    database_id: str,
    sql: str,
    limits: SqliteLimits = sqlite_reader.DEFAULT_LIMITS,
) -> QueryResult | None:
    """Exécute une lecture. `None` si la base est inconnue, `SqliteReadError` si refusée."""
    enregistre = get(db, database_id)
    return sqlite_reader.execute(enregistre.content, sql, limits) if enregistre else None
def delete(db: Session, database_id: str) -> bool:
    enregistre = get(db, database_id)
    if enregistre is None:
        return False
    db.delete(enregistre)
    db.commit()
    return True
