"""Hiérarchie d'exceptions applicatives Hermès.

Convention :
- Toujours logger AVANT de relancer (le contexte est là, pas en haut de la pile).
- Ne jamais avaler silencieusement une exception sur un chemin de données.
- Utiliser NotFoundError pour les 404, ConflictError pour les 409.
- Les exceptions sqlite3 brutes doivent être wrappées en HermesError dès la couche
  repository — elles ne doivent jamais remonter jusqu'aux routers.
"""


class HermesError(Exception):
    """Erreur applicative de base. Traduite en HTTP 500 par le handler global."""


class NotFoundError(HermesError):
    """Ressource introuvable. Traduite en HTTP 404."""


class ConflictError(HermesError):
    """Conflit de ressource (doublon, état invalide). Traduit en HTTP 409."""


class PipelineError(HermesError):
    """Erreur survenue pendant l'exécution du pipeline de contrôle."""


class ValidationError(HermesError):
    """Données d'entrée invalides (schéma, format, valeur hors domaine)."""
