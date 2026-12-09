"""Encrypted browser draft metadata and ciphertext."""

from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class EncryptedDraft(Base):
    __tablename__ = "encrypted_drafts"
    __table_args__ = (Index("ix_encrypted_drafts_owner_updated", "owner_sub", "updated_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_sub: Mapped[str] = mapped_column(String(512), nullable=False)
    draft_type: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
