"""Qui est « local » : la machine elle-même, et les adresses explicitement déclarées de confiance.

Fonctions pures, sans dépendance : elles servent à la configuration (garde-fous du démarrage) comme au middleware du
mode développement (``app/api/dev_mode_guard.py``).
"""

from collections.abc import Sequence
from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network

Network = IPv4Network | IPv6Network

# « testclient » est l'hôte que pose le client de test de Starlette : il ne traverse aucune interface réseau.
_LOCAL_CLIENT_NAMES = frozenset({"localhost", "testclient"})


def parse_trusted_clients(raw: str) -> tuple[Network, ...]:
    """Les plages de ``DEV_MODE_TRUSTED_CLIENTS``. Une entrée illisible ou qui couvre toutes les adresses est refusée."""
    networks: list[Network] = []
    for entry in (part.strip() for part in raw.split(",")):
        if not entry:
            continue
        try:
            network = ip_network(entry, strict=False)
        except ValueError as error:
            raise ValueError(f"DEV_MODE_TRUSTED_CLIENTS : {entry!r} n'est ni une adresse ni une plage d'adresses.") from error
        if network.prefixlen == 0:
            raise ValueError(f"DEV_MODE_TRUSTED_CLIENTS : {entry!r} couvre toutes les adresses, ce qui annule le garde-fou.")
        networks.append(network)
    return tuple(networks)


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
