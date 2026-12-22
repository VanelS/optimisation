"""Configuration de l'application Hermès Back.

Seul fichier du dépôt à accéder à l'environnement.
Tous les autres modules importent ``settings`` ou les accesseurs depuis ici.
"""
import logging
import os
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, metadata, version
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlsplit
from pydantic import AliasChoices, Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.local_clients import Network, is_loopback_host, parse_trusted_clients
logger = logging.getLogger(__name__)
# Constante de chemin ancrée sur CE fichier, jamais sur le cwd.
PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
class Settings(BaseSettings):
    """Paramètres de l'application, chargés depuis .env.

    Les champs suivent la convention snake_case qui mappe automatiquement
    vers les variables d'environnement SCREAMING_SNAKE_CASE (case_sensitive=False).
    Exemple : ``hermes_llm_enabled`` ← ``HERMES_LLM_ENABLED``.
    """
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )
    # --- Application ---
    app_name: str = "HERMES"
    app_origins: str = "http://localhost:4200"
    is_dev_mode: bool = False
    # En mode développement, seuls les clients locaux sont servis (app/api/dev_mode_guard.py). Adresses ou plages
    # ouvertes en plus, séparées par des virgules : ces clients deviennent administrateurs sans connexion.
    dev_mode_trusted_clients: str = ""
    # Noms d'hôte sous lesquels l'API reste servie en mode développement à travers un relais (route, proxy inverse),
    # séparés par des virgules. Tout appelant qui passe par ce nom devient administrateur sans connexion.
    dev_mode_trusted_hosts: str = ""
    secret_key: str = "change-me-in-production"
    draft_encryption_key: str = ""
    draft_encryption_key_version: str = "v1"
    previous_draft_encryption_keys: str = ""
    token_encryption_key: str = ""
    token_encryption_key_version: str = "v1"
    previous_token_encryption_keys: str = ""
    session_pepper: str = ""
    session_cookie_name: str = "hermes_session"
    # Vide : le cookie de session reste propre à l'hôte de l'API (aucun attribut Domain).
    session_cookie_domain: str = ""
    # lax (défaut), strict ou none. « none » n'est utile que si le front et l'API ne partagent pas le même site.
    session_cookie_samesite: str = "lax"
    session_idle_timeout_seconds: int = 1_800
    session_touch_interval_seconds: int = 30
    session_absolute_timeout_seconds: int = 28_800
    csrf_cookie_name: str = "hermes_csrf"
    draft_retention_days: int = 7
    draft_max_bytes: int = 5_000_000
    log_level: str = "INFO"
    log_ttl_days: int = 90
    debug: bool = False
    # --- Auth OIDC ---
    client_id: str = ""
    client_secret: str = ""
    token_uri: str = ""
    authorization_uri: str = ""
    user_info_uri: str = ""
    jwks_uri: str = ""
    issuer: str = ""
    scopes: str = "openid profile email"
    redirect_uri: str = "http://localhost:8000/api/openid"
    server_metadata_url: str = ""
    # Chemin vers le CA bundle pour les appels HTTPS vers le SSO MyCompany/MySecondCompany.
    # Vide = vérification TLS standard (bundle Python). Sur OpenShift, pointer
    # vers /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem (certificats MyCompany).
    ssl_ca_bundle: str = ""
    # --- Rôles ---
    role_user: str = "NXIH1-ASHTAG_FINSAIGHT_HERMES_USER"
    role_user_manager: str = "NXIH1-ASHTAG_FINSAIGHT_HERMES_USER_MANAGER"
    role_admin: str = "NXIH1-ASHTAG_FINSAIGHT_HERMES_ADMIN"
    hermes_role_claim: str = "groups"
    hermes_role_map: str = '{"GRP_HERMES_MANAGERS":"manager","GRP_HERMES_CONTROLEURS":"controller","GRP_HERMES_ADMINS":"admin"}'
    hermes_default_role: str = "controller"
    hermes_dev_role: str | None = None
    # --- API Keys ---
    nxixb_gp_api_key: str = ""
    # --- Serveur API ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    # --- Chemins de données ---
    data_base_path: str = ""  # UC-012 legacy (voir get_period_folder)
    data_dir: str = ""
    untracked_dir: str = ""
    # ML administration is local-only; production storage/resources are not approved.
    categorization_ml_enabled: bool = False
    categorization_ml_root: str = ""
    categorization_ml_storage: str = "local"
    # Frozen bundle (single JSON file on a mounted volume). Mode "off" keeps the current workflow.
    categorization_ml_bundle_path: str = ""
    categorization_ml_bundle_sha256: str = ""
    categorization_ml_mode: Literal["off", "shadow", "decide"] = "off"
    # "decide": a top-1 score >= threshold is applied; below it the LLM receives the top 3. Scores are
    # uncalibrated, so the threshold must come from an evaluation on validated data.
    categorization_ml_confidence_threshold: float = Field(default=0.9, ge=0.0, le=1.0)
    # True: the model predicts every couple stored in its bundle, whatever rules are active (the LLM keeps its own
    # filter by the active rules). False: the bundle is refused unless its taxonomy equals the one of the active rules.
    categorization_ml_use_bundle_taxonomy: bool = False
    # Interrupteur global de l'arbitrage IA de la catégorisation (CATEGORIZATION_AI_ENABLED). False force
    # enable_ai_fallback=False à la préparation de chaque run, sans modifier la version publiée du contrôle ;
    # les décisions des règles, de Q-1 et du modèle ML ne changent pas. True laisse le choix à la définition.
    categorization_ai_enabled: bool = True
    # Nombre de lots d'arbitrage IA envoyés simultanément au gateway (CATEGORIZATION_AI_CONCURRENCY).
    # 1 = comportement séquentiel historique. Les résultats et l'audit restent identiques quel que soit
    # ce réglage ; le plafonner selon le quota du gateway GenAI (erreurs 429).
    categorization_ai_concurrency: int = Field(default=1, ge=1, le=16)
    # --- Agent IA / Génération SQL (HERMES_LLM_*) ---
    # Active ou désactive l'appel au LLM (False = stub SQL commenté, aucun appel réseau)
    hermes_llm_enabled: bool = False
    # Modèle à utiliser
    hermes_llm_model: str = "gemini-3.5-flash"
    # Client ID OAuth2 — Sur OpenShift : injecté depuis le secret genai-api-user-id
    hermes_llm_client_id: str = ""
    # Client Secret OAuth2 — Sur OpenShift : injecté depuis le secret genai-api-user-secret
    hermes_llm_client_secret: str = ""
    # URL d'obtention du token OAuth2 (client_credentials)
    hermes_llm_token_url: str = ""
    # URL de base de l'API LLM (endpoint /texts compatible Vertex AI natif)
    hermes_llm_api_base_url: str = ""
    # IDs techniques du gateway associés aux clés publiques du chatbot.
    hermes_chat_model_gpt_56_sol_id: str = ""
    hermes_chat_model_claude_sonnet_46_id: str = ""
    hermes_chat_default_model: str = "gpt-5.6-sol"
    # Protocole LLM par modèle pour le chat assistant ("json" historique ou "native" pilote)
    hermes_assistant_chat_protocol_gpt_56_sol: str = "json"
    hermes_assistant_chat_protocol_claude_sonnet_46: str = "json"
    # Vérification TLS pour les appels au gateway GenAI MyCompany.
    # True = vérifier (défaut sécurisé), False = désactiver, ou chemin vers CA bundle.
    hermes_llm_ssl_verify: str = "False"
    # Fournisseur LLM actif ("MyCompany" = gateway GenAI interne)
    llm_provider: str = "MyCompany"
    # Environnement du gateway MyCompany (dev | prod | bench)
    genai_environment: str = "dev"
    # --- Mode OpenAI-compatible (USE_OPENAI_COMPATIBLE, coupé par défaut) ---
    # True : TOUS les appels LLM partent vers {OPENAI_BASE_URL}/chat/completions (OpenAI, Azure OpenAI,
    # vLLM, Ollama, LM Studio, OpenRouter…) au lieu du gateway MyCompany ; aucun jeton OAuth2 n'est demandé.
    use_openai_compatible: bool = False
    openai_base_url: str = ""  # ex. https://api.openai.com/v1, http://localhost:11434/v1
    openai_api_key: str = ""  # peut rester vide pour un serveur local ; jamais journalisée
    openai_model: str = ""  # vide = le modèle déjà configuré par l'appelant (HERMES_LLM_MODEL, etc.)
    # Hors mode développement, OPENAI_BASE_URL doit viser la machine elle-même ou l'un de ces hôtes (séparés par des
    # virgules) : une variable ne suffit plus à envoyer les données vers un fournisseur externe.
    openai_allowed_hosts: str = ""
    temperature: float = 0.0
    seed: int = 42
    # --- Audit (pilote manual_entries_categorization@v001) ---
    # Valeurs brutes : la validation stricte reste dans services/audit_settings.py.
    # None = non renseigné (audit désactivé). L'environnement du processus prime sur le .env.
    hermes_audit_enabled: str | None = None
    hermes_audit_resource_limits: str | None = None
    # --- Exécution ---
    max_workers: int = 4
    # Runs computed in a separate process (spawn, one per run) so heavy controls never slow the API down;
    # "thread" keeps them in the API process (debugger). HERMES_RUN_PROCESSES runs at a time.
    hermes_run_isolation: Literal["process", "thread"] = "process"
    hermes_run_processes: int = Field(default=2, ge=1)
    ingestion_agent_max_iterations: int = 12
    rule_regex_max_len: int = 200
    manual_entries_reevaluate_preexisting: bool = True
    # --- Base de données & upload ---
    sqlite_max_bytes: int = 52_428_800  # 50 Mo
    sql_timeout_seconds: float = 5.0
    sql_max_rows: int = 5_000
    upload_max_bytes: int = 524_288_000  # 500 Mo, comme les sources d'une execution (validation du 2026-12-18)
    excel_max_cells: int = 2_000_000
    # --- Rapports et templates ---
    report_max_rows: int = 200
    template_max_size_mb: int = 20
    template_max_unzipped_mb: int = 100
    # --- Budget LLM ---
    budget_max_eur_per_run: float = 1.0
    budget_max_eur_per_day: float = 5.0
    # --- MLflow ---
    mlflow_tracking_uri: str = ""
    mlflow_ui_url: str = "http://127.0.0.1:5000"
    mlflow_artifact_root: str = ""
    mlflow_tracking: str = "off"
    mlflow_traces: str = "off"
    # --- SharePoint ---
    sharepoint_site_hostname: str = ""
    sharepoint_site_relative_path: str = ""
    # Noms avec tirets dans .env → alias explicites
    sharepoint_client_id: str = Field(
        default="",
        validation_alias=AliasChoices("sharepoint_client_id", "sharepoint-client-id"),
    )
    sharepoint_client_secret: str = Field(
        default="",
        validation_alias=AliasChoices("sharepoint_client_secret", "sharepoint-client-secret"),
    )
    sharepoint_tenant_id: str = Field(
        default="",
        validation_alias=AliasChoices("sharepoint_tenant_id", "sharepoint-tenant-id"),
    )
    # --------------------------------------------------------------------------
    # Validators
    # --------------------------------------------------------------------------
    @field_validator("use_openai_compatible", mode="before")
    @classmethod
    def _parse_openai_switch(cls, value: object) -> bool:
        """Seul « true » (casse indifférente) active le mode : vide ou valeur inconnue = coupé."""
        return str(value).strip().lower() == "true"
    @model_validator(mode="after")
    def _validate_dev_mode_safety(self) -> "Settings":
        """Refuse le démarrage si is_dev_mode est actif avec un host non-loopback.

        En mode développement, l'authentification est court-circuitée et un
        utilisateur fictif admin est injecté — écouter sur une interface
        réseau dans cet état rend toute l'API ouverte sans mot de passe.
        """
        # 0.0.0.0 n'est pas la boucle locale : c'est l'écoute sur toutes les interfaces, réseau compris.
        _LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
        if self.is_dev_mode and self.api_host not in _LOOPBACK_HOSTS:
            raise ValueError(
                f"IS_DEV_MODE=True avec API_HOST={self.api_host!r} : refusé. "
                "Le mode développement court-circuite l'authentification — "
                "L'écoute doit rester sur la boucle locale (127.0.0.1, ::1 ou localhost)."
            )
        return self

    @model_validator(mode="after")
    def _validate_dev_mode_is_not_deployed(self) -> "Settings":
        """Refuse le mode développement quand le front n'est pas local : c'est le signe d'un environnement déployé.

        Un environnement déployé qui fonctionne liste forcément l'origine de son front dans APP_ORIGINS. Dans ce mode,
        chacun y serait administrateur sans connexion. DEV_MODE_TRUSTED_HOSTS permet de l'assumer explicitement.
        """
        if not self.is_dev_mode or self.dev_mode_trusted_host_names:
            return self
        remote = [origin for origin in self.cors_origins if not is_loopback_host(urlsplit(origin).hostname)]
        if remote:
            raise ValueError(
                f"IS_DEV_MODE=True avec APP_ORIGINS={', '.join(remote)} : refusé. Un front qui n'est pas local désigne un "
                "environnement déployé, où ce mode rendrait chacun administrateur sans connexion. Passez IS_DEV_MODE à "
                "False, ou déclarez DEV_MODE_TRUSTED_HOSTS pour assumer ce choix."
            )
        return self

    @model_validator(mode="after")
    def _validate_dev_mode_trusted_clients(self) -> "Settings":
        """Une liste illisible, ou qui couvre toutes les adresses, arrête le démarrage plutôt que d'ouvrir l'API."""
        parse_trusted_clients(self.dev_mode_trusted_clients)
        return self

    @field_validator("session_cookie_samesite", mode="before")
    @classmethod
    def _parse_session_cookie_samesite(cls, value: object) -> str:
        samesite = str(value).strip().lower()
        if samesite not in {"lax", "strict", "none"}:
            raise ValueError("SESSION_COOKIE_SAMESITE doit valoir lax, strict ou none.")
        return samesite
    @model_validator(mode="after")
    def _validate_debug_pages(self) -> "Settings":
        """DEBUG=true fait répondre à une erreur non gérée par une page qui montre la trace et les variables locales."""
        if self.debug and not self.is_dev_mode:
            raise ValueError("DEBUG=true est réservé au mode développement : la page d'erreur détaillée exposerait le code et ses données.")
        return self

    @model_validator(mode="after")
    def _validate_secret_key(self) -> "Settings":
        """Refuse le secret par défaut en dehors du mode développement."""
        if not self.is_dev_mode and self.secret_key == "change-me-in-production":
            raise ValueError(
                "SECRET_KEY est toujours à sa valeur par défaut « change-me-in-production ». "
                "Renseignez une clé secrète unique dans le .env pour la production."
            )
        return self
    @model_validator(mode="after")
    def _validate_session_secrets(self) -> "Settings":
        """Require dedicated keys whenever the real authentication path is used."""
        if not self.is_dev_mode and not self.session_pepper:
            raise ValueError("SESSION_PEPPER est requis hors mode développement.")
        if not self.is_dev_mode and not self.draft_encryption_key:
            raise ValueError("DRAFT_ENCRYPTION_KEY est requis hors mode développement.")
        if not self.is_dev_mode and not self.token_encryption_key:
            raise ValueError("TOKEN_ENCRYPTION_KEY est requis hors mode développement.")
        if not self.is_dev_mode:
            # « [TO_CHANGE] » est la valeur du fichier .env.example : connue de tous, elle ne protège rien.
            for name in ("secret_key", "session_pepper", "draft_encryption_key", "token_encryption_key"):
                if getattr(self, name).strip() == "[TO_CHANGE]":
                    raise ValueError(f"{name.upper()} est resté à la valeur d'exemple « [TO_CHANGE] » : renseignez un vrai secret.")
        return self
    @model_validator(mode="after")
    def _validate_llm_credentials(self) -> "Settings":
        """Lève une erreur claire si le LLM est activé sans credentials."""
        if not self.hermes_llm_enabled or self.use_openai_compatible:
            return self
        missing = [
            name
            for name, value in (
                ("HERMES_LLM_TOKEN_URL", self.hermes_llm_token_url),
                ("HERMES_LLM_API_BASE_URL", self.hermes_llm_api_base_url),
                ("HERMES_LLM_CLIENT_ID", self.hermes_llm_client_id),
                ("HERMES_LLM_CLIENT_SECRET", self.hermes_llm_client_secret),
                ("HERMES_CHAT_MODEL_GPT_56_SOL_ID", self.hermes_chat_model_gpt_56_sol_id),
                ("HERMES_CHAT_MODEL_CLAUDE_SONNET_46_ID", self.hermes_chat_model_claude_sonnet_46_id),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "HERMES_LLM_ENABLED=True mais les variables suivantes sont manquantes "
                f"ou vides : {', '.join(missing)}. "
                "Renseignez-les dans .env ou désactivez le LLM (HERMES_LLM_ENABLED=False)."
            )
        return self
    @model_validator(mode="after")
    def _validate_openai_compatible(self) -> "Settings":
        """Le mode OpenAI-compatible sans URL de base ne peut joindre personne : refus au démarrage."""
        if self.use_openai_compatible and not self.openai_base_url.strip():
            raise ValueError("OPENAI_BASE_URL is required when USE_OPENAI_COMPATIBLE=true")
        if self.use_openai_compatible and not self.is_dev_mode:
            # Ce mode envoie TOUS les appels au modèle, donc des données comptables, vers OPENAI_BASE_URL.
            host = (urlsplit(self.openai_base_url.strip()).hostname or "").lower()
            allowed = {entry.strip().lower() for entry in self.openai_allowed_hosts.split(",") if entry.strip()}
            if not is_loopback_host(host) and host not in allowed:
                raise ValueError(
                    f"USE_OPENAI_COMPATIBLE=true hors mode développement : l'hôte {host!r} de OPENAI_BASE_URL n'est pas "
                    "dans OPENAI_ALLOWED_HOSTS. Ajoutez-le à cette liste s'il s'agit d'un service interne."
                )
        return self
    @model_validator(mode="after")
    def _validate_chat_default_model(self) -> "Settings":
        """Le modèle de chat par défaut doit appartenir au catalogue public."""
        allowed = {"gpt-5.6-sol", "claude-sonnet-4.6"}
        if self.hermes_chat_default_model not in allowed:
            raise ValueError(f"HERMES_CHAT_DEFAULT_MODEL doit valoir l'une des clés suivantes : {', '.join(sorted(allowed))}.")
        allowed_protocols = {"json", "native"}
        if self.hermes_assistant_chat_protocol_gpt_56_sol.lower() not in allowed_protocols:
            raise ValueError("HERMES_ASSISTANT_CHAT_PROTOCOL_GPT_56_SOL doit valoir 'json' ou 'native'.")
        if self.hermes_assistant_chat_protocol_claude_sonnet_46.lower() not in allowed_protocols:
            raise ValueError("HERMES_ASSISTANT_CHAT_PROTOCOL_CLAUDE_SONNET_46 doit valoir 'json' ou 'native'.")
        return self
    def resolve_model(self, existing: str = "") -> str:
        """Modèle réellement envoyé : OPENAI_MODEL s'il est renseigné et que le mode est actif, sinon l'existant."""
        existing = existing or self.hermes_llm_model
        return (self.openai_model or existing) if self.use_openai_compatible else existing
    @property
    def effective_model(self) -> str:
        """``openai_model or hermes_llm_model`` quand le mode OpenAI-compatible est actif, sinon ``hermes_llm_model``."""
        return self.resolve_model()
    # -----------------------------------------------------------------------
    # Computed fields — visibles dans model_dump() et la doc OpenAPI.
    # -----------------------------------------------------------------------
    @property
    def dev_mode_trusted_networks(self) -> tuple[Network, ...]:
        """Plages de DEV_MODE_TRUSTED_CLIENTS, déjà validées au démarrage."""
        return parse_trusted_clients(self.dev_mode_trusted_clients)

    @property
    def dev_mode_trusted_host_names(self) -> tuple[str, ...]:
        """Noms de DEV_MODE_TRUSTED_HOSTS, en minuscules."""
        return tuple(name.strip().lower() for name in self.dev_mode_trusted_hosts.split(",") if name.strip())

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cors_origins(self) -> list[str]:
        """Liste des origines CORS, dérivée de APP_ORIGINS."""
        return [o.strip() for o in self.app_origins.split(",") if o.strip()]
    @computed_field  # type: ignore[prop-decorator]
    @property
    def data_dir_path(self) -> Path:
        """Racine des données persistantes (contrôles, templates, classeurs, base)."""
        return Path(self.data_dir) if self.data_dir else PROJECT_ROOT / "data"
    @computed_field  # type: ignore[prop-decorator]
    @property
    def untracked_dir_path(self) -> Path:
        """Racine de tout ce qui est régénérable et gitignorié en bloc."""
        return Path(self.untracked_dir) if self.untracked_dir else PROJECT_ROOT / "untracked"
    @computed_field  # type: ignore[prop-decorator]
    @property
    def db_path(self) -> Path:
        """Base SQLite : exécutions, envois, dispositions."""
        return self.data_dir_path / "db" / "hermes.db"
    @computed_field  # type: ignore[prop-decorator]
    @property
    def tmp_exports_path(self) -> Path:
        """Répertoire d'exports temporaires SUN (ex TMP_EXPORTS_PATH legacy)."""
        return PROJECT_ROOT / "tmp_exports"
    @computed_field  # type: ignore[prop-decorator]
    @property
    def data_base_path_resolved(self) -> Path | None:
        """DATA_BASE_PATH résolu (UC-012). None si non défini."""
        return Path(self.data_base_path) if self.data_base_path else None
    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url(self) -> str:
        """URL SQLite pour SQLAlchemy. Crée le répertoire parent si nécessaire.

        Ancré sur data_dir_path et non sur le cwd : comportement identique
        que le serveur soit lancé depuis hermes_back/, le repo racine ou un conteneur.
        """
        db_path = self.data_dir_path / "db" / "hermes.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{db_path}"
    @computed_field  # type: ignore[prop-decorator]
    @property
    def mlflow_tracking_uri_resolved(self) -> str:
        """URI MLflow ancrée sur PROJECT_ROOT si relative.

        Un ``sqlite:///mlflow.db`` relatif résoudrait contre le cwd, et
        un lancement depuis hermes_back/ lirait une base vide différente de
        celle écrite depuis la racine. L'ancrage sur PROJECT_ROOT ferme ce piège.
        """
        prefix = "sqlite:///"
        configured = self.mlflow_tracking_uri
        if not configured:
            return f"{prefix}{self.untracked_dir_path / 'mlflow' / 'mlflow.db'}"
        remainder = configured.removeprefix(prefix)
        if configured.startswith(prefix) and not remainder.startswith("/"):
            return f"{prefix}{PROJECT_ROOT / remainder}"
        return configured
    @computed_field  # type: ignore[prop-decorator]
    @property
    def mlflow_artifact_root_resolved(self) -> str:
        """Racine des artefacts MLflow, même logique d'ancrage que l'URI."""
        return self.mlflow_artifact_root or str(self.untracked_dir_path / "mlflow" / "mlartifacts")
    @computed_field  # type: ignore[prop-decorator]
    @property
    def mlflow_tracking_active(self) -> bool:
        """``MLFLOW_TRACKING=off`` coupe tout le suivi sans toucher au code."""
        return self.mlflow_tracking.lower() not in {"off", "0", "false"}
    @computed_field  # type: ignore[prop-decorator]
    @property
    def mlflow_traces_active(self) -> bool:
        """Soupape indépendante des traces (volume d'un autre ordre que les runs)."""
        return self.mlflow_traces.lower() not in {"off", "0", "false"}
@lru_cache
def get_settings() -> Settings:
    """Retourne un singleton des settings.

    Rechargeable en test via ``get_settings.cache_clear()`` suivi d'un
    ``get_settings()`` avec les nouvelles variables d'environnement.
    """
    return Settings()
settings: Settings = get_settings()
# ---------------------------------------------------------------------------
# VERSION et NAME — source authoritative : pyproject.toml via importlib.
# Jamais depuis le .env : un projet renommé laisserait son ancien nom dans
# un <h1> que personne ne pense à aller corriger.
# ---------------------------------------------------------------------------
_DIST_NAME = "nxixb-hermes"
try:
    VERSION: str = version(_DIST_NAME)
    NAME: str = metadata(_DIST_NAME)["Name"].upper()
except PackageNotFoundError:  # pragma: no cover — dépôt non installé
    VERSION = "0.0.0+local"
    NAME = settings.app_name
# ---------------------------------------------------------------------------
# Shims de compatibilité module-level.
# Permettent aux anciens ``config.VERSION``, ``config.LLM_MODEL``, etc. de
# continuer à fonctionner sans modifier les 20+ appelants dans cette migration.
# ---------------------------------------------------------------------------
LLM_PROVIDER: str = settings.llm_provider
LLM_MODEL: str = settings.effective_model
TEMPERATURE: float = settings.temperature
SEED: int = settings.seed
MyCompany_GATEWAY_ENV: str = settings.genai_environment
MAX_WORKERS: int = settings.max_workers
INGESTION_AGENT_MAX_ITERATIONS: int = settings.ingestion_agent_max_iterations
RULE_REGEX_MAX_LEN: int = settings.rule_regex_max_len
API_HOST: str = settings.api_host
API_PORT: int = settings.api_port
CORS_ORIGINS: list[str] = settings.cors_origins
# Constantes issues de config_legacy.py (tailles de fichiers)
MAX_FILE_SIZE_MB: int = 50
MIN_FILE_SIZE_BYTES: int = 1_000
def load_environment() -> None:
    """Rend le chargement du .env VISIBLE en tête de chaque point d'entrée.

    Le .env est déjà chargé à l'import ; cette fonction ne le recharge pas, elle
    journalise ce qui a été lu. Une traçabilité qui dépend d'un import transitif
    casse sans prévenir, et un ``import config`` qui paraît inutilisé se fait
    supprimer au premier nettoyage d'imports.
    """
    extra = f" | gateway={MyCompany_GATEWAY_ENV}" if LLM_PROVIDER == "MyCompany" else ""
    logger.info(
        "HERMES %s | modele=%s/%s%s | temperature=%s | seed=%s | workers=%s | data=%s",
        VERSION,
        LLM_PROVIDER,
        LLM_MODEL,
        extra,
        TEMPERATURE,
        SEED,
        MAX_WORKERS,
        get_data_dir(),
    )
# ---------------------------------------------------------------------------
# Accesseurs — API fonctionnelle existante (config.get_xxx()).
# Délèguent vers settings pour garder la source de vérité dans Settings.
# ---------------------------------------------------------------------------
def get_MyCompany_user_id() -> str:
    """Identifiant du client OAuth2 pour le gateway MyCompany."""
    return settings.hermes_llm_client_id
def get_MyCompany_user_secret() -> str:
    """Secret du client OAuth2 pour le gateway MyCompany."""
    return settings.hermes_llm_client_secret
def get_MyCompany_credentials() -> tuple[str, str]:
    """Couple (user_id, user_secret) pour le gateway MyCompany.

    Lève une RuntimeError si l'un des deux est absent : mieux vaut une erreur
    claire au démarrage qu'un 401 cryptique dans les logs du gateway.
    """
    uid = settings.hermes_llm_client_id
    secret = settings.hermes_llm_client_secret
    if not uid or not secret:
        raise RuntimeError("HERMES_LLM_CLIENT_ID / HERMES_LLM_CLIENT_SECRET manquants — renseigner le .env.")
    return uid, secret
def get_data_dir() -> Path:
    """Racine des données persistantes (contrôles, templates, classeurs, base)."""
    return settings.data_dir_path
def configure_categorization_ml_worker_threads() -> None:
    """Local worker only, before importing numerical libraries; not memory isolation."""
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ[name] = "1"
def resolve_manual_entries_reevaluation(value: bool | None = None) -> bool:
    """Explicit boolean overrides the global default; reject truthy non-booleans."""
    if value is None:
        return settings.manual_entries_reevaluate_preexisting
    if type(value) is not bool:
        raise ValueError("reevaluate_preexisting must be a boolean")
    return value
def get_untracked_dir() -> Path:
    """Racine de tout ce qui est régénérable et gitignorié en bloc."""
    return settings.untracked_dir_path
def get_db_path() -> Path:
    """Base SQLite : exécutions, envois, dispositions."""
    return settings.db_path
def get_period_folder(period: str) -> Path:
    """Retourne le chemin du dossier pour une période donnée (UC-012).

    Ex-``config_legacy.get_period_folder`` — migré ici pour garder un unique
    point d'accès à l'environnement.
    """
    base = settings.data_base_path_resolved
    if base is None:
        raise OSError("DATA_BASE_PATH non définie.")
    return base / period
def get_mlflow_tracking_uri() -> str:
    """URI MLflow ancrée sur PROJECT_ROOT si relative."""
    return settings.mlflow_tracking_uri_resolved
def get_mlflow_ui_url() -> str:
    """Adresse WEB de l'UI MLflow, pour construire les liens vers les traces."""
    return settings.mlflow_ui_url.rstrip("/")
def get_mlflow_artifact_root() -> str:
    """Même motif que l'URI de suivi : jamais relatif au répertoire courant."""
    return settings.mlflow_artifact_root_resolved
def get_mlflow_tracking_active() -> bool:
    """Soupape générale du suivi : ``MLFLOW_TRACKING=off`` coupe TOUT."""
    return settings.mlflow_tracking_active
def get_mlflow_traces_active() -> bool:
    """Soupape indépendante des traces."""
    return settings.mlflow_traces_active
def get_report_max_rows() -> int:
    """Plafond de lignes exposées à un template."""
    return settings.report_max_rows
def get_template_max_size_mb() -> int:
    """Taille maximale d'un template uploadé."""
    return settings.template_max_size_mb
def get_template_max_unzipped_mb() -> int:
    """Taille décompressée maximale : un .docx est un ZIP, donc une bombe possible."""
    return settings.template_max_unzipped_mb
def get_budget_max_eur_per_run() -> float:
    """Plafond dur par exécution."""
    return settings.budget_max_eur_per_run
def get_budget_max_eur_per_day() -> float:
    """Plafond cumulé par jour : sans lui, N appels sous le seuil unitaire le contournent."""
    return settings.budget_max_eur_per_day
def get_llm_ssl_verify() -> bool | str:
    """Retourne la valeur de vérification TLS pour les appels au gateway MyCompany.

    - Si désactivé ("false", "0", "no") : retourne ``False``.
    - Si une valeur spécifique (chemin de fichier) est configurée dans
      ``hermes_llm_ssl_verify`` : si le fichier existe, retourne ce chemin,
      sinon retourne ``settings.hermes_llm_ssl_verify.strip()``.
    - Si activé par défaut ("true", "1", "yes") ou vide :
      Recherche en priorité un CA bundle valide parmi :
      1. ``settings.ssl_ca_bundle``
      2. Variable d'environnement ``REQUESTS_CA_BUNDLE``
      3. Variable d'environnement ``SSL_CA_BUNDLE``
      4. Chemin système standard OpenShift/RHEL : ``/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem``
      Si l'un de ces fichiers existe, retourne son chemin absolu sous forme de chaîne.
      Sinon, retourne ``True`` (vérification TLS standard Python).
    """
    raw = settings.hermes_llm_ssl_verify.strip()
    raw_lower = raw.lower()
    if raw_lower in {"false", "0", "no"}:
        return False
    if raw_lower not in {"true", "1", "yes", ""}:
        # Chemin explicite configuré par l'utilisateur
        return raw
    # Mode TLS activé par défaut : recherche d'un CA bundle MyCompany / conteneur valide
    candidates = [
        settings.ssl_ca_bundle.strip() if settings.ssl_ca_bundle else "",
        os.environ.get("REQUESTS_CA_BUNDLE", "").strip(),
        os.environ.get("SSL_CA_BUNDLE", "").strip(),
        "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return True
