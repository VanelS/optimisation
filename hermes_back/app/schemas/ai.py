"""Schémas Pydantic pour les endpoints IA (génération SQL et chatbot contextuel)."""
from __future__ import annotations
import datetime as _dt
from typing import Annotated, Any, Literal
from pydantic import BaseModel, Field, field_validator
class ColumnMeta(BaseModel):
    """Métadonnées d'une colonne source."""
    name: str
    type: str = "str"
class SourceMetaSchema(BaseModel):
    """Métadonnées d'une source de données envoyées au LLM pour le contexte."""
    alias: str
    columns: list[ColumnMeta]
    sample: list[list[Any]] = Field(default_factory=list)
    row_count: int | None = None
class SqlGenRequest(BaseModel):
    """Corps de la requête POST /api/ai/sql-gen."""
    business_spec: str = Field(
        ...,
        min_length=10,
        description="Description en langage naturel des règles métier à implémenter.",
    )
    sources: list[SourceMetaSchema] = Field(
        ...,
        min_length=1,
        description="Métadonnées des sources disponibles (colonnes + aperçu).",
    )
    identity_columns: list[str] = Field(
        default_factory=list,
        description="Colonnes clés identifiant une anomalie (ex: ['section']).",
    )
    control_id: str = Field(
        default="control",
        description="Identifiant du contrôle — utilisé pour nommer la sql_ref.",
    )
class SqlGenResponse(BaseModel):
    """Réponse de POST /api/ai/sql-gen."""
    id: str
    sql_query: str
    sql_ref: str
    is_stub: bool
    generated_at: str
class GeneratedSqlRead(BaseModel):
    """Représentation complète d'une entrée ``generated_sql_queries`` pour les GET."""
    id: str
    sql_ref: str
    control_id: str
    sql_query: str
    business_spec: str
    generated_by: str
    is_stub: bool
    generated_at: _dt.datetime
    model_config = {"from_attributes": True}
class GeneratedSqlListSchema(BaseModel):
    """Réponse paginée de GET /api/ai/sql-gen."""
    total: int
    items: list[GeneratedSqlRead]
    limit: int
    offset: int
# ---------------------------------------------------------------------------
# Chatbot contextuel — POST /api/ai/chat
# ---------------------------------------------------------------------------
# Clé publique d'un modèle du catalogue (câblé ou ajouté dans la console d'administration) ;
# son existence et son activation sont vérifiées à l'appel, pas par le schéma.
ChatModelKey = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")]
class ChatModel(BaseModel):
    """Modèle de chat exposé au frontend, sans identifiant technique."""
    key: ChatModelKey
    label: str
class ChatModelsResponse(BaseModel):
    """Catalogue des modèles de chat disponibles."""
    models: list[ChatModel]
    default_model: ChatModelKey
class ChatMessage(BaseModel):
    """Un tour de conversation (user ou assistant)."""
    role: Literal["user", "assistant"]
    content: str
class ChatRequest(BaseModel):
    """Corps de la requête POST /api/ai/chat.

    Le contexte est sérialisé côté front à partir des données de la page
    (exécution, résumé règles, résumé sections). L'historique est stateless :
    le front renvoie la liste complète des tours précédents à chaque envoi.
    """
    run_id: str = Field(..., description="Identifiant du run concerné (pour traçabilité).")
    model: ChatModelKey = Field(..., description="Clé publique du modèle à utiliser.")
    context: str = Field(..., min_length=1, description="Texte structuré représentant les résultats de l'exécution.")
    history: list[ChatMessage] = Field(default_factory=list, description="Tours de conversation précédents.")
    question: str = Field(..., min_length=1, description="Question posée par l'utilisateur.")
class ChatResponse(BaseModel):
    """Réponse du chatbot (legacy stateless, conservée pour compatibilité).

    La réponse enrichie avec persistance est ``ChatResponseV2``.
    """
    answer: str
    model: ChatModelKey
# ---------------------------------------------------------------------------
# Conversation persistée — CRUD
# ---------------------------------------------------------------------------
class ChatConversationCreate(BaseModel):
    """Corps de la requête POST /api/ai/chat/conversations."""
    run_id: str = Field(..., min_length=1, max_length=120)
    control_id: str | None = Field(default=None, max_length=120)
    model: ChatModelKey
class ChatMessageRead(BaseModel):
    """Un message tel que renvoyé par GET /conversations/{id}.

    ``artifacts`` est peuplé par la couche API à partir de
    ``ChatMessage.artifact_names`` et du répertoire de l'exécution.
    Le champ n'est pas présent sur le modèle ORM : il est injecté
    après validation via ``model_validate``.
    """
    id: str
    conversation_id: str
    sequence: int
    role: Literal["user", "assistant"]
    content: str
    model: ChatModelKey | None = None
    created_at: _dt.datetime
    artifacts: list[ChatArtifact] = Field(default_factory=list)
    audit_details: dict[str, Any] | None = None
    # Optionnel et rétro-compatible : vrai quand les preuves d'audit référencées par
    # ce message ne sont plus disponibles (publication absente ou purgée).
    audit_evidence_unavailable: bool | None = None
    model_config = {"from_attributes": True}
class ChatArtifact(BaseModel):
    """Artefact bureautique téléchargeable associé au run de la conversation."""
    name: str
    size: int
    media_type: Literal["docx", "pdf", "pptx", "xlsx", "csv"]
class ChatConversationSummary(BaseModel):
    """Résumé d'une conversation dans la liste (sans messages détaillés)."""
    id: str
    run_id: str
    control_id: str | None
    title: str
    model: ChatModelKey
    created_at: _dt.datetime
    updated_at: _dt.datetime
    message_count: int
    preview: str  # Texte du dernier message tronqué
    # Champs V1 (None pour les conversations pré-V1)
    assistant_version: str | None = None
    can_send: bool = True
    can_send_reason: str | None = None
    model_config = {"from_attributes": True}
class ChatConversationDetail(BaseModel):
    """Conversation complète avec tous ses messages."""
    id: str
    run_id: str
    control_id: str | None
    title: str
    model: ChatModelKey
    created_at: _dt.datetime
    updated_at: _dt.datetime
    messages: list[ChatMessageRead]
    # Champs V1 (None pour les conversations pré-V1)
    assistant_version: str | None = None
    source_run_id: str | None = None
    can_send: bool = True
    can_send_reason: str | None = None
    model_config = {"from_attributes": True}
class ChatConversationList(BaseModel):
    """Réponse paginée de GET /api/ai/chat/conversations."""
    items: list[ChatConversationSummary]
    total: int
    limit: int
    offset: int
# ---------------------------------------------------------------------------
# Chat avec persistance — POST /api/ai/chat (V2)
# ---------------------------------------------------------------------------
class ChatRequestV2(BaseModel):
    """Corps du nouvel endpoint POST /api/ai/chat avec persistance.

    Le client ne fournit plus ``run_id`` ni ``history`` : ils sont rechargés
    depuis la conversation persistée côté serveur.
    """
    conversation_id: str = Field(..., min_length=36, max_length=36)
    model: ChatModelKey
    context: str = Field(..., min_length=1, max_length=200_000)
    question: str = Field(..., min_length=1, max_length=4_000)
    # UUID fourni par le client pour dépliquer les retries HTTP.
    request_id: str | None = Field(default=None, max_length=36)
    mode: Literal["contextuel", "audit"] = "contextuel"
    @field_validator("question")
    @classmethod
    def question_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("La question ne peut pas être vide ou composée uniquement d'espaces.")
        return v
class ChatResponseV2(BaseModel):
    """Réponse de POST /api/ai/chat avec persistance."""
    conversation_id: str
    answer: str
    model: ChatModelKey
    user_message: ChatMessageRead
    assistant_message: ChatMessageRead
    artifacts: list[ChatArtifact] = Field(default_factory=list)
    # Champs V1 — état de la conversation après le tour
    can_send: bool = True
    can_send_reason: str | None = None
# ---------------------------------------------------------------------------
# Chat context — GET /api/executions/{run_id}/chat-context
# ---------------------------------------------------------------------------
class ChatContextKpi(BaseModel):
    """KPI globaux du jeu de données section_setting."""
    total_sections: int
    n_ok: int
    n_ko: int
    n_pending: int
    conformity_pct: float
class ChatContextAreaBreakdown(BaseModel):
    """Ventilation par zone géographique."""
    area: str
    total: int
    n_ko: int
    n_ok: int
    n_pending: int
class ChatContextServiceBreakdown(BaseModel):
    """Ventilation par service."""
    service: str
    total: int
    n_ko: int
class ChatContextManagerBreakdown(BaseModel):
    """Ventilation par responsable d'unité."""
    manager: str
    total: int
    n_ko: int
class ChatContextRuleBreakdown(BaseModel):
    """Ventilation par règle de contrôle."""
    rule: str
    n_ko: int
    pct_ko: float
class ChatContextSectionCompact(BaseModel):
    """Représentation compacte d'une section pour le contexte LLM."""
    code: str
    status: str
    n_ko: int
    n_pending: int
    area: str
    service: str
    unit_mgr: str
    section_mgr: str
    ko_rules: list[str]
class ChatContextSummary(BaseModel):
    """Réponse de GET /api/executions/{run_id}/chat-context."""
    kpi: ChatContextKpi
    by_area: list[ChatContextAreaBreakdown]
    by_service: list[ChatContextServiceBreakdown]
    by_unit_manager: list[ChatContextManagerBreakdown]
    by_rule: list[ChatContextRuleBreakdown]
    sections_compact: list[ChatContextSectionCompact]
    sections_total: int
    sections_truncated: bool
