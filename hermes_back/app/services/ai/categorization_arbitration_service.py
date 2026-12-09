"""Service d'arbitrage et de catégorisation IA des écritures manuelles.

Traite les lignes résiduelles en conflit ou non catégorisées (Missing)
en s'appuyant sur le référentiel des 27 macro-catégories et la base de connaissances
(83 sous-macros avec définitions métier) via le modèle LLM MyCompany.
"""
from __future__ import annotations
import contextvars
import json
import logging
import math
import sys
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4
from app.config import settings
from app.core import progress
from app.core.llm import build_chat_model
from app.core.prompts import load_prompts
logger = logging.getLogger(__name__)
class BatchArbitrationError(RuntimeError):
    """Erreur technique empêchant le traitement fiable d'un lot."""
class ArbitrationObservationError(RuntimeError):
    """Échec d'audit obligatoire, distinct d'un échec IA récupérable."""
class ArbitrationObserver:
    """Callbacks synchrones locaux à une capture, à utiliser depuis un seul worker.

    Les ressources contiennent les prompts/contexte sensibles exacts ; seul le
    callback de stockage doit les recevoir, jamais un logger. La déduplication
    porte sur (rôle, SHA-256 UTF-8), sans conserver leur contenu en mémoire.
    Les événements v1 sont un contrat de service, pas le schéma de provenance
    Parquet : le moteur devra fournir les liens occurrence/évaluation/décision.
    """
    def __init__(
        self,
        *,
        on_event: Callable[[dict[str, Any]], None],
        on_resource: Callable[[dict[str, Any]], None],
        capture_id: str | None = None,
    ) -> None:
        self.on_event = on_event
        self.on_resource = on_resource
        self.capture_id = capture_id or uuid4().hex
        self._call_number = 0
        self._resource_ids: set[str] = set()
    def next_call_id(self) -> str:
        self._call_number += 1
        return f"{self.capture_id}:{self._call_number}"
    @staticmethod
    def _deliver(callback: Callable[[dict[str, Any]], None], payload: dict[str, Any]) -> None:
        try:
            callback(deepcopy(payload))
        except Exception:
            # Callback exceptions may contain financial data or resource content.
            logger.exception("Échec du callback de capture IA", exc_info=False)
            raise ArbitrationObservationError("Échec du callback de capture IA") from None
    def emit(self, context: dict[str, Any], event: str, **values: Any) -> None:
        self._deliver(self.on_event, {**context, "schema_version": 1, "event": event, **values})
    def resource(self, role: str, content: str) -> str:
        digest = sha256(content.encode("utf-8")).hexdigest()
        resource_id = f"{role}:sha256:{digest}"
        if resource_id not in self._resource_ids:
            self._deliver(
                self.on_resource,
                {
                    "schema_version": 1,
                    "capture_id": self.capture_id,
                    "resource_id": resource_id,
                    "role": role,
                    "sha256": digest,
                    "encoding": "utf-8",
                    "content": content,
                },
            )
            self._resource_ids.add(resource_id)
        return resource_id
class _BufferedObserver(ArbitrationObserver):
    """Observateur d'un lot traité en parallèle : enregistre sans rien livrer.

    Les appels reçoivent des numéros locaux provisoires ; `replay_into` livre ensuite
    tout à l'observateur réel, dans l'ordre d'émission, en renumérotant les appels et en
    dédupliquant les ressources comme l'aurait fait un traitement séquentiel. Une instance
    par lot et par thread : aucun état partagé.
    """
    _LOCAL_PREFIX = "\x00local:"
    def __init__(self, capture_id: str) -> None:
        super().__init__(on_event=self._unused, on_resource=self._unused, capture_id=capture_id)
        self._records: list[tuple[str, dict[str, Any]]] = []
    @staticmethod
    def _unused(_payload: dict[str, Any]) -> None:  # pragma: no cover - jamais appelé
        raise AssertionError("buffered observer must not deliver")
    def next_call_id(self) -> str:
        self._call_number += 1
        return f"{self._LOCAL_PREFIX}{self._call_number}"
    def emit(self, context: dict[str, Any], event: str, **values: Any) -> None:
        # Copie immédiate : l'appelant continue de muter `context` (ex. response_ref).
        self._records.append(("event", deepcopy({**context, "schema_version": 1, "event": event, **values})))
    def resource(self, role: str, content: str) -> str:
        digest = sha256(content.encode("utf-8")).hexdigest()
        resource_id = f"{role}:sha256:{digest}"
        self._records.append(("resource", {"role": role, "content": content}))
        return resource_id
    def replay_into(self, target: ArbitrationObserver) -> None:
        """Livre les enregistrements à `target` ; propage ArbitrationObservationError."""
        call_ids: dict[str, str] = {}
        for kind, payload in self._records:
            if kind == "resource":
                target.resource(payload["role"], payload["content"])
                continue
            local = payload.get("call_id")
            if isinstance(local, str) and local.startswith(self._LOCAL_PREFIX):
                if local not in call_ids:
                    call_ids[local] = target.next_call_id()
                payload = {**payload, "call_id": call_ids[local]}
            target._deliver(target.on_event, payload)
_DEFAULT_KNOWLEDGE_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "controls" / "manual_entries_categorization" / "categorization_knowledge.json"
)
_DEFAULT_RULES_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "controls" / "manual_entries_categorization" / "categorization_rules.json"
)
_DEFAULT_EVENT_GLOSSARY_PATH = _DEFAULT_RULES_PATH.with_name("accounting_event_glossary.json")
# Colonnes pertinentes transmises au LLM pour décider de l'arbitrage
OD_CONTEXT_COLUMNS = [
    "Management_Application",
    "Management_Application_Description",
    "Accounting_Application",
    "Accounting_Event_Code",
    "RDJ_Product_Code",
    "Accounting_Entry_Comment",
    "eMatch_Product",
    "ematch_produit",
    "Correction_Type_Detail",
    "Correction_Status_Label",
    "Section",
    "Section_Service",
    "BU3_BU5_ShortName",
    "Entity_ShortName",
    "Entity_FullName",
    "Localisation",
    "Desk",
    "PCI",
    "PCI_Description",
    "Accounting_Type",
    "Accounting_Result",
    "Accounting_Result_df",
    "Accouting_PnL_Type",
    "Account_Typology",
    "PCI_Classification",
    "Net_Amount_Accounting_Ccy",
    "Accounting_Ccy",
    "Net_Amount_Base_Ccy",
    "Base_Ccy",
    "Accounting_Date",
    "Value_Date",
    "Imputation_Date",
    "Accounting_Interpretation_Date",
    "GEAC_Value_Date",
    "Closing_Year",
    "Closing_Month",
    "Contract_Start_Date",
    "Contract_End_Date",
    "Mnemo_External_Party_FM",
    "Macro_Category_OD",
    "Submacro_Category_OD",
]
@dataclass(frozen=True)
class ArbitrationResult:
    """Résultat d'arbitrage pour une ligne."""
    row_id: int
    macro_category: str
    submacro_category: str
    confidence: float
    rationale: str
    technical_failure: bool = False
class CategorizationArbitrationService:
    """Service d'arbitrage IA pour les écritures manuelles résiduelles."""
    def __init__(
        self,
        knowledge_path: Path | None = None,
        rules_path: Path | None = None,
        model_name: str | None = None,
        confidence_threshold: float = 0.01,
        batch_size: int = 30,
        max_split_depth: int = 4,
        effective_rules: list[dict[str, Any]] | None = None,
        ml_assist: bool = False,
        defer_knowledge: bool = False,
        concurrency: int | None = None,
    ) -> None:
        self.knowledge_path = knowledge_path or _DEFAULT_KNOWLEDGE_PATH
        self.rules_path = rules_path or _DEFAULT_RULES_PATH
        self.confidence_threshold = confidence_threshold
        self.batch_size = batch_size
        self.concurrency = settings.categorization_ai_concurrency if concurrency is None else concurrency
        if self.concurrency < 1:
            raise ValueError("concurrency doit être supérieur ou égal à 1")
        self.max_split_depth = max_split_depth
        self.model_name = model_name
        self._effective_rules = effective_rules
        self.ml_assist = ml_assist
        self._knowledge_loaded = False
        if not defer_knowledge:
            self._ensure_knowledge()
    def _ensure_knowledge(self) -> None:
        if self._knowledge_loaded:
            return
        self._load_knowledge()
        with _DEFAULT_EVENT_GLOSSARY_PATH.open(encoding="utf-8") as glossary_file:
            event_glossary = json.load(glossary_file)
        self.event_glossary_source = event_glossary["source"]
        self.event_glossary = event_glossary["events"]
        self.event_contexts = event_glossary.get("event_contexts", [])
        self._knowledge_loaded = True
    def _load_knowledge(self) -> None:
        """Charge le catalogue des catégories canoniques et le résumé de connaissances."""
        catalogue = self._run_catalogue() if self._effective_rules is not None else None
        self.allowed_macro_categories: list[str]
        if catalogue is not None:
            self.allowed_macro_categories = sorted(catalogue)
        elif self.rules_path.exists():
            with open(self.rules_path, "r", encoding="utf-8") as f:
                rules_data = json.load(f)
            self.allowed_macro_categories = sorted(rules_data.get("macro_categories", []))
        else:
            self.allowed_macro_categories = []
        self.allowed_macros_set: set[str] = set(self.allowed_macro_categories)
        self.allowed_submacros_by_macro: dict[str, set[str]] = {}
        self._canonical_macro_by_normalized: dict[str, str] = {m.strip().lower(): m for m in self.allowed_macro_categories}
        self._taxonomy_by_macro: dict[str, dict[str, Any]] = {}
        taxonomy: list[dict[str, Any]] = []
        if self.knowledge_path.exists():
            with open(self.knowledge_path, "r", encoding="utf-8") as f:
                kb_data = json.load(f)
            categories = kb_data.get("categories", {})
            for macro_name, m_data in categories.items():
                if macro_name not in self.allowed_macros_set:
                    continue
                submacros = m_data.get("submacro_categories", {})
                known_submacros = m_data.get("known_submacros_from_rules", [])
                # Regrouper les sous-macros autorisées
                all_sm_names = set(submacros.keys())
                for sm in known_submacros:
                    if not str(sm).startswith(("{dynamic:", "{expression_v1:")):
                        all_sm_names.add(sm)
                if catalogue is not None:
                    all_sm_names = catalogue[macro_name]
                self.allowed_submacros_by_macro[macro_name] = all_sm_names
                macro_tax = {
                    "macro_category": macro_name,
                    "description": m_data.get("description", ""),
                    "notes": m_data.get("notes", ""),
                    "submacro_categories": [
                        {
                            "name": name,
                            "definition": submacros.get(name, {}).get("definition", ""),
                            "scope_pnl_bs": submacros.get(name, {}).get("scope_pnl_bs", ""),
                            "desk_contexts": submacros.get(name, {}).get("desk_contexts", {}),
                        }
                        for name in sorted(all_sm_names)
                    ],
                }
                self._taxonomy_by_macro[macro_name] = macro_tax
                taxonomy.append(macro_tax)
        if catalogue is not None:
            for macro, submacros in catalogue.items():
                self.allowed_submacros_by_macro[macro] = set(submacros)
                if macro not in self._taxonomy_by_macro:
                    macro_tax = {
                        "macro_category": macro,
                        "description": "",
                        "notes": "",
                        "submacro_categories": [{"name": name, "definition": ""} for name in sorted(submacros)],
                    }
                    self._taxonomy_by_macro[macro] = macro_tax
                    taxonomy.append(macro_tax)
        self.knowledge_summary_text = json.dumps(taxonomy, ensure_ascii=False, indent=2)
    def _run_catalogue(self) -> dict[str, set[str]]:
        """Use declared static outputs only, never AST guards or fallback values."""
        catalogue: dict[str, set[str]] = {}
        for rule in self._effective_rules or []:
            if not rule.get("enabled", True) or rule.get("submacro_only"):
                continue
            macro = self._static_rule_output(rule, "macro")
            if not isinstance(macro, str) or not macro.strip() or macro == "Missing" or macro.startswith("{"):
                continue
            submacros = catalogue.setdefault(macro, set())
            submacro = self._static_rule_output(rule, "submacro")
            if (
                not rule.get("macro_only")
                and isinstance(submacro, str)
                and submacro.strip()
                and submacro != "Missing"
                and not submacro.startswith(("{dynamic:", "{expression_v1:"))
            ):
                submacros.add(submacro)
        return catalogue
    def effective_ml_taxonomy(self) -> dict[str, Any]:
        """Shared import/deployment contract derived from actual enabled rules."""
        from app.domain.categorization_ml_data import digest
        rules = sorted(self._effective_rules or [], key=lambda rule: rule["rule_id"])
        return {
            "revision": digest(rules),
            "macro_submacro_mapping": {
                macro: sorted(submacros) or ["{dynamic: unavailable}"] for macro, submacros in sorted(self._run_catalogue().items())
            },
        }
    def _sanitized_assistance(self, value: Any, imposed_macro: str | None = None) -> dict[str, Any] | None:
        """Only bounded, admissible suggestions and minimized historical data."""
        if not self.ml_assist or not isinstance(value, dict):
            return None
        def pair(item: Any) -> bool:
            return (
                isinstance(item, dict)
                and isinstance(item.get("macro"), str)
                and isinstance(item.get("submacro"), str)
                and item["submacro"] in self.allowed_submacros_by_macro.get(item["macro"], set())
                and (imposed_macro is None or item["macro"] == imposed_macro)
            )
        suggestions = []
        for item in value.get("suggestions", [])[:3] if isinstance(value.get("suggestions"), list) else []:
            score = item.get("score") if isinstance(item, dict) else None
            if pair(item) and score is not None and type(score) in {int, float} and math.isfinite(score) and 0 <= score <= 1:
                suggestions.append({"macro": item["macro"], "submacro": item["submacro"], "score": score})
        from app.domain.categorization_ml_data import FEATURES
        neighbors = []
        for item in value.get("neighbors", [])[:3] if isinstance(value.get("neighbors"), list) else []:
            if not pair(item):
                continue
            neighbor = {"macro": item["macro"], "submacro": item["submacro"], "data_untrusted": True}
            for key in ("reference", "period"):
                if isinstance(item.get(key), str):
                    neighbor[key] = item[key][:120]
            features = item.get("features")
            if isinstance(features, dict):
                neighbor["features"] = {
                    key: text[:120]
                    for key, text in features.items()
                    if key in FEATURES and key in OD_CONTEXT_COLUMNS and isinstance(text, str)
                }
            matched = item.get("matched_features")
            if isinstance(matched, list):
                neighbor["matched_features"] = [key for key in matched[: len(FEATURES)] if isinstance(key, str) and key in FEATURES]
            similarity = item.get("lexical_similarity")
            if type(similarity) in {int, float} and math.isfinite(similarity) and 0 <= similarity <= 1:
                neighbor["lexical_similarity"] = similarity
            neighbors.append(neighbor)
        result = {"suggestions": suggestions, "neighbors": neighbors, "data_untrusted": True, "non_exclusive": True}
        if value.get("score_kind") in {"uncalibrated_joint", "uncalibrated_conditional"}:
            result["score_kind"] = value["score_kind"]
        while len(json.dumps(result, ensure_ascii=True).encode()) > 4096 and neighbors:
            neighbors.pop()
        return result if len(json.dumps(result, ensure_ascii=True).encode()) <= 4096 else None
    @staticmethod
    def _static_rule_output(rule: dict[str, Any], dimension: str) -> str | None:
        ast = rule.get(f"{dimension}_assignment_expression")
        if ast is None:
            return rule.get(f"{dimension}_category")
        if ast.get("type") != "call" or ast.get("name") != "if" or len(ast.get("args", [])) != 3:
            return None
        condition, output, fallback = ast["args"]
        category = "Macro_Category" if dimension == "macro" else "Submacro_Category"
        if (
            condition.get("type") == "binary"
            and condition.get("op") in {"<>", "!="}
            and condition.get("left", {}).get("type") == "column"
            and condition["left"].get("value") == category
            and condition.get("right", {}).get("type") == "literal"
            and condition["right"].get("value") == "Missing"
            and output.get("type") == "column"
            and output.get("value") == category
        ):
            if fallback.get("type") != "call" or fallback.get("name") != "if" or len(fallback.get("args", [])) != 3:
                return None
            output = fallback["args"][1]
        return output.get("value") if output.get("type") == "literal" and isinstance(output.get("value"), str) else None
    # Macros avec sous-macros dynamiques exclues du catalogue fermé de complétion IA
    DYNAMIC_SUBMACRO_MACROS = frozenset(
        {
            "Cut off",
            "D1 PnL",
            "Input Error",
            "Issuance Sections",
            "Pnl reversal",
            "Books transferts",
            "Books transfers",
            "Specific packages",
        }
    )
    def submacro_catalogue(self, macro: str | None) -> frozenset[str] | None:
        """Retourne le catalogue fermé et non vide des sous-macros pour une macro donnée.

        Effectue un appariement canonique (strip + insensible à la casse).
        Retourne None si la macro est absente, hors référentiel, sans sous-macro fermée
        ou à sous-macro dynamique.
        """
        self._ensure_knowledge()
        if not macro or not isinstance(macro, str):
            return None
        cleaned = macro.strip()
        if not cleaned:
            return None
        canonical = self._canonical_macro_by_normalized.get(cleaned.lower())
        if not canonical:
            return None
        if self._effective_rules is None and canonical in self.DYNAMIC_SUBMACRO_MACROS:
            return None
        submacros = self.allowed_submacros_by_macro.get(canonical)
        if not submacros:
            return None
        return frozenset(submacros)
    def _knowledge_summary_for(self, macros: set[str] | list[str]) -> str:
        """Génère le résumé de connaissances JSON restreint aux macros demandées."""
        canonical_macros: list[str] = []
        for m in sorted(macros):
            if not isinstance(m, str):
                continue
            canonical = self._canonical_macro_by_normalized.get(m.strip().lower())
            if canonical and canonical not in canonical_macros:
                canonical_macros.append(canonical)
        taxonomy = [self._taxonomy_by_macro[canonical] for canonical in canonical_macros if canonical in self._taxonomy_by_macro]
        return json.dumps(taxonomy, ensure_ascii=False, indent=2)
    def arbitrate_batch(
        self,
        entries: list[dict[str, Any]],
        llm_model: Any | None = None,
        mode: Literal["full", "submacro_only"] = "full",
        *,
        observer: ArbitrationObserver | None = None,
        batch_id: str | None = None,
        attempt_path: tuple[int, ...] = (),
    ) -> list[ArbitrationResult]:
        """Arbitre un lot d'écritures en une seule invocation LLM.

        Une réponse valide peut rester partielle : les lignes absentes sont
        matérialisées comme non résolues afin de garantir une sortie complète.
        Les erreurs techniques sont propagées à l'orchestrateur résilient.
        """
        if not entries:
            return []
        self._ensure_knowledge()
        # Préparation du prompt selon le mode
        if mode == "submacro_only":
            prompts = (
                load_prompts("categorize_submacro_completion", version="v003")
                if self.ml_assist
                else load_prompts("categorize_submacro_completion")
            )
            batch_macros = {str(entry["imposed_macro"]) for entry in entries if entry.get("imposed_macro")}
            knowledge_text = self._knowledge_summary_for(batch_macros)
            system_text = prompts.render(
                "system",
                knowledge_summary=knowledge_text,
            )
        else:
            prompts = load_prompts("categorize_arbitration", version="v006") if self.ml_assist else load_prompts("categorize_arbitration")
            allowed_list_str = "\n".join(f"- {m}" for m in self.allowed_macro_categories)
            knowledge_text = self.knowledge_summary_text
            system_text = prompts.render(
                "system",
                allowed_macro_categories=allowed_list_str,
                knowledge_summary=self.knowledge_summary_text,
                event_codes=self._event_codes_text(),
            )
        if self.ml_assist:
            family = "categorize_submacro_completion" if mode == "submacro_only" else "categorize_arbitration"
            # Pin the base as well: later CHAMPION changes cannot alter assistance.
            base = prompts
            baseline_system = base.render(
                "system",
                knowledge_summary=knowledge_text,
                allowed_macro_categories="\n".join(f"- {m}" for m in self.allowed_macro_categories),
                event_codes=self._event_codes_text(),
            )
            prompts = load_prompts(family, version="v004" if mode == "submacro_only" else "v005")
            system_text = prompts.render("system", baseline_system=baseline_system)
        entries_json = json.dumps(
            [self._with_event_glossary(entry, include_event_contexts=mode == "full") for entry in entries],
            ensure_ascii=False,
            indent=2,
        )
        user_text = prompts.render("user", entries_json=entries_json)
        model = llm_model or build_chat_model(
            model_name=self.model_name or "gemini-3.0-flash",
            temperature=0.0,
        )
        messages = [
            {"role": "system", "content": system_text},
            {"role": "user", "content": user_text},
        ]
        audit_context: dict[str, Any] = {}
        if observer is not None:
            audit_context = {
                "capture_id": observer.capture_id,
                "call_id": observer.next_call_id(),
                "batch_id": batch_id or "0",
                "attempt_path": list(attempt_path),
                "mode": mode,
                "row_ids": [self._entry_row_id(entry) for entry in entries],
                "provider": self._model_metadata(model, "provider") or ("MyCompany" if type(model).__name__ == "MyCompanyChatModel" else None),
                "model": self._model_metadata(model, "model_name") or self._model_metadata(model, "model"),
                "model_version": self._model_metadata(model, "model_version"),
                "prompt_name": "categorize_submacro_completion" if mode == "submacro_only" else "categorize_arbitration",
                "prompt_version": getattr(prompts, "version", None),
                "resource_refs": {
                    "system_prompt": observer.resource("system_prompt", system_text),
                    "user_prompt": observer.resource("user_prompt", user_text),
                    "context": observer.resource("context", entries_json),
                    "knowledge": observer.resource("knowledge", knowledge_text),
                    "catalogue": observer.resource(
                        "catalogue",
                        json.dumps(
                            {macro: sorted(submacros) for macro, submacros in sorted(self.allowed_submacros_by_macro.items())},
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                    ),
                },
            }
            observer.emit(audit_context, "call_started")
        try:
            response = model.invoke(messages)
        except ArbitrationObservationError:
            raise
        except Exception as exc:
            if observer is not None:
                observer.emit(audit_context, "call_failed", outcome="invoke_error", error_type=type(exc).__name__)
                self._audit_failed_rows(observer, audit_context, "invoke_error")
            raise BatchArbitrationError(f"Échec d'appel LLM: {exc}") from exc
        raw = response.content if hasattr(response, "content") else str(response)
        # Extraction JSON
        parsed_results: list[ArbitrationResult] = []
        try:
            data = self._parse_json_payload(str(raw))
        except ArbitrationObservationError:
            raise
        except Exception as exc:
            if observer is not None:
                observer.emit(audit_context, "call_failed", outcome="parse_error", error_type=type(exc).__name__)
                self._audit_failed_rows(observer, audit_context, "parse_error")
            raise BatchArbitrationError(f"Échec de parsing de la réponse LLM: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("arbitrations"), list):
            if observer is not None:
                observer.emit(audit_context, "call_failed", outcome="invalid_response_shape", error_type=None)
                for entry in entries:
                    observer.emit(
                        audit_context,
                        "row_result",
                        row_id=self._entry_row_id(entry),
                        outcome="invalid_response_shape",
                        **self._audit_proposal(None),
                        confidence_threshold=self.confidence_threshold,
                    )
            if len(entries) == 1:
                single_macro = str(entries[0].get("imposed_macro", "Missing")).strip() if mode == "submacro_only" else "Missing"
                return [
                    ArbitrationResult(
                        row_id=self._entry_row_id(entries[0]),
                        macro_category=single_macro,
                        submacro_category="Missing",
                        confidence=0.0,
                        rationale="Invalid or missing LLM response",
                        technical_failure=True,
                    )
                ]
            raise BatchArbitrationError("Réponse LLM sans tableau 'arbitrations'")
        arbitrations_list = data["arbitrations"]
        arbitrations_by_row: dict[int, dict[str, Any]] = {}
        for item in arbitrations_list:
            if isinstance(item, dict) and "row_id" in item:
                try:
                    rid = int(item["row_id"])
                    arbitrations_by_row[rid] = item
                except (ValueError, TypeError):
                    continue
        if observer is not None:
            # Project before any legacy score coercion or rejection. Free text and
            # unknown labels are not retained in the sanitized response resource.
            imposed_by_id = {self._entry_row_id(entry): entry.get("imposed_macro") for entry in entries}
            sanitized = [
                {
                    "row_id": row_id,
                    **self._audit_proposal(item, imposed_macro=imposed_by_id.get(row_id) if mode == "submacro_only" else None),
                }
                for row_id, item in arbitrations_by_row.items()
            ]
            response_ref = observer.resource("sanitized_response", json.dumps(sanitized, ensure_ascii=False, allow_nan=False))
            audit_context["response_ref"] = response_ref
            observer.emit(audit_context, "response_captured", outcome="parsed")
        for entry in entries:
            raw_row_id = entry.get("row_id")
            try:
                row_id = int(raw_row_id) if raw_row_id is not None else -1
            except (ValueError, TypeError):
                row_id = -1
            default_macro = str(entry.get("imposed_macro", "Missing")).strip() if mode == "submacro_only" else "Missing"
            audit_proposal = (
                self._audit_proposal(arbitrations_by_row.get(row_id), imposed_macro=default_macro if mode == "submacro_only" else None)
                if observer is not None
                else {}
            )
            if row_id in arbitrations_by_row:
                item = arbitrations_by_row[row_id]
                submacro = str(item.get("submacro_category") or "Missing").strip() or "Missing"
                try:
                    conf = float(item.get("confidence", 0.0))
                except (ValueError, TypeError):
                    conf = 0.0
                    logger.info("AI response validation: row_id=%d mode=%s reason=invalid_confidence", row_id, mode)
                if "confidence" not in item:
                    logger.info("AI response validation: row_id=%d mode=%s reason=missing_confidence", row_id, mode)
                if not math.isfinite(conf) or not 0.0 <= conf <= 1.0:
                    conf = 0.0
                    logger.info("AI response validation: row_id=%d mode=%s reason=invalid_confidence_range", row_id, mode)
                raw_rationale = item.get("rationale")
                rationale = "" if raw_rationale is None else str(raw_rationale).strip()
                if mode == "submacro_only":
                    # En mode submacro_only, la macro est toujours la macro imposée
                    macro = default_macro
                    allowed_catalogue = self.submacro_catalogue(macro)
                    if not allowed_catalogue or submacro == "Missing":
                        submacro = "Missing"
                        if not allowed_catalogue:
                            conf = 0.0
                            logger.info("AI response validation: row_id=%d mode=%s reason=no_submacro_catalogue", row_id, mode)
                    elif submacro not in allowed_catalogue:
                        matched = next((s for s in allowed_catalogue if s.lower() == submacro.lower()), None)
                        if matched:
                            submacro = matched
                        else:
                            logger.info("Sous-macro non reconnue pour la macro imposée; repli sur Missing")
                            logger.info("AI response validation: row_id=%d mode=%s reason=unknown_submacro", row_id, mode)
                            submacro = "Missing"
                else:
                    macro = str(item.get("macro_category") or "Missing").strip() or "Missing"
                    # Validation stricte : la macro doit faire partie du référentiel
                    if macro == "Missing":
                        submacro = "Missing"
                    elif macro not in self.allowed_macros_set:
                        logger.warning("LLM a proposé une macro hors référentiel")
                        logger.warning("AI response validation: row_id=%d mode=%s reason=unknown_macro", row_id, mode)
                        rationale = " ".join(part for part in (rationale, f"Rejected: Unknown macro ({macro})") if part)
                        macro = "Missing"
                        submacro = "Missing"
                        conf = 0.0
                    else:
                        # Validation / assainissement de la sous-macro si une liste fermée existe
                        known_sm = self.allowed_submacros_by_macro.get(macro)
                        if (
                            (known_sm or self._effective_rules is not None)
                            and submacro != "Missing"
                            and submacro not in (known_sm or set())
                        ):
                            # Recherche insensible à la casse
                            matched = next((s for s in (known_sm or set()) if s.lower() == submacro.lower()), None)
                            if matched:
                                submacro = matched
                            else:
                                logger.info("Sous-macro non reconnue pour la macro; repli sur Missing")
                                logger.info("AI response validation: row_id=%d mode=%s reason=unknown_submacro", row_id, mode)
                                submacro = "Missing"
                parsed_results.append(
                    ArbitrationResult(
                        row_id=row_id,
                        macro_category=macro,
                        submacro_category=submacro,
                        confidence=conf,
                        rationale=rationale,
                    )
                )
            else:
                logger.info("AI response validation: row_id=%d mode=%s reason=missing_row", row_id, mode)
                parsed_results.append(
                    ArbitrationResult(
                        row_id=row_id,
                        macro_category=default_macro,
                        submacro_category="Missing",
                        confidence=0.0,
                        rationale="Not processed or missing from the LLM response",
                    )
                )
            if observer is not None:
                result = parsed_results[-1]
                observer.emit(
                    audit_context,
                    "row_result",
                    row_id=row_id,
                    outcome="returned" if row_id in arbitrations_by_row else "missing_row",
                    **audit_proposal,
                    returned_macro=self._audit_category(result.macro_category, self.allowed_macros_set)[0],
                    returned_submacro=self._audit_category(
                        result.submacro_category, self.allowed_submacros_by_macro.get(result.macro_category, set())
                    )[0],
                    returned_confidence=result.confidence if math.isfinite(result.confidence) else None,
                    confidence_threshold=self.confidence_threshold,
                    legacy_threshold_met=result.confidence >= self.confidence_threshold,
                    category_rejected=(
                        audit_proposal.get("macro_status") in {"unknown", "invalid"}
                        or audit_proposal.get("submacro_status") in {"unknown", "invalid"}
                    ),
                )
        if observer is not None:
            observer.emit(audit_context, "call_completed", outcome="returned", result_count=len(parsed_results))
        return parsed_results
    @staticmethod
    def _model_metadata(model: Any, attribute: str) -> str | None:
        value = getattr(model, attribute, None)
        return value if isinstance(value, str) else None
    @staticmethod
    def _audit_category(value: Any, catalogue: set[str]) -> tuple[str | None, str]:
        if value is None or value == "Missing":
            return None, "absent"
        if not isinstance(value, str):
            return None, "invalid"
        cleaned = value.strip()
        if not cleaned or cleaned == "Missing":
            return None, "absent"
        canonical = next((name for name in sorted(catalogue) if name.lower() == cleaned.lower()), None)
        return canonical, "known" if canonical is not None else "unknown"
    def _audit_failed_rows(self, observer: ArbitrationObserver, context: dict[str, Any], outcome: str) -> None:
        for row_id in context["row_ids"]:
            observer.emit(
                context,
                "row_result",
                row_id=row_id,
                outcome=outcome,
                **self._audit_proposal(None),
                confidence_threshold=self.confidence_threshold,
            )
    def _audit_proposal(self, item: dict[str, Any] | None, *, imposed_macro: Any = None) -> dict[str, Any]:
        item = item or {}
        score_status, score_value = "absent", None
        if "confidence" in item:
            try:
                score = float(item["confidence"])
            except (ValueError, TypeError, OverflowError):
                score_status = "invalid"
            else:
                if not math.isfinite(score):
                    score_status = "nonfinite"
                else:
                    score_value = score
                    score_status = "known" if 0 <= score <= 1 else "outside_range"
        macro, macro_status = self._audit_category(item.get("macro_category"), self.allowed_macros_set)
        context_macro = self._audit_category(imposed_macro, self.allowed_macros_set)[0] if imposed_macro is not None else macro
        submacro, submacro_status = self._audit_category(
            item.get("submacro_category"), self.allowed_submacros_by_macro.get(context_macro or "", set())
        )
        return {
            "score_status": score_status,
            "score_value": score_value,
            "proposed_macro": macro,
            "macro_status": macro_status,
            "proposed_submacro": submacro,
            "submacro_status": submacro_status,
        }
    def _event_codes_text(self) -> str:
        """Liste `CODE: label` des event codes du glossaire, pour le system prompt."""
        return "\n".join(f"{code}: {definition['label']}" for code, definition in self.event_glossary.items())
    def _with_event_glossary(self, entry: dict[str, Any], *, include_event_contexts: bool) -> dict[str, Any]:
        enriched = {key: value for key, value in entry.items() if key not in {"code_glossary", "event_contexts", "assistance"}}
        assistance = self._sanitized_assistance(entry.get("assistance"), entry.get("imposed_macro"))
        if assistance is not None:
            enriched["assistance"] = assistance
        raw_code = entry.get("Accounting_Event_Code")
        code = raw_code.strip() if isinstance(raw_code, str) else ""
        definition = self.event_glossary.get(code)
        if definition is not None:
            enriched["code_glossary"] = [
                {
                    "field": "Accounting_Event_Code",
                    "code": code,
                    "label": definition["label"],
                    "source": {
                        **self.event_glossary_source,
                        "row": definition["row"],
                    },
                }
            ]
        if include_event_contexts and code:
            contexts = [
                context
                for context in self.event_contexts
                if code in (context["opening_code"], context["amortization_code"], context["closing_code"])
            ]
            if contexts:
                enriched["event_contexts"] = deepcopy(contexts)
        return enriched
    def arbitrate_batch_resilient(
        self,
        entries: list[dict[str, Any]],
        llm_model: Any | None = None,
        *,
        depth: int = 0,
        mode: Literal["full", "submacro_only"] = "full",
        observer: ArbitrationObserver | None = None,
        batch_id: str | None = None,
        attempt_path: tuple[int, ...] = (),
    ) -> list[ArbitrationResult]:
        """Traite un lot et le subdivise en cas d'échec technique."""
        if not entries:
            return []
        try:
            if observer is None:
                return self.arbitrate_batch(entries, llm_model=llm_model, mode=mode)
            return self.arbitrate_batch(
                entries, llm_model=llm_model, mode=mode, observer=observer, batch_id=batch_id, attempt_path=attempt_path
            )
        except ArbitrationObservationError:
            raise
        except BatchArbitrationError as exc:
            if len(entries) > 1 and depth < self.max_split_depth:
                midpoint = len(entries) // 2
                logger.warning(
                    "Lot IA de %d lignes en échec à la profondeur %d; découpage en %d/%d: %s",
                    len(entries),
                    depth,
                    midpoint,
                    len(entries) - midpoint,
                    type(exc).__name__,
                )
                if observer is None:
                    return [
                        *self.arbitrate_batch_resilient(entries[:midpoint], llm_model=llm_model, depth=depth + 1, mode=mode),
                        *self.arbitrate_batch_resilient(entries[midpoint:], llm_model=llm_model, depth=depth + 1, mode=mode),
                    ]
                return [
                    *self.arbitrate_batch_resilient(
                        entries[:midpoint],
                        llm_model=llm_model,
                        depth=depth + 1,
                        mode=mode,
                        observer=observer,
                        batch_id=batch_id,
                        attempt_path=(*attempt_path, 0),
                    ),
                    *self.arbitrate_batch_resilient(
                        entries[midpoint:],
                        llm_model=llm_model,
                        depth=depth + 1,
                        mode=mode,
                        observer=observer,
                        batch_id=batch_id,
                        attempt_path=(*attempt_path, 1),
                    ),
                ]
            logger.error(
                "Échec définitif de l'arbitrage IA pour %d ligne(s): %s",
                len(entries),
                type(exc).__name__,
            )
            return [
                ArbitrationResult(
                    row_id=self._entry_row_id(entry),
                    macro_category=str(entry.get("imposed_macro", "Missing")).strip() if mode == "submacro_only" else "Missing",
                    submacro_category="Missing",
                    confidence=0.0,
                    rationale="Technical AI arbitration failure. Human review required.",
                    technical_failure=True,
                )
                for entry in entries
            ]
    def arbitrate_all(
        self,
        entries: list[dict[str, Any]],
        llm_model: Any | None = None,
        mode: Literal["full", "submacro_only"] = "full",
        *,
        observer: ArbitrationObserver | None = None,
        batch_id: str | None = None,
    ) -> list[ArbitrationResult]:
        """Découpe en sous-lots de taille self.batch_size et traite l'ensemble.

        L'avancement lot par lot est suivi dans `execution_steps` quand l'appelant a ouvert
        `progress.ai_step(clé, libellé)` (un lot = un appel LLM : écriture naturellement espacée).

        En mode submacro_only, trie les entrées par macro canonique avant
        découpage global pour remplir les lots et focaliser le contexte, tout en
        restaurant fidèlement l'ordre d'entrée dans le retour.
        """
        results: list[ArbitrationResult] = []
        if self.batch_size <= 0:
            raise ValueError("batch_size doit être strictement positif")
        if not entries:
            return []
        self._ensure_knowledge()
        # Construction des lots d'exécution
        if mode == "submacro_only":
            sorted_entries = sorted(
                entries,
                key=lambda entry: self._canonical_macro_by_normalized.get(str(entry.get("imposed_macro", "")).strip().lower(), ""),
            )
            batches = [sorted_entries[i : i + self.batch_size] for i in range(0, len(sorted_entries), self.batch_size)]
        else:
            batches = [entries[i : i + self.batch_size] for i in range(0, len(entries), self.batch_size)]
        reporter = progress.current()
        progress_step = progress.current_ai_step()
        if progress_step is not None:
            reporter.start(progress_step[0], total=len(batches), unit="batches", label=progress_step[1])
        def batch_done() -> None:
            if progress_step is not None:
                reporter.advance(progress_step[0])
            else:
                reporter.heartbeat()
        batch_ids = [f"{batch_id}:{index}" if batch_id is not None else str(index) for index in range(len(batches))]
        if self.concurrency == 1 or len(batches) == 1:
            for batch, current_batch_id in zip(batches, batch_ids, strict=True):
                results.extend(self._arbitrate_one_batch(batch, llm_model, mode, observer, current_batch_id))
                batch_done()
        else:
            results.extend(self._arbitrate_batches_concurrently(batches, batch_ids, llm_model, mode, observer, batch_done))
        if progress_step is not None:
            reporter.finish(progress_step[0])
        expected_ids = [self._entry_row_id(entry) for entry in entries]
        results_by_id = {result.row_id: result for result in results}
        if len(results_by_id) != len(expected_ids) or any(row_id not in results_by_id for row_id in expected_ids):
            logger.error("Réponse d'arbitrage incomplète après récupération des lots")
            entry_by_id = {self._entry_row_id(entry): entry for entry in entries}
            return [
                results_by_id.get(
                    row_id,
                    ArbitrationResult(
                        row_id=row_id,
                        macro_category=(
                            str(entry_by_id.get(row_id, {}).get("imposed_macro", "Missing")).strip()
                            if mode == "submacro_only"
                            else "Missing"
                        ),
                        submacro_category="Missing",
                        confidence=0.0,
                        rationale="Row missing from the AI arbitration result",
                        technical_failure=True,
                    ),
                )
                for row_id in expected_ids
            ]
        return [results_by_id[row_id] for row_id in expected_ids]
    def _arbitrate_one_batch(
        self,
        batch: list[dict[str, Any]],
        llm_model: Any | None,
        mode: Literal["full", "submacro_only"],
        observer: ArbitrationObserver | None,
        current_batch_id: str,
    ) -> list[ArbitrationResult]:
        """Un lot : arbitrage résilient, ou échec technique limité à ses lignes."""
        try:
            if observer is None:
                return self.arbitrate_batch_resilient(batch, llm_model=llm_model, mode=mode)
            return self.arbitrate_batch_resilient(batch, llm_model=llm_model, mode=mode, observer=observer, batch_id=current_batch_id)
        except ArbitrationObservationError:
            raise
        except Exception:
            logger.exception(
                "Exception non interceptee sur le lot IA de %d lignes (%s)", len(batch), type(sys.exception()).__name__, exc_info=False
            )
            if observer is not None:
                context = {
                    "capture_id": observer.capture_id,
                    "batch_id": current_batch_id,
                    "mode": mode,
                    "row_ids": [self._entry_row_id(entry) for entry in batch],
                }
                observer.emit(context, "batch_failed", outcome="unexpected_error", error_type=type(sys.exception()).__name__)
                self._audit_failed_rows(observer, context, "unexpected_error")
            return [
                ArbitrationResult(
                    row_id=self._entry_row_id(entry),
                    macro_category=(str(entry.get("imposed_macro", "Missing")).strip() if mode == "submacro_only" else "Missing"),
                    submacro_category="Missing",
                    confidence=0.0,
                    rationale="Critical technical AI arbitration failure. Human review required.",
                    technical_failure=True,
                )
                for entry in batch
            ]
    def _arbitrate_batches_concurrently(
        self,
        batches: list[list[dict[str, Any]]],
        batch_ids: list[str],
        llm_model: Any | None,
        mode: Literal["full", "submacro_only"],
        observer: ArbitrationObserver | None,
        batch_done: Callable[[], None],
    ) -> list[ArbitrationResult]:
        """Envoie jusqu'à `self.concurrency` lots à la fois, sortie identique au séquentiel.

        Chaque lot écrit son audit dans un tampon privé ; les tampons sont livrés à
        l'observateur réel dans l'ordre des lots, dès que tous les lots précédents le sont.
        Les identifiants d'appel, la déduplication des ressources et l'ordre des événements
        sont donc ceux du traitement séquentiel. Callbacks d'audit et progression restent
        appelés depuis le thread appelant (le worker du run) : l'observateur réel n'est
        jamais partagé entre threads. Le contexte (ContextVar) est copié dans chaque thread.
        """
        buffers: list[_BufferedObserver | None] = [
            _BufferedObserver(observer.capture_id) if observer is not None else None for _ in batches
        ]
        outcomes: list[list[ArbitrationResult] | None] = [None] * len(batches)
        published = 0
        with ThreadPoolExecutor(max_workers=min(self.concurrency, len(batches)), thread_name_prefix="hermes-ai-batch") as pool:
            pending: dict[Future[list[ArbitrationResult]], int] = {
                pool.submit(
                    contextvars.copy_context().run,
                    self._arbitrate_one_batch,
                    batch,
                    llm_model,
                    mode,
                    buffers[index],
                    batch_ids[index],
                ): index
                for index, batch in enumerate(batches)
            }
            try:
                while pending:
                    done, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for future in done:
                        outcomes[pending.pop(future)] = future.result()
                    while published < len(batches) and outcomes[published] is not None:
                        buffer = buffers[published]
                        if observer is not None and buffer is not None:
                            buffer.replay_into(observer)
                        batch_done()
                        published += 1
            except BaseException:
                for future in pending:
                    future.cancel()
                raise
        return [result for outcome in outcomes for result in outcome or []]
    @staticmethod
    def _entry_row_id(entry: dict[str, Any]) -> int:
        try:
            return int(entry.get("row_id", -1))
        except (TypeError, ValueError):
            return -1
    @staticmethod
    def _parse_json_payload(raw: str) -> dict[str, Any]:
        """Extrait et désérialise le JSON d'une chaîne brute retournée par le LLM."""
        if not raw:
            return {}
        # Nettoyage d'éventuels blocs de code markdown ```json ... ```
        cleaned = raw.strip()
        if "```" in cleaned:
            # Recherche du premier bloc encadré
            start_idx = cleaned.find("```")
            end_idx = cleaned.rfind("```")
            if end_idx > start_idx:
                inner = cleaned[start_idx:end_idx]
                if inner.startswith("```json"):
                    inner = inner[7:]
                elif inner.startswith("```"):
                    inner = inner[3:]
                cleaned = inner.strip()
        start = cleaned.find("{")
        end = cleaned.rfind("}") + 1
        if start == -1 or end <= start:
            logger.warning("Aucun objet JSON détecté dans la réponse LLM")
            return {}
        try:
            return json.loads(cleaned[start:end])
        except json.JSONDecodeError as exc:
            logger.warning("JSONDecodeError lors du parsing de la réponse LLM (ligne %d, colonne %d)", exc.lineno, exc.colno)
            return {}
