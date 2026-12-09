"""Point d'entrée unique pour construire le modèle de chat LLM.

Ce module isole la dépendance au fournisseur (BPCE) et centralise la
configuration (modèle, température) : chaque appelant n'a pas à connaître
les détails du gateway.
"""

from app.core.langchain_bpce import BPCEChatModel


def build_chat_model(**kwargs) -> BPCEChatModel:
    """Construit le modèle de chat configuré par l'environnement."""
    from app import config  # import local pour éviter le cycle

    defaults = {
        "model_name": config.LLM_MODEL,
        "temperature": 0.0,
    }
    defaults.update(kwargs)
    return BPCEChatModel(**defaults)
