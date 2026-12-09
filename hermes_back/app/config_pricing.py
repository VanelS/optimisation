"""Tarifs des modèles, en euros par million de jetons. Module PUR.

Séparé de `config.py` parce que ce n'est pas une valeur d'ENVIRONNEMENT : un tarif
ne change pas d'une machine à l'autre, il change quand le fournisseur le décide, et
ce changement se journalise (CLAUDE.md §3). Pur, donc importable par l'estimateur de
coût sans que celui-ci charge `load_dotenv`.

Les chiffres sont des ORDRES DE GRANDEUR destinés à l'estimation AVANT dépense
(CLAUDE.md §13.4), pas une facturation. Un tarif inconnu ne vaut jamais zéro : il
retombe sur le plus cher connu, parce qu'une estimation trop basse est exactement
celle qui fait lancer un run qu'on n'aurait pas lancé.
"""
from typing import Final
USD_PER_EUR: Final = 1.08
# Tarifs indicatifs en euros / million de jetons (entrée, sortie).
#
# ATTENTION À L'ORDRE : `price_for` renvoie la PREMIÈRE clé dont le nom du modèle
# est un préfixe. Une famille et sa déclinaison se rangent donc du plus long au
# plus court — `gemini-3.5-flash-lite` AVANT un futur `gemini-3.5-flash`, sinon
# le préfixe court capture la déclinaison et la facture au mauvais tarif, sans
# que rien ne le signale.
MODEL_PRICES: Final[dict[str, tuple[float, float]]] = {
    # --- Modèles via le gateway MyCompany (tarifs convertis USD → EUR) ---
    # Google : 0.15 $/M input, 0.60 $/M output
    "gemini-3.5-flash-lite": (0.28, 2.31),
    "gemini-3.5-flash": (0.14, 0.56),
    # Anthropic via MyCompany : 1.00 $/M input, 5.00 $/M output (haiku)
    "claude-haiku-4-5": (0.93, 4.63),
    # Anthropic via MyCompany : 3.00 $/M input, 15.00 $/M output (sonnet)
    "claude-sonnet-4-6": (2.78, 13.89),
    "claude-sonnet-4-5": (2.78, 13.89),
    # --- Fournisseurs publics (conservés pour le dev hors réseau MyCompany) ---
    "claude-opus-5": (13.0, 65.0),
    "claude-sonnet-5": (2.8, 14.0),
    # Embeddings (gratuit en interne MyCompany)
    "gemini-embedding-001": (0.14, 0.0),
    "multilingual-e5-large": (0.0, 0.0),
}
# Retombée volontairement PESSIMISTE : le modèle le plus cher de la table.
FALLBACK_PRICE: Final = max(MODEL_PRICES.values(), key=lambda price: price[1])
# Ordres de grandeur observés pour une résolution de plage : l'agent lit des aperçus
# de classeur, ce qui pèse à l'entrée et pas à la sortie.
TOKENS_PER_RESOLUTION_IN: Final = 12_000
TOKENS_PER_RESOLUTION_OUT: Final = 700
def price_for(model: str) -> tuple[float, float]:
    """Le tarif d'un modèle, ou la retombée pessimiste s'il est inconnu."""
    for known, price in MODEL_PRICES.items():
        if model.startswith(known):
            return price
    return FALLBACK_PRICE
def cost_eur(model: str, *, tokens_in: int, tokens_out: int) -> float:
    """Coût en euros d'un appel, depuis ses jetons réels ou estimés."""
    price_in, price_out = price_for(model)
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000
def estimate_resolution_cost(model: str, n_sources: int) -> float:
    """Estimation AVANT dépense d'une résolution de plage.

    Écrite avec ses hypothèses et pas seulement son résultat : « 3 sources  
    (12 000 jetons entrée + 700 sortie) » se vérifie, « environ 0,10 € » ne se
    vérifie pas (CLAUDE.md §13.4).
    """
    unit = cost_eur(
        model,
        tokens_in=TOKENS_PER_RESOLUTION_IN,
        tokens_out=TOKENS_PER_RESOLUTION_OUT,
    )
    return unit * max(n_sources, 0)
