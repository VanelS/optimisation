"""Persistance des requêtes SQL générées par l'assistant IA.

Toutes les fonctions reçoivent leur ``Session`` en paramètre (DIP) :
le store n'ouvre jamais de connexion lui-même, ce qui permet aux tests
d'utiliser une base en mémoire sans monkeypatch.
"""
from __future__ import annotations
import uuid
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.models.generated_sql import GeneratedSqlQuery
def save(
    db: Session,
    *,
    sql_ref: str,
    control_id: str,
    sql_query: str,
    business_spec: str,
    generated_by: str,
    is_stub: bool,
) -> GeneratedSqlQuery:
    """Enregistre une requête SQL générée et retourne l'entité persistée."""
    record = GeneratedSqlQuery(
        id=str(uuid.uuid4()),
        sql_ref=sql_ref,
        control_id=control_id,
        sql_query=sql_query,
        business_spec=business_spec,
        generated_by=generated_by,
        is_stub=is_stub,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record
def get_by_id(db: Session, record_id: str) -> GeneratedSqlQuery | None:
    return db.get(GeneratedSqlQuery, record_id)
def list_by_control(
    db: Session,
    control_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[GeneratedSqlQuery]]:
    """Retourne les générations pour un contrôle donné, du plus récent au plus ancien."""
    count_stmt = select(func.count()).select_from(GeneratedSqlQuery).where(GeneratedSqlQuery.control_id == control_id)
    total = db.execute(count_stmt).scalar() or 0
    stmt = (
        select(GeneratedSqlQuery)
        .where(GeneratedSqlQuery.control_id == control_id)
        .order_by(GeneratedSqlQuery.generated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = list(db.execute(stmt).scalars())
    return int(total), items
def list_all(
    db: Session,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[GeneratedSqlQuery]]:
    """Retourne toutes les générations, du plus récent au plus ancien."""
    count_stmt = select(func.count()).select_from(GeneratedSqlQuery)
    total = db.execute(count_stmt).scalar() or 0
    stmt = select(GeneratedSqlQuery).order_by(GeneratedSqlQuery.generated_at.desc()).limit(limit).offset(offset)
    items = list(db.execute(stmt).scalars())
    return int(total), items
def delete(db: Session, record_id: str) -> bool:
    record = get_by_id(db, record_id)
    if record is None:
        return False
    db.delete(record)
    db.commit()
    return True
