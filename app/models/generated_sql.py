"""Modèle de persistance d'une requête SQL générée par l'assistant IA."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class GeneratedSqlQuery(Base):
    """Une requête SQL produite par l'assistant IA (ou le stub hors-ligne).

    Chaque génération est archivée pour :
    - audit (qui a demandé quoi, quand) ;
    - réutilisation (le frontend peut rattacher la sql_ref à un contrôle) ;
    - traçabilité LLM (stub vs. réel).
    """

    __tablename__ = "generated_sql_queries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sql_ref: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    control_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    sql_query: Mapped[str] = mapped_column(Text, nullable=False)
    business_spec: Mapped[str] = mapped_column(Text, nullable=False)
    generated_by: Mapped[str] = mapped_column(String(255), nullable=False)
    is_stub: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment=(
            "True si la requête a été produite par le stub hors-ligne (LLM désactivé), "
            "False si elle provient d'un vrai appel LLM. "
            "Utilisé par POST /api/ai/sql (sql_gen_service) pour distinguer les deux modes "
            "et loggué dans l'activity_logger pour l'audit. "
            "Filtrable via GET /api/ai/sql?stub=true (à implémenter si besoin de liste dédiée)."
        ),
    )
    generated_at: Mapped[dt.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: dt.datetime.now(dt.UTC),
    )
