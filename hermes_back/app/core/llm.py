"""Point d'entrée unique pour construire le modèle de chat LLM.
Ce module isole la dépendance au fournisseur (MyCompany) et centralise la
configuration (modèle, température) : chaque appelant n'a pas à connaître
les détails du gateway.
"""
from hermes_back.app.core.langchain_bpce import MyCompanyChatModel
def build_chat_model(**kwargs) -> MyCompanyChatModel:
    """Construit le modèle de chat configuré par l'environnement."""
    from app import config  # import local pour éviter le cycle
    defaults = {
        "model_name": config.LLM_MODEL,
        "temperature": 0.0,
    }
    defaults.update(kwargs)
    return MyCompanyChatModel(**defaults)

