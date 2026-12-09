"""Persistance des conversations et messages du chatbot contextuel.

Règles de sécurité appliquées systématiquement :
  - Chaque requête SQL filtre par ``owner_id`` (issu de la session serveur).
  - Aucune méthode ne fait un ``get(id)`` puis une vérification Python du
    propriétaire : le filtre est dans la requête elle-même.
  - ``owner_id`` n'est jamais accepté depuis un payload client.
  - Les logs n'incluent jamais le contenu des messages, le contexte ou
    l'``owner_id`` ; seulement les IDs techniques et statuts.
"""
from __future__ import annotations
import datetime as dt
import json
import uuid
from typing import Literal
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.models.chat_conversation import ChatConversation, ChatMessage
# Nombre maximum de messages envoyés au LLM (fenêtre de contexte).
# On ne coupe jamais un couple user/assistant : la fenêtre est donc toujours paire.
MAX_HISTORY_MESSAGES = 20
ConversationMode = Literal["execution", "assistant"]
# Longueur maximale de l'aperçu et du titre dans la liste.
_TITLE_MAX_LEN = 200
_PREVIEW_MAX_LEN = 150
# ---------------------------------------------------------------------------
# Conversations — CRUD
# ---------------------------------------------------------------------------
def create_conversation(
    db: Session,
    *,
    owner_id: str,
    run_id: str | None,
    control_id: str | None,
    model: str,
    mode: ConversationMode = "execution",
    # Champs V1 — None pour les contrôles non section_setting ou si la source est introuvable.
    assistant_version: str | None = None,
    source_run_id: str | None = None,
    source_artifact_rel: str | None = None,
    source_sha256: str | None = None,
    can_send_reason: str | None = None,
) -> ChatConversation:
    """Crée une conversation vide.  Le titre sera défini au premier tour."""
    if mode not in ("execution", "assistant"):
        raise ValueError("Invalid conversation mode.")
    if mode == "execution" and run_id is None:
        raise ValueError("Execution conversations require a run_id.")
    conv = ChatConversation(
        id=str(uuid.uuid4()),
        owner_id=owner_id,
        run_id=run_id,
        mode=mode,
        control_id=control_id,
        title="Nouvelle conversation",
        model=model,
        assistant_version=assistant_version,
        source_run_id=source_run_id,
        source_artifact_rel=source_artifact_rel,
        source_sha256=source_sha256,
        can_send_reason=can_send_reason,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv
def get_conversation(
    db: Session,
    conversation_id: str,
    owner_id: str,
    *,
    mode: ConversationMode = "execution",
) -> ChatConversation | None:
    """Charge une conversation filtrée par ``(id, owner_id)``; retourne None si absente ou étrangère."""
    stmt = select(ChatConversation).where(
        ChatConversation.id == conversation_id,
        ChatConversation.owner_id == owner_id,
        ChatConversation.mode == mode,
    )
    return db.execute(stmt).scalar_one_or_none()
def list_conversations(
    db: Session,
    owner_id: str,
    *,
    run_id: str | None = None,
    mode: ConversationMode = "execution",
    limit: int = 30,
    offset: int = 0,
) -> tuple[int, list[ChatConversation]]:
    """Liste les conversations du propriétaire, triées par ``updated_at DESC``."""
    base_filter = [ChatConversation.owner_id == owner_id, ChatConversation.mode == mode]
    if run_id:
        base_filter.append(ChatConversation.run_id == run_id)
    count_stmt = select(func.count()).select_from(ChatConversation).where(*base_filter)
    total = db.execute(count_stmt).scalar() or 0
    stmt = select(ChatConversation).where(*base_filter).order_by(ChatConversation.updated_at.desc()).limit(limit).offset(offset)
    items = list(db.execute(stmt).scalars())
    return int(total), items
def delete_conversation(
    db: Session,
    conversation_id: str,
    owner_id: str,
    *,
    mode: ConversationMode = "execution",
) -> bool:
    """Supprime la conversation et ses messages en cascade.  Retourne False si absente."""
    stmt = delete(ChatConversation).where(
        ChatConversation.id == conversation_id,
        ChatConversation.owner_id == owner_id,
        ChatConversation.mode == mode,
    )
    result = db.execute(stmt)
    db.commit()
    return result.rowcount > 0
def delete_all_conversations(db: Session, owner_id: str, *, mode: ConversationMode = "execution") -> int:
    """Supprime toutes les conversations du propriétaire courant.  Idempotent."""
    stmt = delete(ChatConversation).where(ChatConversation.owner_id == owner_id, ChatConversation.mode == mode)
    result = db.execute(stmt)
    db.commit()
    return result.rowcount
# ---------------------------------------------------------------------------
# Messages — lecture et insertion atomique d'un tour complet
# ---------------------------------------------------------------------------
def get_messages(
    db: Session,
    conversation_id: str,
    owner_id: str,
    *,
    mode: ConversationMode = "execution",
) -> list[ChatMessage]:
    """Retourne les messages ordonnés d'une conversation.

    La conversation est d'abord vérifiée par ``(id, owner_id)`` pour éviter
    toute divulgation inter-utilisateurs.
    """
    conv = get_conversation(db, conversation_id, owner_id, mode=mode)
    if conv is None:
        return []
    stmt = select(ChatMessage).where(ChatMessage.conversation_id == conversation_id).order_by(ChatMessage.sequence)
    return list(db.execute(stmt).scalars())
def get_history_for_llm(
    db: Session,
    conversation_id: str,
    owner_id: str,
    *,
    _conv: ChatConversation | None = None,
    mode: ConversationMode = "execution",
) -> list[ChatMessage]:
    """Retourne la fenêtre de messages à envoyer au LLM.

    Limité à ``MAX_HISTORY_MESSAGES`` messages en respectant les couples
    user/assistant (jamais coupés — la fenêtre est toujours paire).

    Le paramètre ``_conv`` permet au routeur de passer l'objet déjà chargé
    afin d'éviter une deuxième requête d'autorisation.
    """
    # Vérification d'autorisation (évite une requête redondante si _conv fourni)
    if _conv is None:
        if get_conversation(db, conversation_id, owner_id, mode=mode) is None:
            return []
    elif _conv.id != conversation_id or _conv.owner_id != owner_id or _conv.mode != mode:
        return []
    # Fetch only MAX_HISTORY_MESSAGES + 1 rows from the tail — no full scan.
    # +1 ensures we can trim a lone leading assistant without running out of messages.
    fetch_count = MAX_HISTORY_MESSAGES + 1
    stmt = (
        select(ChatMessage).where(ChatMessage.conversation_id == conversation_id).order_by(ChatMessage.sequence.desc()).limit(fetch_count)
    )
    window = list(db.execute(stmt).scalars())[::-1]  # reverse to ascending order
    # Trim leading assistant message (broken pair from slicing).
    while window and window[0].role == "assistant":
        window = window[1:]
    # Enforce parity: never send an odd number of history messages to the LLM.
    while len(window) % 2 != 0:
        window = window[1:]
    return window
def _next_sequence(db: Session, conversation_id: str) -> int:
    """Retourne le prochain numéro de séquence disponible (0-based)."""
    stmt = select(func.max(ChatMessage.sequence)).where(ChatMessage.conversation_id == conversation_id)
    max_seq = db.execute(stmt).scalar()
    return 0 if max_seq is None else int(max_seq) + 1
def _derive_title(text: str) -> str:
    """Dérive un titre déterministique du premier message utilisateur."""
    normalized = " ".join(text.split())  # collapse whitespace
    return normalized[:_TITLE_MAX_LEN] if normalized else "Nouvelle conversation"
def add_turn(
    db: Session,
    *,
    conversation_id: str,
    owner_id: str,
    user_content: str,
    assistant_content: str,
    model: str,
    request_id: str | None = None,
    artifact_names: list[str] | None = None,
    audit_details: dict | None = None,
    mode: ConversationMode = "execution",
) -> tuple[ChatMessage, ChatMessage]:
    """Insère un tour complet (user + assistant) dans une transaction atomique.

    Si ``request_id`` est déjà présent dans la conversation, les messages
    existants sont retournés sans duplication (protection des retries).

    ``artifact_names`` est la liste des noms de fichiers bureautiques générés
    pour ce tour (ex. ``["rapport_controle_20260915_183802.docx"]``).
    Elle est persistée en JSON sur le message assistant.

    Raises:
        ValueError: Si la conversation est introuvable ou n'appartient pas au
            propriétaire.
        IntegrityError: En cas de conflit de séquence (double envoi concurrent).
    """
    conv = get_conversation(db, conversation_id, owner_id, mode=mode)
    if conv is None:
        raise ValueError(f"Conversation '{conversation_id}' introuvable.")
    # --- Déduplication par request_id ---
    if request_id:
        stmt = select(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.request_id == request_id,
            ChatMessage.role == "user",
        )
        existing_user = db.execute(stmt).scalar_one_or_none()
        if existing_user is not None:
            seq_asst = existing_user.sequence + 1
            # Verify role explicitly to guard against disrupted sequences.
            stmt_asst = select(ChatMessage).where(
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.sequence == seq_asst,
                ChatMessage.role == "assistant",  # explicit role guard
            )
            existing_asst = db.execute(stmt_asst).scalar_one_or_none()
            if existing_asst is not None:
                return existing_user, existing_asst
            # Assistant not found (disrupted sequence) — fall through to re-insert.
    now = dt.datetime.now(dt.UTC)
    seq_user = _next_sequence(db, conversation_id)
    seq_asst = seq_user + 1
    user_msg = ChatMessage(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        sequence=seq_user,
        role="user",
        content=user_content,
        model=None,
        request_id=request_id,
        created_at=now,
    )
    asst_msg = ChatMessage(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        sequence=seq_asst,
        role="assistant",
        content=assistant_content,
        model=model,
        request_id=None,
        created_at=now,
    )
    if artifact_names:
        asst_msg.artifact_names = artifact_names
    if audit_details is not None:
        if audit_details.get("version") != "audit-chat-evidence@1":
            raise ValueError("invalid audit evidence version")
        asst_msg.audit_details_json = json.dumps(audit_details, ensure_ascii=False, allow_nan=False)
    db.add(user_msg)
    db.add(asst_msg)
    # Premier tour → dériver le titre.
    if seq_user == 0:
        conv.title = _derive_title(user_content)
    # Toujours mettre à jour updated_at.
    conv.updated_at = now
    conv.model = model
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise
    db.refresh(user_msg)
    db.refresh(asst_msg)
    return user_msg, asst_msg
# ---------------------------------------------------------------------------
# Helpers de projection (résumé + aperçu) — sans N+1
# ---------------------------------------------------------------------------
def build_summaries(
    convs: list[ChatConversation],
    db: Session,
) -> list[dict]:
    """Construit les dicts de résumé pour ``ChatConversationSummary`` en 2 requêtes.

    Au lieu d'émettre 2 requêtes par conversation, agrège COUNT et le
    contenu du dernier message avec des sous-requêtes corrélées.
    """
    if not convs:
        return []
    conv_ids = [c.id for c in convs]
    # --- Comptage par conversation ---
    count_stmt = (
        select(ChatMessage.conversation_id, func.count().label("cnt"))
        .where(ChatMessage.conversation_id.in_(conv_ids))
        .group_by(ChatMessage.conversation_id)
    )
    count_map: dict[str, int] = {row.conversation_id: row.cnt for row in db.execute(count_stmt)}
    # --- Dernier message par conversation (MAX sequence) ---
    max_seq_sub = (
        select(ChatMessage.conversation_id, func.max(ChatMessage.sequence).label("max_seq"))
        .where(ChatMessage.conversation_id.in_(conv_ids))
        .group_by(ChatMessage.conversation_id)
        .subquery()
    )
    last_msg_stmt = select(ChatMessage).join(
        max_seq_sub,
        (ChatMessage.conversation_id == max_seq_sub.c.conversation_id) & (ChatMessage.sequence == max_seq_sub.c.max_seq),
    )
    preview_map: dict[str, str] = {}
    for msg in db.execute(last_msg_stmt).scalars():
        text = " ".join(msg.content.split())
        preview_map[msg.conversation_id] = text[:_PREVIEW_MAX_LEN]
    return [
        {
            "id": c.id,
            "run_id": c.run_id,
            "control_id": c.control_id,
            "title": c.title,
            "model": c.model,
            "created_at": c.created_at,
            "updated_at": c.updated_at,
            "message_count": count_map.get(c.id, 0),
            "preview": preview_map.get(c.id, ""),
            "assistant_version": c.assistant_version,
            "can_send": c.can_send_reason is None,
            "can_send_reason": c.can_send_reason,
        }
        for c in convs
    ]
# Keep backward-compatible single-conversation helper (used internally only).
def build_summary(conv: ChatConversation, db: Session) -> dict:
    """Construit un dict de résumé pour une seule conversation."""
    result = build_summaries([conv], db)
    return result[0] if result else {}
