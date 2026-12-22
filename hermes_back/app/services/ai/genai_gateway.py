"""Les deux appels HTTP à la passerelle GenAI, écrits à un seul endroit.

``chat_service``, ``sql_gen_service`` et ``audit_chat_service`` parlent à la passerelle avec ``httpx`` : une demande de
jeton OAuth2 (``client_credentials``), puis un ``POST {base}/texts``. Chacun garde sa lecture de la réponse, ses
erreurs et ses journaux ; seuls les deux envois sont ici, pour qu'un réglage du transport se fasse une seule fois.

``langchain_MyCompany``, ``assistant_provider`` et ``openai_compatible`` ont leur propre transport (cache du jeton,
vérification TLS déjà réglable) et ne passent pas par ce module.
"""

from typing import Any

import httpx

from app.config import Settings


def _post(url: str, *, timeout: float, **request: Any) -> httpx.Response:
    # TLS : décision provisoire du 22/12/2026. La vérification du certificat de la passerelle reste coupée, comme elle
    # l'était sur chacun de ces appels, tant que le problème de certificat n'est pas réglé. C'est le seul endroit à
    # changer : remplacer ``verify=False`` par ``verify=get_llm_ssl_verify()`` (app/config.py) le jour où il l'est.
    return httpx.post(url, verify=False, timeout=timeout, **request)


def request_token(cfg: Settings, *, timeout: float) -> httpx.Response:
    """Demande un jeton OAuth2 ``client_credentials``. La réponse est rendue telle quelle : l'appelant la lit."""
    return _post(
        cfg.hermes_llm_token_url,
        timeout=timeout,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        data={"grant_type": "client_credentials"},
        auth=(cfg.hermes_llm_client_id, cfg.hermes_llm_client_secret),
    )


def post_texts(cfg: Settings, token: str, payload: dict[str, Any], *, timeout: float) -> httpx.Response:
    """Envoie ``payload`` à ``{base}/texts`` avec le jeton. La réponse est rendue telle quelle : l'appelant la lit."""
    return _post(
        cfg.hermes_llm_api_base_url.rstrip("/") + "/texts",
        timeout=timeout,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"},
        json=payload,
    )
