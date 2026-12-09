"""Service de suggestion de règles via LLM MyCompany.

Prend un document (texte extrait), le contexte du contrôle,
les règles existantes, et retourne une liste de suggestions.
"""
from __future__ import annotations
import json
import logging
from typing import Any
from app.core.llm import build_chat_model
from app.core.prompts import load_prompts
logger = logging.getLogger(__name__)
class RuleSuggestionService:
    def suggest(
        self,
        document_text: str,
        control_context: str,
        existing_rules: list[dict[str, Any]],
        history: list[dict[str, str]],
        user_message: str | None = None,
        *,
        available_columns: list[str] | None = None,
    ) -> dict[str, Any]:
        """Appelle le LLM et retourne {analysis, suggestions}.

        `history` permet les tours suivants (l'utilisateur peut demander
        d'ajuster une règle sans re-uploader le fichier).
        """
        if available_columns:
            columns_text = "\n".join(f"  • {c}" for c in available_columns)
        else:
            columns_text = (
                "(aucune exécution réussie — liste de colonnes inconnue)\n"
                'Tu DOIS signaler dans "analysis" que les noms de colonnes '
                "devront être vérifiés après une première exécution."
            )
        prompts = load_prompts("suggest_rules")
        system = prompts.render(
            "system",
            control_context=control_context,
            existing_rules=json.dumps(existing_rules, ensure_ascii=False, indent=2),
            available_columns=columns_text,
            document_text=document_text[:12_000],  # garde sous la fenêtre de contexte
        )
        model = build_chat_model(model_name="claude-sonnet-4-6")
        messages = [{"role": "system", "content": system}]
        messages.extend(history)
        if user_message:
            messages.append({"role": "user", "content": user_message})
        else:
            messages.append(
                {
                    "role": "user",
                    "content": "Analyse ce document et propose des règles HERMES.",
                }
            )
        response = model.invoke(messages)
        raw = response.content if hasattr(response, "content") else str(response)
        # Parse JSON — le LLM peut mettre du texte autour
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start == -1 or end == 0:
            return {"analysis": raw, "suggestions": []}
        try:
            return json.loads(raw[start:end])
        except json.JSONDecodeError:
            logger.warning("LLM a retourné un JSON invalide : %s", raw[:200])
            return {"analysis": raw, "suggestions": []}
