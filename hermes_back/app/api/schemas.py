"""Corps de requête et de réponse de l'API. Module PUR.
Les modèles sont ici et non dans les modules de routes pour une raison précise : ils
définissent le CONTRAT avec le front, et un contrat éparpillé sur cinq fichiers
diverge. `extra="forbid"` partout — une faute de frappe dans une clé de requête doit
être un 422, pas un champ silencieusement ignoré.
Règle de nommage :
  *Request  — payload entrant (POST/PUT/PATCH)
  *Response — payload sortant (GET/POST)
  *Read     — alias sémantique pour les lectures (schémas de domaine)
"""
import json
from datetime import date
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator
from app.main_pipeline_control.models.control_params import Identifier
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import ExpressionError, validate_expression
class Body(BaseModel):
    """Refuse tout champ inconnu."""
    model_config = ConfigDict(extra="forbid")
class HealthResponse(Body):
    """`GET /api/health` — identité et état du suivi.
    `name` est là pour le front : la charte interdit d'écrire le nom du projet en
    dur, et un front TypeScript n'a pas d'autre accès à `[project].name`.
    """
    name: str
    version: str
    mlflow_tracking: bool
    mlflow_traces: bool
    mlflow_tracking_uri: str
    warnings: list[str] = Field(default_factory=list)
class SourceReadOptions(Body):
    """Lecture d'une source CSV choisie au lancement (aperçu du fichier) ; None garde la valeur du contrôle."""
    separator: Literal[",", ";", "\t", "|"] | None = None
    encoding: Literal["utf-8", "utf-8-sig", "latin-1", "cp1252"] | None = None
class ExecutionRequest(Body):
    """Corps de `POST /api/controls/{id}/executions`.
    Le mapping des sources est OBLIGATOIRE et refusé en 422 si les clés ne
    correspondent pas exactement à celles déclarées (§11.1). Un défaut silencieux
    ferait tourner le contrôle sur une source manquante.
    """
    sources: dict[Identifier, str] = Field(min_length=1)
    version: str | None = None
    rules_source: Literal["mapping", "inline"] | None = None
    control_date: str | None = Field(
        default=None,
        description="Date métier du contrôle (ISO-8601, ex. 2026-06-30). Distincte de la date d'exécution.",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    period_key: str | None = Field(
        default=None,
        description="Clé de période de l'occurrence (ex. 2026-09, 2026-W41).",
    )
    source_options: dict[Identifier, SourceReadOptions] = Field(default_factory=dict)
    """Séparateur ou encodage choisis pour une source ; tracés dans l'historique du run."""
class ExecutionAccepted(Body):
    """Réponse 202 : un accusé, jamais un résultat."""
    run_id: str
    control_id: str
    control_version: str
    status: str
    warnings: list["RerunIssue"] = Field(default_factory=list)
# ---------------------------------------------------------------------------
# Planning — données de planification du contrôle
# ---------------------------------------------------------------------------
class PlanningStep(Body):
    """Une étape du planning d'un contrôle."""
    id: str
    """Identifiant unique de l'étape (UUID)."""
    name: str = Field(min_length=1, max_length=200)
    """Nom de l'étape (ex : Collecte des données)."""
    responsible: str | None = None
    """Responsable de l'étape (ex : H. Tanaka)."""
    responsible_id: str | None = None
    """Identifiant (sub) du responsable de l'étape."""
    responsable_id: str | None = None
    """Alias rétro-compatible pour l'identifiant sub."""
    responsable: str | None = None
    """Alias rétro-compatible pour responsible."""
    start_date: str | None = Field(
        default=None,
        description="Date de début (ISO-8601, ex. 2026-10-01).",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    end_date: str | None = Field(
        default=None,
        description="Date de fin (ISO-8601, ex. 2026-10-05).",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    status: Literal["pending", "in_progress", "done", "blocked"] = "pending"
    """Statut de l'étape."""
    trigger: Literal["data_collection", "execution", "anomaly_review", "remediation", "validation", "closure"] | None = None
    """Déclencheur d'avancement automatique de l'étape."""
    @model_validator(mode="after")
    def validate_dates(self) -> "PlanningStep":
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError(f"La date de début ({self.start_date}) doit être antérieure ou égale à la date de fin ({self.end_date})")
        return self
class Planning(Body):
    """Données de planification d'un contrôle."""
    start_date: str | None = Field(
        default=None,
        description="Date de début du contrôle (ISO-8601).",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    end_date: str | None = Field(
        default=None,
        description="Date de fin du contrôle (ISO-8601).",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    category: str | None = None
    """Catégorie du contrôle (ex : Arrêté mensuel)."""
    steps: list[PlanningStep] = Field(default_factory=list)
    """Étapes du planning."""
    @model_validator(mode="after")
    def validate_planning(self) -> "Planning":
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError(
                f"La date de début globale ({self.start_date}) doit être antérieure ou égale à la date de fin globale ({self.end_date})"
            )
        step_ids = [step.id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("Les identifiants d'étapes (id) doivent être uniques dans le planning")
        return self
class UpdatePlanningRequest(Body):
    """`PUT /api/controls/{id}/planning` — mise à jour du planning et du niveau de risque."""
    risk_level: Literal["bas", "moyen", "élevé", "critique"] | None = None
    """Niveau de risque du contrôle."""
    planning: Planning | None = None
    """Données de planification."""
    make_champion: bool = True
    """Promouvoir la nouvelle version en champion."""
class UpdateDescriptionRequest(Body):
    """`PUT /api/controls/{id}/description` — description métier affichée dans l'onglet principal."""
    description: str = Field(max_length=4000)
    """Texte libre ; vide pour effacer la description."""
    make_champion: bool = True
    """Promouvoir la nouvelle version en champion."""
class ControlSummary(Body):
    """Une ligne de `GET /api/controls`.
    `source_names` évite au front d'ouvrir la définition pour savoir quels fichiers
    demander à l'utilisateur (§11.2 écran 3).
    """
    control_id: str
    label: str
    champion: str | None
    versions: list[str]
    source_names: list[str] = Field(default_factory=list)
    optional_source_names: list[str] = Field(default_factory=list)
    last_execution: dict[str, Any] | None = None
    # ── Champs maquette ───────────────────────────────────────────────────
    manager: str | None = None
    """Responsable du contrôle (ex : H. Tanaka)."""
    section_code: str | None = None
    """Code section affiché dans la colonne Section (ex : SEC-C02)."""
    kure_status: Literal["Open", "In review", "Closed"] | None = None
    """Statut du cas de suivi KURE associé, s'il existe."""
    periodicity: str | None = None
    """Périodicité du contrôle (monthly, quarterly, semi-annual, annual)."""
    source_modes: dict[str, str] = Field(default_factory=dict)
    """Mode de chaque source (xlsx, csv, dset, bdd) — pour guider l'UI upload."""
    source_sheets: dict[str, str | None] = Field(default_factory=dict)
    """Feuille déclarée par source — permet au front de passer le paramètre `sheet` lors de l'upload d'un .xlsb."""
    # ── Champs planning ───────────────────────────────────────────────────
    risk_level: Literal["bas", "moyen", "élevé", "critique"] | None = None
    """Niveau de risque du contrôle."""
    planning: Planning | None = None
    # ── Fiche du contrôle (onglet principal) ──────────────────────────────
    description: str | None = None
    """Description métier ; None si le document n'en a pas."""
    owner: str | None = None
    """Propriétaire déclaré dans le document."""
    created_at: str | None = None
    """Date de création déclarée dans le document."""
class HistoryEventResponse(Body):
    event_id: str
    correlation_id: str
    control_id: str
    run_id: str | None = None
    parent_run_id: str | None = None
    control_version: str | None = None
    action_type: str
    occurred_at: str
    author: str
    origin: Literal["user", "system"]
    result: str
    description: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    provenance: str
class HistoryResponse(Body):
    events: list[HistoryEventResponse]
    next_cursor: str | None = None
    coverage_start: str | None = None
    coverage_warning: str | None = None
    """Données de planification du contrôle."""
class ValidateSourceRequest(Body):
    """Corps de `POST /api/controls/{id}/validate-source`.
    Le fichier a déjà été uploadé via `POST /api/inputs`.
    Cet endpoint vérifie que le fichier est compatible avec la source déclarée.
    """
    source_name: str
    filename: str
    version: str | None = Field(default=None, pattern=r"^v\d{3}$")
    rules_source: Literal["mapping", "inline"] | None = None
class PreviewSourceRequest(Body):
    """Corps de `POST /api/controls/{id}/preview-source` : premières lignes d'un fichier déjà uploadé."""
    source_name: str
    filename: str
    version: str | None = Field(default=None, pattern=r"^v\d{3}$")
    separator: Literal[",", ";", "\t", "|"] | None = None
    """CSV : None = séparateur détecté, à défaut celui déclaré par la source."""
    encoding: Literal["utf-8", "utf-8-sig", "latin-1", "cp1252"] | None = None
class SourcePreviewResponse(Body):
    """Ce que l'ingestion lira : colonnes et premières lignes, en texte brut."""
    mode: Literal["csv", "xlsx", "dset"]
    columns: list[str]
    rows: list[list[str | None]]
    truncated: bool = False
    sheet: str | None = None
    separator: str | None = None
    detected_separator: str | None = None
    declared_separator: str | None = None
    encoding: str | None = None
class ImportCategorizationMappingRequest(Body):
    """Corps de `POST /api/controls/{id}/categorization-rules/import[/preview]` : fichier de mapping déjà uploadé."""
    filename: str = Field(min_length=1)
    rules_digest: str | None = None
    """Import : empreinte rendue par l'aperçu ; 409 si le fichier compile autrement depuis."""
    make_champion: bool = False
    """Import : promouvoir la nouvelle version (manager ou admin)."""
    mode: Literal["replace", "merge"] = "replace"
    """`replace` : les règles du fichier remplacent celles de la champion (défaut, comportement d'origine).
    `merge` : elles s'y ajoutent ou les mettent à jour ; aucune règle de la champion n'est supprimée."""
class ExportCategorizationRulesRequest(Body):
    """Corps de `POST /api/controls/{id}/categorization-rules/export` : les règles à exporter (toutes si absent)."""
    rule_ids: list[int] | None = None
    version: str | None = None
    """Version dont les règles sont exportées (la champion si absent)."""
class CategorizationImportPreview(Body):
    """Règles après import, et leur écart avec la champion. Rien n'est enregistré."""
    filename: str
    champion: str | None
    rule_count: int
    """Nombre de règles lues dans le fichier."""
    rules_digest: str
    rules: list[dict[str, Any]]
    """Les règles telles qu'elles seront enregistrées (en fusion : celles de la champion comprises)."""
    diff: dict[str, Any]
    """`added`, `changed`, `removed` (rule_id), `unchanged` et `kept` (nombres), `details` (avant / après par règle)."""
    macro_categories: list[str] = Field(default_factory=list)
    criteria_columns: list[dict[str, Any]] = Field(default_factory=list)
    mode: Literal["replace", "merge"] = "replace"
    result_count: int = 0
    """Nombre de règles de la version qui serait enregistrée."""
    source_version: str | None = None
    """Version d'où vient le fichier, quand il a été exporté depuis l'application."""
    source_outdated: bool = False
    """Le fichier a été exporté d'une autre version que la champion actuelle : ses règles ont pu changer depuis."""
class RerunSourceChoice(Body):
    """One explicit selection; filename is an upload reference, never a historical override."""
    action: Literal["reuse", "replace", "remove"]
    filename: str | None = Field(default=None, min_length=1)
    @model_validator(mode="after")
    def check_replacement(self) -> "RerunSourceChoice":
        if (self.action == "replace") != (self.filename is not None):
            raise ValueError("filename is required only for replacement")
        return self
class RerunRequest(Body):
    """POST rerun confirmation. Date is required but nullable; control/version come from the parent."""
    idempotency_key: UUID
    context_token: str = Field(pattern=r"^[a-f0-9]{64}$")
    control_date: str | None = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    sources: dict[Identifier, RerunSourceChoice]
    acknowledged_warnings: list[str] = Field(default_factory=list)
    rules_source: Literal["mapping", "inline"] | None = None
    @field_validator("control_date")
    @classmethod
    def valid_date(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)
        return value
class RerunIssue(Body):
    code: str
    message: str
    source_name: str | None = None
    requires_acknowledgement: bool = False
class RerunSourceContext(Body):
    source_name: str
    required: bool
    mode: str
    sheet: str | None = None
    required_sheets: list[str] = Field(default_factory=list)
    physical_source: str
    historical_selected: bool
    filename: str | None = None
    state: Literal["available", "missing", "changed", "unverifiable"]
    historical_sha256: str | None = None
    current_sha256: str | None = None
    reason: str | None = None
class RerunContextResponse(Body):
    """GET preparation. Source blockers are repairable by replacement or optional removal."""
    parent_run_id: str
    control_id: str
    control_version: str
    control_date: str | None
    context_token: str
    sources: list[RerunSourceContext]
    blockers: list[RerunIssue]
    warnings: list[RerunIssue]
    execution_manifest: dict[str, Any] | None = None
    rules_source: Literal["mapping", "inline"] | None = None
    replay_available: bool = False
class ValidateSourceResponse(Body):
    """Résultat de la validation d'une source.
    `ok` est False dès qu'une erreur bloquante est présente (taille, feuilles
    manquantes, fichier vide). Les `warnings` sont non bloquants.
    """
    ok: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    sheets_found: list[str] = Field(default_factory=list)
    sheets_required: list[str] = Field(default_factory=list)
    size_mb: float = 0.0
    n_rows: int | None = None
class RuleSummary(Body):
    """Agrégat par règle pour `GET /api/executions/{run_id}/rules-summary`.
    `expected_value` est construit depuis les conditions de la règle champion ;
    `current_value` est extrait du champ `control_detail` des lignes KO.
    """
    rule_name: str
    n_ok: int
    n_ko: int
    n_total: int
    pct_ko: float
    expected_value: str | None = None
    """Libellé humain de la condition attendue."""
    current_value: str | None = None
    """Valeur constatée la plus fréquente parmi les lignes KO."""
    description: str | dict[str, str] | None = None
    """Description rédigée de la règle (chaîne, ou {"fr": …, "en": …}), lue dans la version exécutée."""
    columns: list[str] = Field(default_factory=list)
    """Colonnes que la règle teste, lues dans la version exécutée : le lien vers l'origine de ses anomalies."""
class ControlCreateRequest(Body):
    """`POST /api/controls` — le document complet, sans son numéro de version.
    `version` n'est PAS accepté : il est dérivé du nom de fichier écrit par le
    magasin. L'accepter le ferait vivre en double, et c'est exactement le défaut que
    §6.1 corrige.
    """
    control_id: Identifier
    definition: dict[str, Any]
class ControlVersionRequest(Body):
    """`POST /api/controls/{id}/versions` — nouvelle version + bascule CHAMPION."""
    definition: dict[str, Any]
    make_champion: bool = True
class ControlVersionResponse(Body):
    """Le numéro créé, et s'il est devenu champion."""
    control_id: str
    version: str
    is_champion: bool
class ReferenceTablesResponse(Body):
    """GET /api/controls/{id}/reference-tables — les tables de la version champion."""
    control_id: str
    version: str | None
    """Version dont viennent les tables : c'est la base à renvoyer à l'enregistrement."""
    tables: dict[str, list[dict[str, str]]]
    sheets: dict[str, list[str]]
    """Colonnes de chaque feuille, dans l'ordre d'affichage."""
    stored: bool
    """Faux tant qu'aucune table n'est enregistrée : le paramétrage vient encore d'un fichier."""
class ReferenceTablesPreview(Body):
    """Résultat d'un import ou d'une proposition : rien n'est enregistré."""
    base_version: str | None
    tables: dict[str, list[dict[str, str]]]
    diff: list[dict[str, Any]]
    errors: list[str]
class ReferenceTablesSaveRequest(Body):
    """POST /api/controls/{id}/reference-tables — enregistre une nouvelle version du contrôle."""
    tables: dict[str, list[dict[str, str]]]
    base_version: str | None = None
    make_champion: bool = True
    reason: str | None = Field(default=None, max_length=500)
    """Motif ou origine de la demande de modification, conservé dans l'historique."""
class SetChampionRequest(Body):
    """PUT /api/controls/{id}/champion — bascule du champion."""
    version: str
class ToggleRulesRequest(Body):
    """Noms des règles à activer. Toute règle absente de la liste est désactivée."""
    enabled_rules: list[str]
    make_champion: bool = False
class ResolveRequest(Body):
    """`POST /api/controls/{id}/resolve` — PAYANT.
    Les classeurs sont fournis par source : l'agent a besoin du fichier réel, une
    résolution « à vide » n'aurait aucun sens.
    """
    sources: dict[Identifier, str] = Field(min_length=1)
    version: str | None = None
class ResolveResponse(Body):
    """Le numéro de version CRÉÉE, et ce que la résolution a coûté.
    Le coût est rendu à l'appelant et pas seulement journalisé : l'UI doit pouvoir
    l'afficher, sinon la dépense reste invisible de là où on la déclenche.
    """
    control_id: str
    version: str
    cost_eur: float
    sources: dict[str, dict[str, Any]]
class DryRunRequest(Body):
    """`POST /api/controls/{id}/dry-run` — exécution à blanc sur échantillon."""
    sources: dict[Identifier, str] = Field(min_length=1)
    version: str | None = None
    sample_rows: int = Field(default=50, ge=1, le=1000)
    rules_source: Literal["mapping", "inline"] | None = None
    source_options: dict[Identifier, SourceReadOptions] = Field(default_factory=dict)
class DryRunResponse(Body):
    """Ce qu'un dry-run apprend : les colonnes vues, et les manquantes.
    Ces deux vérifications ne peuvent PAS se faire au build : elles exigent la
    donnée (§6.3). Le dry-run est le seul endroit où elles sont possibles avant une
    vraie exécution.
    """
    control_id: str
    version: str
    n_rows_sampled: int
    columns: list[str]
    missing_rule_columns: list[str]
    missing_identity_columns: list[str]
    ok: bool
class TemplateResponse(Body):
    """Réponse d'upload : ce que le template attend, rendu à l'utilisateur."""
    template_id: str
    version: str
    report_format: Literal["pdf", "docx"]
    sha256: str
    placeholders: list[str]
class SectionRuleResult(Body):
    """Résultat d'une règle pour une section donnée."""
    rule_name: str
    status: str  # "ok" | "ko" | "pending"
    n_ko: int
    detail: str | None = None  # valeur constatée la plus fréquente
class SectionSummary(Body):
    """Résumé par section : résultat de chaque règle pour cette section.
    Fourni par ``GET /api/executions/{run_id}/sections-summary``.
    ``identity`` reprend les colonnes d'identité (ex : ``{"section_code": "PA04A"}``).
    ``rules`` liste une entrée par règle, même celles sans anomalie.
    ``unit_manager`` et ``section_manager`` sont extraits du parquet (colonnes
    ``unit_mgr_actual`` / ``section_mgr_actual`` produites par la transformation
    section_setting).
    ``service_actual`` et ``service_expected`` correspondent aux colonnes
    ``service_actual`` / ``service_expected`` du parquet (CMF, CMFR, HP, PnL-BS-PA…).
    ``area`` correspond à la colonne ``area`` du parquet (Paris, APAC, NY, EMEA…).
    """
    identity: dict[str, Any]
    identity_key: str
    rules: list[SectionRuleResult]
    n_ko_total: int
    unit_manager: str | None = None
    section_manager: str | None = None
    # ── Périmètre métier (section_setting uniquement) ──────────────────────
    service_actual: str | None = None
    service_expected: str | None = None
    area: str | None = None
class ArtifactEntry(Body):
    """Une entrée de `GET /api/executions/{run_id}/artifacts`."""
    name: str
    path: str
    size: int | None = None
    is_dir: bool = False
class RunSourceEntry(Body):
    """Une source de `GET /api/executions/{run_id}/sources` : le fichier lu par le run et son empreinte.
    `available` : le fichier peut encore être téléchargé tel que le run l'a lu (empreinte vérifiée).
    """
    name: str
    filename: str
    size_bytes: int | None = None
    sha256: str | None = None
    available: bool = False
class PerimetersRegenerated(Body):
    """Réponse de `POST /api/executions/{run_id}/perimeters` : le classeur des périmètres réécrit."""
    file: str
class RowSource(Body):
    """Où retrouver la ligne dans le classeur d'origine.
    `row` est le numéro de ligne DANS le classeur, pas l'index du DataFrame : c'est
    la seule des deux valeurs avec laquelle un contrôleur peut ouvrir le fichier et
    tomber sur la bonne cellule.
    """
    name: str | None = None
    sheet: str | None = None
    row: int | None = None
class RowDisposition(Body):
    """La disposition active portée par une ligne, si elle a déjà été jugée."""
    judgment: str
    author: str | None = None
    date: str | None = None
class JudgedRow(Body):
    """Une ligne jugée, réduite à ce que l'écran de jugement demande (§11.2 écran 5)."""
    identity_key: str | None = None
    identity: dict[str, Any] = Field(default_factory=dict)
    source: RowSource
    control_status: str | None = None
    control_rule: str | None = None
    control_detail: str | None = None
    disposition: RowDisposition | None = None
class RowsPageResponse(Body):
    """Une page de lignes jugées.
    `identity_columns` accompagne les lignes plutôt que d'être devinée du premier
    `identity` rencontré : sur une page vide — un contrôle sans aucun ko, le cas
    qu'on espère — le front n'aurait aucune colonne à afficher en en-tête.
    """
    run_id: str
    control_id: str
    control_version: str
    identity_columns: list[str]
    total: int
    limit: int
    offset: int
    rows: list[JudgedRow]
class DispositionRequest(Body):
    """`POST /api/executions/{run_id}/rows/{identity_key}/disposition` **[R2]**.
    `reason` est obligatoire et non vide : une exception sans motif est
    inexploitable en revue, et c'est précisément ce document qu'un auditeur demande.
    """
    rule_name: str = Field(min_length=1, max_length=120)
    judgment: Literal["accepted", "rejected", "to_follow"]
    reason: str = Field(min_length=1, max_length=2000)
    author: str = Field(min_length=1, max_length=200)
    reason_category: Literal["incorrect_data", "obsolete_rule", "authorised_exception"] | None = None
    """Pourquoi : la donnée est fausse, la règle n'est plus à jour, ou l'écart est une exception autorisée."""
class DispositionResponse(Body):
    """Une disposition active."""
    disposition_id: str
    control_id: str
    identity_key: str
    rule_name: str
    judgment: str
    reason: str
    author: str
    created_at: str
    revoked_at: str | None = None
    control_version_at_disposition: str
    run_id_at_disposition: str
    valid_from_period: str | None = None
    valid_until_period: str | None = None
    reason_category: str | None = None
# ---------------------------------------------------------------------------
# Règles de catégorisation — CRUD + toggle
# ---------------------------------------------------------------------------
class CategorizationCondition(Body):
    """Une condition atomique d'une règle de catégorisation."""
    column: str
    op: str  # eq, in, not_in, contains, starts_with
    value: Any
class CategorizationExpressionCondition(Body):
    """Condition AST versionnée, distincte du contrat legacy."""
    expression_version: Literal[1]
    expression: dict[str, Any]
    @field_validator("expression_version", mode="before")
    @classmethod
    def validate_version(cls, value: Any) -> Any:
        if type(value) is not int or value != 1:
            raise ValueError("expression_version must be integer 1")
        return value
    @field_validator("expression")
    @classmethod
    def validate_ast(cls, value: dict[str, Any]) -> dict[str, Any]:
        validate_expression(value)
        return value
class CategorizationRule(Body):
    """Une règle de catégorisation (inline dans params du document de contrôle)."""
    rule_id: int
    enabled: bool = True
    macro_category: str
    submacro_category: str
    conditions: list[CategorizationCondition | CategorizationExpressionCondition]
    macro_conditions: list[CategorizationCondition | CategorizationExpressionCondition] = Field(default_factory=list)
    submacro_conditions: list[CategorizationCondition | CategorizationExpressionCondition] = Field(default_factory=list)
    macro_only: bool = False
    submacro_only: bool = False
    assignment_expression_version: Literal[1] | None = None
    macro_assignment_expression: dict[str, Any] | None = None
    submacro_assignment_expression: dict[str, Any] | None = None
    @field_validator("assignment_expression_version", mode="before")
    @classmethod
    def validate_assignment_version(cls, value: Any) -> Any:
        if type(value) is not int or value != 1:
            raise ValueError("assignment_expression_version must be integer 1")
        return value
    @field_validator("macro_assignment_expression", "submacro_assignment_expression")
    @classmethod
    def validate_assignment_ast(cls, value: dict[str, Any] | None) -> dict[str, Any]:
        if value is None:
            raise ValueError("assignment expression must be an AST, not null")
        validate_expression(value)
        return value
    @model_validator(mode="after")
    def validate_assignment_dimensions(self) -> "CategorizationRule":
        if self.macro_only and self.submacro_only:
            raise ValueError("macro_only and submacro_only are mutually exclusive")
        fields = {"macro_assignment_expression", "submacro_assignment_expression"} & self.model_fields_set
        if fields or "assignment_expression_version" in self.model_fields_set:
            if self.assignment_expression_version != 1 or not fields:
                raise ValueError("assignment AST fields require version 1 and at least one expression")
            if self.macro_only and self.submacro_assignment_expression is not None:
                raise ValueError("macro_only cannot define a submacro assignment")
            if self.submacro_only and self.macro_assignment_expression is not None:
                raise ValueError("submacro_only cannot define a macro assignment")
        return self
    @field_validator("submacro_category")
    @classmethod
    def validate_submacro_expression(cls, value: str) -> str:
        if value.startswith("{expression_v1:"):
            if not value.endswith("}"):
                raise ExpressionError("Unterminated expression_v1 template", 0)
            try:
                ast = json.loads(value[len("{expression_v1:") : -1])
            except (ValueError, RecursionError) as error:
                raise ExpressionError("Invalid expression_v1 JSON", 0) from error
            validate_expression(ast)
        return value
    @model_serializer(mode="wrap")
    def preserve_legacy_fields(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        # Defaults must not add asymmetric groups to historical rule documents.
        for name in (
            "macro_conditions",
            "submacro_conditions",
            "macro_only",
            "submacro_only",
            "assignment_expression_version",
            "macro_assignment_expression",
            "submacro_assignment_expression",
        ):
            if name not in self.model_fields_set:
                data.pop(name, None)
        return data
class ToggleCategorizationRulesRequest(Body):
    """Active/désactive des règles de catégorisation par leur rule_id."""
    enabled_rule_ids: list[int]
    make_champion: bool = False
    """Promouvoir la nouvelle version (manager ou admin)."""
    base_version: str | None = None
    """Version dont les règles sont modifiées (la champion si absent)."""
class UpsertCategorizationRuleRequest(Body):
    """Ajoute ou met à jour une règle de catégorisation.
    rule_id existant → update ; absent → ajout en fin de liste.
    """
    rule: CategorizationRule
    make_champion: bool = False
    """Promouvoir la nouvelle version (manager ou admin)."""
    base_version: str | None = None
    """Version dont les règles sont modifiées (la champion si absent)."""
class RuleFormulaRequest(Body):
    """Corps de `POST /api/controls/{id}/categorization-rules/formula/check` : les deux formules d'une règle,
    écrites comme dans le fichier de mapping (`if(condition, 'Catégorie', [Macro_Category])`)."""
    macro_formula: str | None = Field(default=None, max_length=16_000)
    submacro_formula: str | None = Field(default=None, max_length=16_000)
    rule_id: int | None = Field(default=None, ge=1)
    lang: Literal["fr", "en"] = "fr"
    """Langue des messages et de la phrase qui dit ce que fait la règle."""
class SaveRuleFormulaRequest(RuleFormulaRequest):
    """Corps de `POST /api/controls/{id}/categorization-rules/formula` : la règle à enregistrer dans une nouvelle version.
    `create` : nouvelle règle, sous le numéro `rule_id` s'il est libre, sinon sous le premier numéro libre ;
    sans `create`, la règle `rule_id` est remplacée à sa place."""
    create: bool = False
    enabled: bool = True
    make_champion: bool = False
    """Promouvoir la nouvelle version (manager ou admin)."""
    base_version: str | None = None
    """Version dont les règles sont modifiées (la champion si absent)."""
class RuleFormulaCheck(Body):
    """Ce que donnent les deux formules : leurs erreurs, ou la règle compilée et ce qu'elle fait. Rien n'est enregistré."""
    valid: bool
    diagnostics: list[dict[str, Any]]
    """Par erreur : `dimension` (macro / submacro), `position` (depuis 0, dans le texte saisi), `kind`, `message`."""
    rule: dict[str, Any] | None = None
    description: str = ""
    """Phrase écrite depuis la règle compilée : ce que le moteur fera."""
    macro_category: str | None = None
    submacro_category: str | None = None
    submacro_computed: bool = False
    """Vrai quand la sous-macro est calculée par ligne (`'Fees - ' & [Section]`)."""
    columns: list[str] = Field(default_factory=list)
    """Colonnes de données lues par les formules."""
class RuleFormulaOpened(Body):
    """Une règle existante, rouverte sous forme de formules."""
    rule_id: int
    enabled: bool
    macro_formula: str | None
    submacro_formula: str | None
    description: str
    editable: bool
    """Faux quand aucune formule ne peut écrire la règle : les champs sont vides, les remplir la remplace."""
    reason: str | None = None
class RuleFormulaSaved(ControlVersionResponse):
    """La version créée, et le numéro de la règle enregistrée."""
    rule_id: int
class RuleFormulaColumns(Body):
    """Colonnes proposées pendant la saisie d'une formule."""
    columns: list[str]
    """Colonnes des règles, des données de la dernière exécution, et les deux colonnes de catégorie."""
    data_columns: list[str]
    """Colonnes des données de la dernière exécution ; vide si aucune n'est lisible."""
    run_id: str | None = None
class RuleFormulaAssistRequest(Body):
    """Corps de `POST /api/controls/{id}/categorization-rules/formula/assist` : la formule à faire expliquer."""
    dimension: Literal["macro", "submacro"]
    formula: str = Field(min_length=1, max_length=16_000)
class RuleFormulaAssistance(Body):
    """Explication et proposition de l'IA pour une formule en erreur. Seul le compilateur valide la proposition."""
    status: str
    """`suggestion_valid`, `suggestion_invalid`, `no_suggestion`, `formula_valid`, `disabled`, `busy`, `unavailable`…"""
    explanation: str
    suggested_formula: str | None = None
    warnings: list[str] = Field(default_factory=list)
    model: str | None = None
class CategorizationRuleActivityRequest(Body):
    """Replay champion or draft rules without AI or persistence."""
    run_id: Identifier | None = None
    rules: list[CategorizationRule] | None = None
    @field_validator("rules")
    @classmethod
    def unique_rule_ids(cls, rules: list[CategorizationRule] | None) -> list[CategorizationRule] | None:
        if rules is not None and len({rule.rule_id for rule in rules}) != len(rules):
            raise ValueError("Les rule_id doivent etre uniques, y compris les regles desactivees.")
        return rules
class CategorizationDryRunStats(Body):
    """Statistiques du dry-run de catégorisation sur un échantillon du fichier OD."""
    sample_size: int
    matched: int
    missing_count: int
    conflicts: int
    coverage_pct: float
    by_macro: dict[str, int]
class ColumnsValidationResponse(Body):
    """Résultat de la validation des colonnes des règles vs le dernier fichier OD.
    Si un fichier OD est présent dans data/inputs/ :
    - `dry_run`     : statistiques de couverture sur les 1 000 premières lignes
    - `sample_rows` : les 1 000 premières lignes (colonnes des règles uniquement),
                      permettant au front de recalculer les stats à chaque toggle
                      sans appel API supplémentaire.
    """
    rule_columns: list[str]
    od_columns: list[str]
    columns_ok: list[str]
    columns_missing: list[str]
    columns_unused: list[str]
    dry_run: CategorizationDryRunStats | None = None
    sample_rows: list[dict[str, str]] = []
# ---------------------------------------------------------------------------
# Exécutions — schémas de lecture (GET /api/executions)
# ---------------------------------------------------------------------------
class ExecutionSummary(Body):
    """Une ligne de `GET /api/executions` — historique paginé.
    Contient tous les champs du contrat front (models.ts::Execution).
    L'ensemble est produit par ``repository._row_to_dict`` qui déplie
    les colonnes JSON ; sans déclaration ici, Pydantic les écrête
    silencieusement à la sérialisation (response_model).
    ``extra="ignore"`` (et non ``"forbid"``) : ce schéma est utilisé en SORTIE.
    Les colonnes internes du dict DB (ingested_paths, transformed_path…) sont
    ignorées plutôt que rejetées avec une 500.
    """
    model_config = ConfigDict(extra="ignore")
    run_id: str
    control_id: str
    control_version: str
    control_date: str | None = None
    launched_by: str | None = None
    launched_by_name: str | None = None
    parent_run_id: str | None = None
    status: str
    current_node: str | None = None
    sources: dict[str, Any] = Field(default_factory=dict)
    sources_sha: dict[str, Any] = Field(default_factory=dict)
    status_counts: dict[str, int] = Field(default_factory=dict)
    n_rows: int | None = None
    n_ok: int | None = None
    n_ko: int | None = None
    n_pending: int | None = None
    n_new_ko: int | None = None
    duration_s: float | None = None
    send_status: str | None = None
    report_format: str | None = None
    excel_available: bool = False
    started_at: str | None = None
    ended_at: str | None = None
    mlflow_run_id: str | None = None
    mlflow_trace_id: str | None = None
    error: str | None = None
    transform_metrics: dict[str, Any] | None = None
    # Optionnel, calculé côté serveur : publication d'audit complète présente et audit non coupé.
    audit_available: bool | None = None
class SendSummary(Body):
    """Un envoi associé à une exécution."""
    send_id: str
    status: str
    sent_at: str | None = None
    recipient: str | None = None
class StepProgress(Body):
    """Une étape ou sous-étape d'un run : statut, compteur `done/total`, signal de vie.
    `total` est `None` quand il n'est pas connu d'avance : le front affiche alors un
    simple compteur, jamais un pourcentage inventé.
    """
    model_config = ConfigDict(extra="ignore")
    step_key: str
    parent_key: str | None = None
    ordinal: int = 0
    label: str | None = None
    status: str
    done: int = 0
    total: int | None = None
    unit: str | None = None
    started_at: str | None = None
    updated_at: str | None = None
    ended_at: str | None = None
    message: str | None = None
class ExecutionDetail(Body):
    """Détail complet de `GET /api/executions/{run_id}` — route de polling.
    `is_terminal` est calculé côté serveur pour que le front n'ait pas à
    connaître la liste des statuts terminaux (§11.1a).
    `mlflow_trace_url` est construit ici : le front n'a pas à connaître
    l'experiment MLflow de destination (§7).
    Tous les champs du contrat front (models.ts::Execution) sont déclarés ici :
    Pydantic écrête silencieusement les clés absentes du response_model.
    ``extra="ignore"`` : ce schéma est utilisé en SORTIE. Les colonnes internes
    du dict DB (ingested_paths, transformed_path, processed_path…) sont ignorées.
    """
    model_config = ConfigDict(extra="ignore")
    run_id: str
    control_id: str
    control_version: str
    control_date: str | None = None
    launched_by: str | None = None
    launched_by_name: str | None = None
    parent_run_id: str | None = None
    status: str
    current_node: str | None = None
    sources: dict[str, Any] = Field(default_factory=dict)
    sources_sha: dict[str, Any] = Field(default_factory=dict)
    status_counts: dict[str, int] = Field(default_factory=dict)
    n_rows: int | None = None
    n_ok: int | None = None
    n_ko: int | None = None
    n_pending: int | None = None
    n_new_ko: int | None = None
    duration_s: float | None = None
    send_status: str | None = None
    report_format: str | None = None
    excel_available: bool = False
    started_at: str | None = None
    ended_at: str | None = None
    mlflow_run_id: str | None = None
    mlflow_trace_id: str | None = None
    mlflow_trace_url: str | None = None
    error: str | None = None
    is_terminal: bool
    sends: list[SendSummary] = Field(default_factory=list)
    transform_metrics: dict[str, Any] | None = None
    # Optionnel, calculé côté serveur : publication d'audit complète présente et audit non coupé.
    audit_available: bool | None = None
    # Progression (champs optionnels, rétro-compatibles) : calculés à la lecture.
    steps: list[StepProgress] = Field(default_factory=list)
    last_heartbeat_at: str | None = None
    is_stalled: bool = False
    eta_s: float | None = None
class ParquetStages(Body):
    """Disponibilité des fichiers parquet intermédiaires sur disque."""
    ingested: bool
    transformed: bool
    processed: bool
class SourceAuditDetail(Body):
    """Détail d'une source dans la synthèse d'audit."""
    sha256: str | None = None
    available: bool
class FdiStats(Body):
    """Statistiques FDI extraites des transform_metrics (contrôles manual_entries)."""
    total_rows: int
    fdi_rows: int
    not_fdi_rows: int
    blank_rows: int = 0
    filtered: bool
class CampaignVolumetry(Body):
    total_rows: int
    fdi_rows: int
    not_fdi_rows: int
    blank_rows: int = 0
    filtered: bool
class CampaignCoverage(Body):
    macro_pct: float
    submacro_pct: float
    pair_pct: float
class CampaignCoverageValue(Body):
    uncovered_amount_pct: float
    others_amount_pct: float
    amount_column: str
class CampaignOriginCounts(Body):
    PREEXISTING: int
    Q1: int
    RULES_1: int
    RULES_2: int
    ML: int | None = None
    AI: int
    DISCARDED: int
    NONE: int
    @model_serializer(mode="wrap")
    def omit_unset_ml(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        # ML is counted only when the frozen-model step ran; other summaries keep their exact keys.
        if "ML" not in self.model_fields_set:
            data.pop("ML", None)
        return data
class CampaignOrigin(Body):
    macro: CampaignOriginCounts
    submacro: CampaignOriginCounts
class CampaignFinal(Body):
    coverage: CampaignCoverage
    coverage_value: CampaignCoverageValue | None = None
    origin: CampaignOrigin
class CampaignResolved(Body):
    macro: int
    submacro: int
    pair: int
class CampaignUnresolved(Body):
    count: int
    reasons: dict[str, int]
class CampaignCountPct(Body):
    n: int
    pct: float
class CampaignCumulative(Body):
    macro: CampaignCountPct
    submacro: CampaignCountPct
    pair: CampaignCountPct
    missing_macro: CampaignCountPct
    missing_submacro: CampaignCountPct
    missing_pair: CampaignCountPct
class CampaignStep(Body):
    id: Literal["preexisting", "q1", "rules_pass1", "rules_pass2", "ml", "ai"]
    started_at: str
    ended_at: str
    duration_s: float
    rows_in: int
    resolved: CampaignResolved
    unresolved: CampaignUnresolved
    cumulative: CampaignCumulative
    details: dict[str, Any]
class CampaignCheck(Body):
    id: str
    ok: bool
    expected: int | float
    actual: int | float
class CampaignBlocker(Body):
    count: int
    judged_status: Literal["ko", "pending"]
class CampaignBlockers(Body):
    ai_technical_failure: CampaignBlocker
    ai_rejected: CampaignBlocker
    ai_pending: CampaignBlocker
    missing: CampaignBlocker
    rule_conflict: CampaignBlocker
    categorized_as_other: CampaignBlocker
class CampaignAiSubmacroCompletion(Body):
    enabled: bool
    eligible: int
    requested: int
    accepted: int
    skipped_no_catalogue: int
    resolved_by_q1: int = 0
    resolved_by_rules: int = 0
class CampaignAi(Body):
    enabled: bool
    model: str | None = None
    threshold: float
    requested: int
    accepted: int
    rejected_incomplete: int
    rejected_below_threshold: int
    technical_failure: int
    not_solicited: int
    initial_conflicts_resolved: int
    confidence_mean: float | None = None
    confidence_median: float | None = None
    borderline_accepted: int
    borderline_margin: float
    batches: int
    duration_s: float
    submacro_completion: CampaignAiSubmacroCompletion | None = None
class CampaignQ1(Body):
    history_available: bool
    mapping_size: int
    ambiguous_keys_excluded: int
class RuleActivityRule(Body):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    rule_id: int
    pass_no: int = Field(alias="pass")
    macro_category: str
    submacro_category: str
    hits: int
    exclusive_hits: int
    multi_hits: int
    overlap_partners: int
    conflict_partners: int
class RuleActivityOverlap(Body):
    rule_a: int
    rule_b: int
    rows: int
    compatible_rows: int
    conflict_rows: int
    conflict_dimensions: list[Literal["macro", "submacro"]]
class RuleActivitySummary(Body):
    active_rules: int
    rules_without_hit: int
    rules_with_overlap: int
    rules_in_conflict: int
    overlapping_pairs: int
    conflicting_pairs: int
    compatible_only_pairs: int
class RuleActivity(Body):
    """Activité et chevauchement des règles de catégorisation (optionnel).
    Absent des synthèses antérieures à cette version : `null` côté API.
    """
    version: Literal[1]
    rows_evaluated: int
    rows_with_hit: int
    rules: list[RuleActivityRule]
    overlaps: list[RuleActivityOverlap]
    overlaps_truncated: bool
    summary: RuleActivitySummary
    checks: list[CampaignCheck]
class CategorizationRuleActivityResponse(Body):
    rule_activity: RuleActivity
    campaign_summary: "CampaignSummary | None" = None
    run_id: str | None
    file: str | None
    total_rows: int
    rules_source: Literal["inline"] = "inline"
    choice_origin: Literal["draft_preview"] = "draft_preview"
class PreexistingReview(Body):
    """Revue des valeurs préexistantes (mode `reevaluate_preexisting` uniquement)."""
    status_counts: dict[str, int]
    ai_requested: int
    ai_requested_by_reason: dict[str, int]
class CampaignSummary(Body):
    """Synthèse de campagne calculée par le back (`categorization_summary.py`).
    Version 2 uniquement ; `null` pour les anciennes synthèses.
    `rule_activity` est optionnel : absent des exécutions antérieures.
    """
    schema_version: Literal[2]
    volumetry: CampaignVolumetry
    steps: list[CampaignStep]
    final: CampaignFinal
    blockers: CampaignBlockers
    ai: CampaignAi
    q1: CampaignQ1
    checks: list[CampaignCheck]
    rule_activity: RuleActivity | None = None
    preexisting_review: PreexistingReview | None = None
    ml: dict[str, Any] | None = None
    @model_serializer(mode="wrap")
    def omit_unset_ml(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        # Optional ML block: absent unless the frozen-model step contributed (historical summaries unchanged).
        if "ml" not in self.model_fields_set:
            data.pop("ml", None)
        return data
class ExecutionAudit(Body):
    """Synthèse d'audit de `GET /api/executions/{run_id}/audit`.
    Ne lit jamais les parquets — uniquement SQLite. `parquet_stages` indique
    si les fichiers intermédiaires sont encore présents sur disque.
    """
    run_id: str
    control_id: str
    control_version: str
    started_at: str | None = None
    ended_at: str | None = None
    status: str | None = None
    sources: dict[str, SourceAuditDetail] = Field(default_factory=dict)
    transform_metrics: dict[str, Any] | None = None
    fdi_stats: FdiStats | None = None
    campaign_summary: CampaignSummary | None = None
    node_durations: dict[str, float] | None = None
    rules_snapshot: list[Any] = Field(default_factory=list)
    status_counts: dict[str, int] = Field(default_factory=dict)
    parquet_stages: ParquetStages
    n_rows: int | None = None
    duration_s: float | None = None
    execution_manifest: dict[str, Any] | None = None
    replay_available: bool = False
class AuditDataResponse(Body):
    """Aperçu paginé des données d'une étape du pipeline.
    Fourni par `GET /api/executions/{run_id}/audit/data`.
    Les colonnes sont dynamiques (dépendent du parquet) : `rows` est une liste
    de dicts libres, mais `columns` en donne la liste exhaustive.
    """
    stage: str
    source_name: str | None = None
    columns: list[str]
    total_rows: int
    limit: int
    offset: int
    rows: list[dict[str, Any]]
# ---------------------------------------------------------------------------
# Inputs — schémas de lecture (GET/POST /api/inputs)
# ---------------------------------------------------------------------------
class InputFileEntry(Body):
    """Un fichier disponible dans `data/inputs/`.
    Fourni par `GET /api/inputs`.
    """
    name: str
    size: int
    modified_at: str
class InputFileUploaded(Body):
    """Confirmation d'upload dans `data/inputs/`.
    Fourni par `POST /api/inputs`.
    """
    name: str
    size: int
    modified_at: str
# ---------------------------------------------------------------------------
# Evidence — schémas de lecture (GET/POST /api/controls/{id}/evidence)
# ---------------------------------------------------------------------------
class EvidenceFileRead(Body):
    """Métadonnées d'un fichier de preuve attaché à un contrôle.
    Fourni par `GET /api/controls/{id}/evidence` et `POST /api/controls/{id}/evidence`.
    """
    name: str
    size: int
    modified_at: str
    content_type: str  # "xlsx" | "xlsm" | "csv" | "pdf" | "eml" | "txt"
class EvidenceTextRead(Body):
    """Réponse de `GET /api/controls/{id}/evidence/{filename}/text`."""
    name: str
    text: str
    truncated: bool
class EvidenceListResponse(Body):
    """Réponse de `GET /api/controls/{id}/evidence`."""
    files: list[EvidenceFileRead]
    total_size: int
# ---------------------------------------------------------------------------
# Logs — schémas de lecture (GET /api/logs)
# ---------------------------------------------------------------------------
class LogEntry(Body):
    """Un enregistrement de log d'activité."""
    model_config = ConfigDict(extra="ignore")  # les champs futurs ne cassent pas l'API
    id: str | int | None = None
    email: str | None = None
    full_name: str | None = None
    action: str | None = None
    action_start_time: str | None = None
    action_end_time: str | None = None
    version: str | None = None
    description: str | None = None
class LogsResponse(Body):
    """Réponse enveloppée de `GET /api/logs`.
    L'enveloppe `{APP_NAME: {logs: [...], total: N}}` est conservée pour la
    compatibilité avec les consommateurs existants.
    """
    model_config = ConfigDict(extra="allow")  # clé dynamique = nom de l'application
class LogsStatsResponse(Body):
    """Réponse enveloppée de `GET /api/logs/stats`."""
    model_config = ConfigDict(extra="allow")
class LogsDeleteResponse(Body):
    """Réponse de `DELETE /api/logs` et `DELETE /api/logs/purge`."""
    model_config = ConfigDict(extra="allow")
# ---------------------------------------------------------------------------
# Suggest-rules — schéma de réponse (POST /api/controls/{id}/suggest-rules)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Section Setting — résultats catégorisés (10 vues métier)
# ---------------------------------------------------------------------------
class SSColumnMeta(Body):
    """Métadonnée d'une colonne d'une vue section_setting."""
    name: str
    sortable: bool = True
    filterable: bool = True
    kind: str | None = None
    """``result``, ``id``, ``check``, ``source`` ou ``computed`` ; absent pour les vues historiques."""
    source: str | None = None
    """Ancien nom technique (colonne du parquet) quand la colonne a été renommée."""
class SSViewMeta(Body):
    """Métadonnée d'une vue métier (sans les lignes)."""
    key: str
    label: str
    group: str
    group_label: str
    columns: list[SSColumnMeta]
    pinned_column: str | None = None
    default_sort_column: str | None = None
    default_sort_direction: Literal["asc", "desc"] = "asc"
    row_count: int
    unique_sections: int | None = None
    """Décompte distinct de section_code/Section dans la vue si applicable."""
    kpi: "SSKpi | None" = None
    """Indicateurs synthétiques spécifiques à la vue."""
class SSGroupMeta(Body):
    """Un groupe de navigation de premier niveau."""
    key: str
    label: str
    views: list[SSViewMeta]
    total_rows: int
    """Somme des row_count des vues du groupe."""
    unique_sections: int | None = None
    """Décompte distinct de sections pour ce groupe (unifié sur les vues du groupe)."""
    kpi: "SSKpi | None" = None
    """Indicateurs synthétiques spécifiques au groupe."""
class SSRuleDiag(Body):
    """Résultat d'une règle de contrôle pour une section (diagnostic structuré)."""
    rule_id: str
    label: str
    status: str  # "OK" | "KO" | "PENDING"
    detail: str
    actual: str
    expected: str
    applied_rule: str = ""
    """Règle du paramétrage qui a décidé le résultat."""
    is_default: bool = False
    """Vrai quand une règle par défaut a décidé (aucune règle sur le code section)."""
    default_level: str = ""
    """Niveau de la règle par défaut : section_label, bu5, bu3, bu2, entity, entity_prefix."""
class SSRowDiagnostic(Body):
    """Diagnostic complet d'une section, enrichi sur les seules lignes paginées."""
    section_code: str
    section_status: str  # "OK" | "KO" | "PENDING"
    rules: list[SSRuleDiag]
    n_ko: int
    n_pending: int
    n_ok: int
class SSKpi(Body):
    """Indicateurs synthétiques pour le bandeau KPI."""
    total_sections: int
    total_anomalies_service: int
    total_anomalies_unit_mgr: int
    total_anomalies_sec_mgr: int
    conformity_pct: float
    """Pourcentage de sections au statut global OK (anciens runs : sans anomalie de service)."""
    n_ok: int = 0
    """Nombre de sections au statut OK."""
    n_ko: int = 0
    """Nombre de sections au statut KO."""
    n_pending: int = 0
    """Nombre de sections au statut PENDING."""
class SSReasonCount(Body):
    """Un motif de KO et le nombre de sections concernées."""
    label: str
    count: int
class SSRuleCount(Body):
    """Une règle d'une famille et le nombre de sections où elle est KO."""
    rule_id: str
    label: str
    n_ko: int
class SSFamilyMeta(Body):
    """Synthèse d'une famille de contrôle : mêmes lignes que sa vue de détail."""
    key: str
    label: str
    view_key: str
    total: int
    n_ok: int
    n_ko: int
    n_pending: int
    reasons: list[SSReasonCount] = Field(default_factory=list)
    rule_counts: list[SSRuleCount] = Field(default_factory=list)
    """Les règles de la famille avec leur nombre de KO (filtre « règle en échec »)."""
class SSResultsMeta(Body):
    """Réponse de ``GET /api/executions/{run_id}/section-setting-results``.
    Navigation, compteurs et KPI légers — jamais les lignes de données.
    """
    groups: list[SSGroupMeta]
    kpi: SSKpi
    default_view: str
    """Clé de la vue affichée par défaut (la première famille de contrôle)."""
    families: list[SSFamilyMeta] = Field(default_factory=list)
    """Les familles de contrôle, chacune agrégée depuis les lignes de sa vue ``view_key``."""
SSViewMeta.model_rebuild()
SSGroupMeta.model_rebuild()
class SSDataPage(Body):
    """Réponse de ``GET /api/executions/{run_id}/section-setting-results/{view_key}``.
    Une page de données pour une vue donnée.
    """
    view_key: str
    columns: list[str]
    pinned_column: str | None = None
    total: int
    limit: int
    offset: int
    rows: list[dict[str, Any]]
    """Lignes de données sérialisées (valeurs JSON-safe)."""
    diagnostics: dict[str, SSRowDiagnostic] = Field(default_factory=dict)
    """Diagnostic structuré par section_code, uniquement pour les sections de la page."""
class SuggestRulesResponse(Body):
    """Réponse de `POST /api/controls/{id}/suggest-rules`.
    `analysis` est le texte Markdown produit par le LLM.
    `suggestions` est la liste des règles proposées (structure libre du LLM,
    sanitisée par `_sanitize_suggestions`).
    Les champs optionnels ne sont présents que si des problèmes ont été détectés.
    """
    model_config = ConfigDict(extra="allow")  # le LLM peut ajouter des clés futures
    analysis: str = ""
    suggestions: list[Any] = Field(default_factory=list)
    needs_data_files: bool = False
    expected_sources: list[dict[str, Any]] = Field(default_factory=list)
    column_issues: list[dict[str, Any]] = Field(default_factory=list)
