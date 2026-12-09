"""Server-side opaque authentication sessions."""

from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (Index("ix_auth_sessions_active", "session_id_hash", "revoked_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_sub: Mapped[str] = mapped_column(String(512), nullable=False)
    user_email: Mapped[str] = mapped_column(String(320), nullable=False, default="")
    user_json: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_token_set: Mapped[str] = mapped_column(Text, nullable=False, default="")
    token_key_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # ⚠ nom masqué dans la vidéo (se termine par "ked_at")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revocation_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
