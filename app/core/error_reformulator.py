"""Reformulation des messages d'erreur techniques en langage utilisateur.

Ce module est le SEUL endroit où un message d'erreur backend est passé au LLM
avant d'être exposé à l'utilisateur. Il respecte deux invariants :

1. **Dégradation gracieuse** : toute défaillance du LLM (timeout, erreur réseau,
   budget épuisé) retourne le message original inchangé. L'utilisateur voit peut-
   être un message technique, mais la requête HTTP aboutit toujours.

2. **Modèle dédié** : la reformulation utilise ``REFORMULATION_MODEL`` et non
   ``config.LLM_MODEL``, pour ne pas hériter d'un changement de modèle métier
   qui ne serait pas calibré pour cette tâche courte.
"""

import asyncio
import logging

from app.core.llm import build_chat_model
from app.core.prompts import load_prompts

log = logging.getLogger(__name__)

# Modèle dédié à la reformulation : court et rapide.
REFORMULATION_MODEL = "claude-sonnet-4-6"

# Timeout (secondes) au-delà duquel on abandonne et retourne le message brut.
# Une reformulation ne doit jamais bloquer la réponse HTTP trop longtemps.
_TIMEOUT_S = 8.0


def reformulate_sync(raw_message: str, context_hint: str = "") -> str:
    """Version synchrone — à utiliser dans les routes FastAPI ``def`` (non-async).

    Deux cas d'appel :

    * **Hors boucle asyncio** (script, test) : appel direct à ``_call_llm``.
    * **Dans un thread de pool FastAPI** : une boucle tourne *dans un autre
      thread* ; ``loop.run_until_complete()`` depuis ici provoquerait un deadlock
      car on ne peut pas soumettre une coroutine à une boucle qui appartient à un
      autre thread. On lance donc ``asyncio.run()`` dans un thread dédié avec un
      timeout strict, ce qui crée une boucle éphémère isolée.
    """
    try:
        asyncio.get_running_loop()
        # Une boucle tourne ailleurs (thread principal FastAPI/uvicorn) :
        # on ne peut pas l'utiliser depuis ce thread de pool. On crée une
        # boucle éphémère dans un sous-thread pour éviter le deadlock.
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_call_llm, raw_message, context_hint)
            try:
                return fut.result(timeout=_TIMEOUT_S)
            except Exception:  # noqa: BLE001
                return raw_message
    except RuntimeError:
        # Pas de boucle active : appel direct depuis un contexte purement synchrone.
        return _call_llm(raw_message, context_hint)


def _call_llm(raw_message: str, context_hint: str) -> str:
    """Appel LLM réel. Retourne ``raw_message`` en cas d'erreur."""
    try:
        prompts = load_prompts("error_reformulation")
        system_text = prompts.parts["system"]
        user_text = prompts.render("user", raw_message=raw_message, context_hint=context_hint)

        from langchain_core.messages import HumanMessage, SystemMessage

        model = build_chat_model(model_name=REFORMULATION_MODEL, temperature=0.2)
        result = model.invoke([SystemMessage(content=system_text), HumanMessage(content=user_text)])
        reformulated = result.content.strip()
        if not reformulated:
            return raw_message
        log.debug(
            "error_reformulation: [%s] → [%s]",
            raw_message[:80],
            reformulated[:80],
        )
        return reformulated
    except Exception:
        log.warning(
            "error_reformulation: LLM indisponible, message brut conservé : %.120s",
            raw_message,
            exc_info=True,
        )
        return raw_message
