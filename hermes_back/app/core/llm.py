"""Point d'entrée unique pour construire le modèle de chat LLM.
Ce module isole la dépendance au fournisseur (MyCompany) et centralise la
configuration (modèle, température) : chaque appelant n'a pas à connaître
les détails du gateway.
"""

from langchain_core.language_models.chat_models import BaseChatModel

from app.core.langchain_MyCompany import MyCompanyChatModel


def build_chat_model(**kwargs) -> BaseChatModel:
    """Construit le modèle de chat configuré par l'environnement."""
    from app import config  # import local pour éviter le cycle

    defaults = {
        "model_name": config.LLM_MODEL,
        "temperature": 0.0,
    }
    defaults.update(kwargs)
    if config.settings.use_openai_compatible:
        # Mode OpenAI-compatible : ni gateway ni jeton OAuth2, OPENAI_MODEL prime s'il est renseigné.
        from app.core.openai_compatible import OpenAICompatibleChatModel

        defaults["model_name"] = config.settings.resolve_model(str(defaults["model_name"]))
        return OpenAICompatibleChatModel(**defaults)
    return MyCompanyChatModel(**defaults)
