"""Qui est « local » : la machine elle-même, et les adresses explicitement déclarées de confiance.

Fonctions pures, sans dépendance : elles servent à la configuration (garde-fous du démarrage) comme au middleware du
mode développement (``app/api/dev_mode_guard.py``).
"""

from collections.abc import Sequence
from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network

Network = IPv4Network | IPv6Network

# « testclient » est l'hôte que pose le client de test de Starlette : il ne traverse aucune interface réseau.
TEST_CLIENT = "testclient"
_LOCAL_CLIENT_NAMES = frozenset({"localhost", TEST_CLIENT})
# Préfixe le plus court accepté : /8 couvre un réseau privé entier (10.0.0.0/8, fd00::/8). En dessous, quelques
# plages suffisent à couvrir toutes les adresses (0.0.0.0/1 et 128.0.0.0/1).
_NARROWEST_PREFIX = 8


def parse_trusted_clients(raw: str) -> tuple[Network, ...]:
    """Les plages de ``DEV_MODE_TRUSTED_CLIENTS``. Une entrée illisible ou trop large est refusée."""
    networks: list[Network] = []
    for entry in (part.strip() for part in raw.split(",")):
        if not entry:
            continue
        try:
            network = ip_network(entry, strict=False)
        except ValueError as error:
            raise ValueError(f"DEV_MODE_TRUSTED_CLIENTS : {entry!r} n'est ni une adresse ni une plage d'adresses.") from error
        if network.prefixlen < _NARROWEST_PREFIX:
            raise ValueError(
                f"DEV_MODE_TRUSTED_CLIENTS : {entry!r} est trop large (préfixe inférieur à /{_NARROWEST_PREFIX}) : "
                "une telle plage ne désigne pas un réseau, elle annule le garde-fou."
            )
        networks.append(network)
    return tuple(networks)


def host_name(header: str | None) -> str:
    """Nom d'hôte d'un en-tête ``Host``, sans le port, en minuscules (``[::1]:8000`` donne ``::1``)."""
    value = (header or "").strip().lower()
    if value.startswith("["):
        return value[1:].split("]", 1)[0]
    return value.rsplit(":", 1)[0] if ":" in value else value


def is_loopback_host(host: str | None) -> bool:
    """Vrai pour ``localhost`` et pour une adresse de la boucle locale (127.0.0.0/8, ::1, forme IPv4 projetée comprise)."""
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def is_local_client(host: str | None, trusted: Sequence[Network] = ()) -> bool:
    """Vrai pour la machine elle-même (boucle locale) et pour une adresse explicitement de confiance."""
    if not host:
        return False
    if host in _LOCAL_CLIENT_NAMES or is_loopback_host(host):
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return any(address.version == network.version and address in network for network in trusted)
