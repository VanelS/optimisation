"""Optional, bounded AI explanations; deterministic compilation remains authority."""
import json
import logging
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from typing import Any
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field
from requests.exceptions import RequestException
from app.core.llm import build_chat_model
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import parse_formula_strict
MODEL = "gemini-3.0-flash"
MAX_BATCH = 5
BATCH_BUDGET_SECONDS = 30
_CAPACITY = BoundedSemaphore(2)
logger = logging.getLogger(__name__)
class Suggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    explanation: str = Field(min_length=1, max_length=3000)
    suggested_formula: str | None = Field(max_length=16_000)
    warnings: list[str] = Field(max_length=8)
class MappingAssistance:
    """Inject the model factory in tests; do not construct a model when disabled."""
    def __init__(self, *, enabled: bool, model_factory=build_chat_model):
        self.enabled = enabled
        self.model_factory = model_factory
    def explain(self, diagnostics: list[dict[str, Any]]) -> dict[str, Any]:
        if not 1 <= len(diagnostics) <= MAX_BATCH:
            raise ValueError("Assistance limitee a cinq diagnostics par appel.")
        if not self.enabled:
            return self._unavailable(diagnostics, "disabled")
        if not _CAPACITY.acquire(blocking=False):
            return self._unavailable(diagnostics, "busy")
        try:
            prompt = (Path(__file__).resolve().parents[2] / "prompts" / "mapping_assistance" / "system.txt").read_text(encoding="utf-8")
            model = self.model_factory(
                model_name=MODEL,
                temperature=0.0,
                max_tokens=2048,
                output_format="JSON",
                request_timeout=15,
                token_timeout=5,
                max_attempts=1,
            )
            if getattr(model, "model_name", MODEL) != MODEL:
                raise ValueError("Unexpected mapping assistance model")
            deadline = monotonic() + BATCH_BUDGET_SECONDS
            results = []
            for diagnostic in diagnostics:
                if monotonic() >= deadline:
                    results.append(self._unavailable([diagnostic], "budget_exhausted")["results"][0])
                else:
                    results.append(self._explain_one(model, prompt, diagnostic))
            return {"model": MODEL, "results": results}
        except (OSError, ValueError, RuntimeError, RequestException, KeyError, TypeError) as error:
            logger.warning("Mapping assistance unavailable (%s)", type(error).__name__)
            return self._unavailable(diagnostics, "unavailable")
        finally:
            _CAPACITY.release()
    def _explain_one(self, model: Any, prompt: str, diagnostic: dict[str, Any]) -> dict[str, Any]:
        context = {key: diagnostic[key] for key in ("original_formula", "message", "dimension", "kind", "position")}
        try:
            response = model.invoke([SystemMessage(content=prompt), HumanMessage(content=json.dumps(context, ensure_ascii=False))])
            actual_model = (getattr(response, "additional_kwargs", None) or {}).get("model", MODEL)
            if actual_model != MODEL:
                raise ValueError("Unexpected provider response model")
            if not isinstance(response.content, str) or len(response.content) > 24_000:
                raise ValueError("AI output too large or not text")
            suggestion = Suggestion.model_validate_json(response.content)
            if any(len(warning) > 500 for warning in suggestion.warnings):
                raise ValueError("AI warnings too large")
            result = {"diagnostic_id": diagnostic["diagnostic_id"], **suggestion.model_dump(), "status": "no_suggestion"}
            result["warnings"].append("Validation technique uniquement : equivalence metier non garantie.")
            if suggestion.suggested_formula is not None:
                try:
                    parse_formula_strict(suggestion.suggested_formula, diagnostic["dimension"])
                    result["status"] = "suggestion_valid"
                except ValueError:
                    result["status"] = "suggestion_invalid"
                    result["warnings"].append("La suggestion reste invalide pour le compilateur Hermes.")
            return result
        except (OSError, ValueError, RuntimeError, RequestException, KeyError, TypeError) as error:
            logger.warning("Mapping explanation unavailable (%s)", type(error).__name__)
            return self._unavailable([diagnostic], "unavailable")["results"][0]
    @staticmethod
    def _unavailable(diagnostics: list[dict[str, Any]], status: str) -> dict[str, Any]:
        return {
            "model": MODEL,
            "results": [
                {
                    "diagnostic_id": diagnostic["diagnostic_id"],
                    "explanation": "Assistance IA indisponible. La correction manuelle reste disponible.",
                    "suggested_formula": None,
                    "warnings": [],
                    "status": status,
                }
                for diagnostic in diagnostics
            ],
        }
