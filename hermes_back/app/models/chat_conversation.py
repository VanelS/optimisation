"""Modèles de persistance de l'historique de conversations du chatbot.

Deux tables liées :
  - ``chat_conversations`` : une conversation par utilisateur × exécution
    (plusieurs conversations par run_id possibles).
  - ``chat_messages``      : messages ordonnés, en cascade avec la conversation.

Sécurité : chaque lecture/écriture doit inclure le filtre ``owner_id``.
Le champ ``owner_id`` n'est jamais accepté depuis un payload client.
"""
from __future__ import annotations
import datetime as dt
import json
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base
class ChatConversation(Base):
    """Une conversation du chatbot appartenant à un utilisateur pour un run donné.

    Champs V1 (section_setting uniquement, NULL pour les conversations pré-V1) :
      - assistant_version  : "1" pour les conversations V1 ; NULL = pré-V1 (lecture seule côté API).
      - source_run_id      : run_id de la source figée sélectionnée côté serveur à la création.
      - source_artifact_rel: chemin relatif du parquet depuis le répertoire du run source (ex.
                             "20260908_123000_processed_section_setting.parquet").
      - source_sha256      : empreinte SHA-256 hex du parquet au moment de la création.
      - can_send_reason    : NULL si l'envoi est autorisé ; sinon code de blocage
                             ("source_missing", "source_changed", "source_incompatible",
                              "pre_v1", "no_exploitable_run").
    """
    __tablename__ = "chat_conversations"
    __table_args__ = (
        CheckConstraint("mode IN ('execution', 'assistant')", name="ck_chat_conv_mode"),
        CheckConstraint("mode = 'assistant' OR run_id IS NOT NULL", name="ck_chat_conv_execution_run"),
        Index("ix_chat_conv_owner_mode_updated", "owner_id", "mode", "updated_at"),
        # Historique global par utilisateur (ORDER BY updated_at DESC)
        Index("ix_chat_conv_owner_updated", "owner_id", "updated_at"),
        # Filtrage par run (panneau exécution)
        Index("ix_chat_conv_owner_run_updated", "owner_id", "run_id", "updated_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # Identité stable côté serveur : jamais exposée au client en écriture.
    owner_id: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="execution", server_default="execution")
    run_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    control_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Titre dérivé du premier message utilisateur (sans appel LLM).
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # Clé publique du modèle autorisé (ex. "gpt-5.6-sol", "claude-sonnet-4.6").
    model: Mapped[str] = mapped_column(String(50), nullable=False)
    # ── Champs V1 (NULL sur les conversations pré-V1) ───────────────────
    # "1" pour les conversations section_setting V1 ; NULL = pré-V1.
    assistant_version: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)
    # run_id de la source sélectionnée côté serveur (peut différer de run_id).
    source_run_id: Mapped[str | None] = mapped_column(String(120), nullable=True, default=None)
    # Chemin relatif du parquet dans le répertoire du source_run_id.
    source_artifact_rel: Mapped[str | None] = mapped_column(String(512), nullable=True, default=None)
    # Empreinte SHA-256 hex du parquet à la création.
    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    # NULL = envoi autorisé ; sinon code de blocage.
    can_send_reason: Mapped[str | None] = mapped_column(String(50), nullable=True, default=None)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: dt.datetime.now(dt.UTC),
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: dt.datetime.now(dt.UTC),
        onupdate=lambda: dt.datetime.now(dt.UTC),
    )
    messages: Mapped[list[ChatMessage]] = relationship(
        "ChatMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="ChatMessage.sequence",
        lazy="write_only",
    )
class ChatMessage(Base):
    """Un message (tour utilisateur ou assistant) dans une conversation."""
    __tablename__ = "chat_messages"
    __table_args__ = (
        # Garantit l'ordre même si des horodatages sont identiques.
        UniqueConstraint("conversation_id", "sequence", name="uq_chat_msg_conv_seq"),
        CheckConstraint("role IN ('user', 'assistant')", name="ck_chat_msg_role"),
        # Index pour la déduplication par request_id (non unique car
        # request_id peut être NULL et seuls les messages user le portent).
        Index("ix_chat_msg_conv_request_id", "conversation_id", "request_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("chat_conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Numéro d'ordre croissant dans la conversation (0-based).
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Nullable pour les messages utilisateur.
    model: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # UUID fourni par le client pour la déduplication des retries.
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Noms des livrables bureautiques générés pour ce message (assistant uniquement).
    # Stocké en JSON : ["rapport_controle_20260915_183802.docx", ...] ou NULL.
    artifacts_json: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    audit_details_json: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    @property
    def audit_details(self) -> dict | None:
        if self.audit_details_json is None:
            return None
        value = json.loads(self.audit_details_json)
        if not isinstance(value, dict) or value.get("version") != "audit-chat-evidence@1":
            raise ValueError("invalid persisted audit evidence")
        return value
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: dt.datetime.now(dt.UTC),
    )
    conversation: Mapped[ChatConversation] = relationship(
        "ChatConversation",
        back_populates="messages",
    )
    @property
    def artifact_names(self) -> list[str]:
        """Désérialise la liste de noms d'artefacts."""
        if not self.artifacts_json:
            return []
        try:
            names = json.loads(self.artifacts_json)
            return names if isinstance(names, list) else []
        except (json.JSONDecodeError, TypeError):
            return []
    @artifact_names.setter
    def artifact_names(self, names: list[str]) -> None:
        """Sérialise la liste de noms d'artefacts."""
        self.artifacts_json = json.dumps(names, ensure_ascii=False) if names else None
