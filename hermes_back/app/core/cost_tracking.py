"""Injection du pricing MyCompany dans le calcul de coût de MLflow.
MLflow calcule le coût des tokens automatiquement quand il connaît le modèle.
Son catalogue intégré (basé sur les données LiteLLM) couvre les modèles publics
mais PAS les identifiants du gateway MyCompany (ex. ``gemini-3.5-flash``).
Ce module wrappe ``mlflow.utils.providers.cost_per_token`` pour retomber sur
la table de pricing de ``config_pricing`` quand le catalogue intégré ne renvoie
rien. Appeler ``register_MyCompany_pricing()`` une fois au démarrage — après quoi
``trace.info.cost`` est rempli automatiquement pour chaque appel LLM tracé.
Adapté depuis le projet de référence MLFLOW_FOR_MLOPS.
"""
from __future__ import annotations
import logging
from app.config_pricing import MODEL_PRICES, USD_PER_EUR
_logger = logging.getLogger(__name__)
_registered = False
def register_MyCompany_pricing() -> None:
    """Wrappe ``cost_per_token`` de MLflow pour supporter les modèles MyCompany.
    Sans danger si appelée plusieurs fois — la seconde est un no-op.
    """
    global _registered
    if _registered:
        return
    try:
        import mlflow.utils.providers as providers_mod
    except ImportError:
        _logger.debug("mlflow.utils.providers indisponible — pricing MyCompany non activé")
        return
    _original_cpt = providers_mod.cost_per_token
    def _cost_per_token_with_MyCompany(
        model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        **kwargs: object,
    ) -> tuple[float, float] | None:
        # Essayer d'abord le catalogue intégré de MLflow.
        result = _original_cpt(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            **kwargs,
        )
        if result is not None:
            return result
        # Retomber sur la table de pricing Hermes (en EUR → USD pour MLflow).
        price_eur = None
        for known, price in MODEL_PRICES.items():
            if model.startswith(known):
                price_eur = price
                break
        if price_eur is None:
            return None
        price_in_eur, price_out_eur = price_eur
        # MLflow attend des USD ; on convertit depuis nos tarifs EUR.
        input_cost = prompt_tokens * (price_in_eur * USD_PER_EUR) / 1_000_000
        output_cost = completion_tokens * (price_out_eur * USD_PER_EUR) / 1_000_000
        return (input_cost, output_cost)
    providers_mod.cost_per_token = _cost_per_token_with_MyCompany
    _registered = True
    models = [m for m in MODEL_PRICES if "embedding" not in m.lower() and "e5" not in m.lower()]
    _logger.info("Pricing MyCompany enregistré pour les modèles : %s", ", ".join(models))

