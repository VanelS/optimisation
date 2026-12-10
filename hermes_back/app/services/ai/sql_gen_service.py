"""Service de génération SQL par agent IA — plateforme GenAI interne MyCompany.

Ce module construit un prompt structuré à partir des métadonnées des sources
(colonnes, aperçu) et de la spec métier en langage naturel, puis appelle
la plateforme GenAI interne MyCompany pour générer une requête SQL SQLite auditable.

En mode hors-ligne (llm_enabled=False), retourne un SQL stub commenté
exploitable directement par l'utilisateur, sans aucun appel réseau.
"""
from __future__ import annotations
import datetime as _dt
import logging
import re
import httpx
from app.config import Settings
from app.config import settings as _default_settings
from app.core.openai_compatible import OpenAICompatibleLLM
from app.schemas.ai import SourceMetaSchema, SqlGenRequest, SqlGenResponse
logger = logging.getLogger(__name__)
# ---------------------------------------------------------------------------
# Helpers (fonctions pures — testables sans instance)
# ---------------------------------------------------------------------------
def _slugify(s: str) -> str:
    """Transforme une chaîne en slug snake_case pour la sql_ref."""
    normalized = s.encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "_", normalized.lower()).strip("_")
    return slug or "control"
def _format_source_context(source: SourceMetaSchema) -> str:
    """Formate les métadonnées d'une source pour le prompt LLM."""
    cols = ", ".join(f"{c.name} ({c.type})" for c in source.columns)
    lines = [f'Table "{source.alias}" -- colonnes : {cols}']
    if source.row_count:
        lines.append(f"  ({source.row_count} lignes au total)")
    if source.sample:
        lines.append("  Aperçu (premières lignes) :")
        for row in source.sample[:3]:
            lines.append("    " + " | ".join(str(v) for v in row))
    return chr(10).join(lines)
def _build_prompt(req: SqlGenRequest) -> str:
    """Construit le prompt envoyé au LLM."""
    sources_ctx = (chr(10) + chr(10)).join(_format_source_context(s) for s in req.sources)
    identity = ", ".join(req.identity_columns) if req.identity_columns else "a determiner"
    parts = [
        "Tu es un expert SQL et contrôle financier (LOD 1.2).",
        "Génère une requête SQL (dialecte SQLite) qui implémente les règles métier suivantes.",
        "",
        "=== SPEC METIER ===",
        req.business_spec,
        "",
        "=== SOURCES DISPONIBLES ===",
        sources_ctx,
        "",
        "=== CONTRAINTES DE SORTIE ===",
        f"- Colonnes d'identité de l'anomalie : {identity}",
        "- Retourner UNIQUEMENT les lignes en anomalie (statut KO)",
        "- Colonnes de sortie : colonnes d'identité + motif_anomalie (TEXT) + valeur_actuelle (TEXT) + valeur_attendue (TEXT)",
        "- Ajouter un commentaire SQL en tête expliquant chaque règle implémentée",
        "- Dialecte : SQLite strict (ILIKE -> UPPER/LOWER, pas de FULL OUTER JOIN)",
        "- Ne retourner QUE le bloc SQL, sans explication ni balise markdown",
        "",
        "Génère le SQL maintenant :",
    ]
    return chr(10).join(parts)
def _stub_sql(req: SqlGenRequest) -> str:
    """SQL stub retourné quand LLM désactivé — structure exploitable manuellement."""
    cols = ", ".join(req.identity_columns) if req.identity_columns else "id"
    tables = ", ".join(s.alias for s in req.sources)
    spec_summary = req.business_spec[:200].replace(chr(10), " ")
    first_table = req.sources[0].alias if req.sources else "source"
    lines = [
        "-- Mode hors-ligne : LLM désactivé (HERMES_LLM_ENABLED=False)",
        "-- Complétez cette requête manuellement ou activez Gemini dans la configuration.",
        "--",
        f"-- Sources disponibles : {tables}",
        f"-- Colonnes d'identité : {cols}",
        f"-- Spec métier (résumé) : {spec_summary}...",
        "",
        "SELECT",
        f"    {cols},",
        "    'A compléter' AS motif_anomalie,",
        "    NULL          AS valeur_actuelle,",
        "    NULL          AS valeur_attendue",
        f"FROM {first_table}",
        "WHERE",
        "    -- TODO : implémenter les conditions de détection d'anomalies",
        "    1 = 0  -- remplacer par les conditions réelles",
        f"ORDER BY {cols}",
    ]
    return chr(10).join(lines)
def _extract_sql(raw: str) -> str:
    """Extrait le bloc SQL de la réponse LLM (retire balises markdown si présentes)."""
    cleaned = re.sub(r"```(?:sql)?\s*", "", raw, flags=re.IGNORECASE)
    cleaned = re.sub(r"```", "", cleaned)
    return cleaned.strip()
# ---------------------------------------------------------------------------
# Service principal
# ---------------------------------------------------------------------------
_SYSTEM_INSTRUCTION = (
    "Tu es un expert SQL et contrôle financier de niveau LOD 1.2. "
    "Tu génères exclusivement des requêtes SQL SQLite correctes, lisibles et auditables. "
    "Tu ne fournis jamais d'explications en dehors du SQL lui-même."
)
class SqlGenService:
    """Génère une requête SQL à partir d'une spec métier via la plateforme GenAI MyCompany."""
    def __init__(self, cfg: Settings = _default_settings) -> None:
        self._cfg = cfg
    def generate(self, req: SqlGenRequest) -> SqlGenResponse:
        now = _dt.datetime.now(_dt.UTC).isoformat()
        sql_ref = f"{_slugify(req.control_id)}@v001"
        if not self._cfg.hermes_llm_enabled:
            logger.info("LLM désactivé — retour du stub SQL pour '%s'", req.control_id)
            return SqlGenResponse(
                id="",
                sql_query=_stub_sql(req),
                sql_ref=sql_ref,
                is_stub=True,
                generated_at=now,
            )
        prompt = _build_prompt(req)
        token = self._get_access_token()
        sql_query = self._call_llm(prompt, token)
        return SqlGenResponse(
            id="",
            sql_query=sql_query,
            sql_ref=sql_ref,
            is_stub=False,
            generated_at=now,
        )
    def _get_access_token(self) -> str:
        if self._cfg.use_openai_compatible:
            return ""  # aucun flux OAuth2 : la clé d'API est posée par OpenAICompatibleLLM
        try:
            response = httpx.post(
                self._cfg.hermes_llm_token_url,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                data={"grant_type": "client_credentials"},
                auth=(self._cfg.hermes_llm_client_id, self._cfg.hermes_llm_client_secret),
                verify=False,
                timeout=15.0,
            )
            response.raise_for_status()
            token = response.json().get("access_token")
            if not token:
                raise ValueError("Réponse token GenAI invalide : access_token absent.")
            return str(token)
        except httpx.HTTPStatusError as exc:
            logger.error(
                "Erreur obtention token GenAI %s : %s",
                exc.response.status_code,
                exc.response.text,
                exc_info=True,
            )
            raise
    def _call_llm(self, prompt: str, token: str) -> str:
        if self._cfg.use_openai_compatible:
            raw = OpenAICompatibleLLM(self._cfg).complete_text(_SYSTEM_INSTRUCTION, prompt, temperature=0.1, max_tokens=8192)
            if not raw:
                raise ValueError("Réponse LLM invalide : texte absent.")
            return _extract_sql(raw)
        url = self._cfg.hermes_llm_api_base_url.rstrip("/") + "/texts"
        payload = {
            "modelId": self._cfg.hermes_llm_model,
            "input": {
                "messages": [{"author": "USER", "contents": [{"text": prompt}]}],
                "systemInstructions": [{"text": _SYSTEM_INSTRUCTION}],
            },
            "generationConfig": {
                "temperature": 0.1,
                "outputMaxTokens": 8192,
                "topP": 0.0,
                "maxCandidates": 1,
                "outputFormat": "TEXT",
            },
        }
        try:
            response = httpx.post(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json=payload,
                verify=False,
                timeout=60.0,
            )
            response.raise_for_status()
            candidates = response.json().get("candidates", [])
            if not candidates:
                raise ValueError("Réponse GenAI LLM vide : aucun candidat retourné.")
            raw = candidates[0].get("text", "")
            if not raw:
                raise ValueError("Réponse GenAI LLM invalide : texte du candidat absent.")
            return _extract_sql(raw)
        except httpx.HTTPStatusError as exc:
            logger.error(
                "Erreur HTTP GenAI LLM %s : %s",
                exc.response.status_code,
                exc.response.text,
                exc_info=True,
            )
            raise
        except (KeyError, IndexError) as exc:
            logger.error("Réponse GenAI LLM inattendue : %s", exc, exc_info=True)
            raise ValueError("Réponse GenAI LLM invalide ou vide.") from exc
