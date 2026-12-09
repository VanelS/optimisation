"""Service d'authentification OAuth."""

import jwt
import requests
from fastapi import HTTPException, status
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from jwt import ExpiredSignatureError, InvalidSignatureError, InvalidTokenError
from loguru import logger

from app.config import settings

JWKS_URI = settings.jwks_uri
CLIENT_ID = settings.client_id
ISSUER = settings.issuer


_JWKS_TIMEOUT_SECONDS = 10


class AuthService:
    def __init__(self):
        # Cache des clés par kid – permet la rotation sans re-fetch systématique.
        self._keys_by_kid: dict[str, object] = {}

    def parse_and_validate_id_token(self, id_token: str):
        """Parse et valide le id_token en utilisant les clés JWKS.

        La clé est sélectionnée par ``kid`` du header JWT, puis mise en cache.
        En cas de signature invalide, les clés sont rechargées une seule fois
        pour gérer la rotation côté IdP.
        """
        if not JWKS_URI:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="JWKS_URI non configurée – authentification impossible.",
            )
        try:
            signing_key = self._get_signing_key(id_token)
            return self.decode_token(id_token, signing_key)
        except InvalidSignatureError:
            logger.warning("Signature invalide, rechargement des clés JWKS.")
            self._keys_by_kid.clear()
            signing_key = self._get_signing_key(id_token)
            try:
                return self.decode_token(id_token, signing_key)
            except InvalidSignatureError:
                logger.error("Signature toujours invalide après rechargement.")
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="ID token has invalid signature.")
        except ExpiredSignatureError:
            logger.error("ID token expiré.")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="ID token has expired.")
        except InvalidTokenError as error:
            logger.error("ID token invalide : {}", error)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid ID token: {error}")

    def _get_signing_key(self, id_token: str):
        """Retourne la clé correspondant au ``kid`` du token, avec cache."""
        header = jwt.get_unverified_header(id_token)
        kid = header.get("kid")
        if not kid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token JWT sans kid dans le header.",
            )

        # Cache hit
        if kid in self._keys_by_kid:
            return self._keys_by_kid[kid]

        # Cache miss – fetch JWKS
        return self._fetch_and_cache_key(kid)

    def _fetch_and_cache_key(self, kid: str):
        """Récupère le JWKS depuis l'IdP avec timeout et validation SSL."""
        try:
            response = requests.get(JWKS_URI, timeout=_JWKS_TIMEOUT_SECONDS, verify=True)
            response.raise_for_status()
            jwks_data = response.json()
        except requests.Timeout:
            logger.error("Timeout lors de la récupération des clés JWKS ({}s)", _JWKS_TIMEOUT_SECONDS)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Le serveur d'identité ne répond pas (timeout JWKS).",
            )
        except requests.RequestException as e:
            logger.error("Erreur réseau JWKS : {}", e)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Impossible de contacter le serveur d'identité.",
            )

        logger.debug("JWKS récupéré – {} clé(s)", len(jwks_data.get("keys", [])))

        try:
            jwk_set = KeySet.import_key_set(jwks_data)
        except JoseError as e:
            logger.error("Erreur de parsing JWKS : {}", e)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Clés d'identité invalides.",
            )

        signing_key = jwk_set.get_by_kid(kid)
        if not signing_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Aucune clé JWKS pour kid={kid}.",
            )

        self._keys_by_kid[kid] = signing_key
        return signing_key

    @staticmethod
    def decode_token(id_token, signing_key):
        pem_key = signing_key.as_pem()
        return jwt.decode(
            id_token,
            pem_key,
            algorithms=["RS512", "RS256"],
            audience=CLIENT_ID,
            issuer=ISSUER,
        )
