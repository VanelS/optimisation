"""Extraction de l'identité stable du propriétaire d'une ressource.

La règle est :
  1. Utiliser le claim OIDC ``sub`` s'il est présent et non vide — il est
     stable même si l'email de l'utilisateur change.
  2. Sinon, utiliser ``email`` normalisé en minuscules.
  3. Si aucun identifiant exploitable n'existe, lever une HTTPException 401.

Cette logique est centralisée ici pour éviter de la répliquer dans chaque
endpoint.  Le helper ne doit JAMAIS accepter d'``owner_id`` venant du client.
"""
from __future__ import annotations
from fastapi import HTTPException, status
def extract_owner_id(current_user: dict) -> str:
    """Retourne un identifiant propriétaire stable pour l'utilisateur courant.

    Args:
        current_user: Dictionnaire produit par ``get_current_user`` (payload JWT
            normalisé).  Les clés ``sub`` et ``email`` sont inspectées.

    Returns:
        Identifiant propriétaire non vide : ``sub`` en priorité, sinon
        ``email.lower()``.

    Raises:
        HTTPException 401: Si ni ``sub`` ni ``email`` ne sont exploitables.
    """
    sub: str | None = current_user.get("sub") or None
    if sub and sub.strip():
        return sub.strip()
    email: str | None = current_user.get("email") or None
    if email and email.strip():
        return email.strip().lower()
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Identité utilisateur inexploitable : ni sub ni email disponibles.",
    )
