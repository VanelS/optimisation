"""Envoi des résultats vers un système aval.

Aucune base cible n'existe en v1. L'interface est écrite, l'implémentation est
fausse et **assumée comme telle** : l'accusé porte `simulated: true` et l'UI affiche
« envoi simulé ». Un badge vert « envoyé » sur un envoi qui n'a jamais eu lieu est
un mensonge d'interface — l'accusé porte `simulated: true` pour être explicite.
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from app import config_control as cc
from app.core.utils_hash import sha256_text
from app.core.utils_io import now_iso


@dataclass(frozen=True)
class ControlResultPayload:  # pylint: disable=too-many-instance-attributes
    """Ce qui part vers l'aval.

    Ce n'est pas un objet à comportement mais un CONTRAT de sérialisation : ses
    champs sont exactement ceux du payload documenté en §5.5d. En regrouper deux
    pour descendre sous le seuil de pylint éloignerait le code de la spec sans
    rien simplifier.
    """

    control_id: str
    control_version: str
    run_id: str
    run_timestamp: str
    counts: dict[str, int]
    n_new_ko: int
    rows_ko: list[dict[str, Any]] = field(default_factory=list)
    rows_ko_truncated: bool = False
    """Vrai quand `rows_ko` a été coupé à REPORT_MAX_ROWS.

    Une troncature silencieuse est pire qu'un document de 400 pages : le
    destinataire compte les lignes qu'il voit et croit les avoir toutes
    (règle du vide : zéro ko sans zéro ligne)."""

    def to_json(self) -> str:
        """Forme canonique — c'est elle qui est hachée dans l'accusé."""
        return json.dumps(asdict(self), sort_keys=True, ensure_ascii=False, default=str)


@dataclass(frozen=True)
class SendReceipt:
    """L'accusé. `simulated` est ce qui empêche de croire à un vrai envoi."""

    status: str
    simulated: bool
    target: str
    sent_at: str
    payload_sha256: str
    send_id: str
    detail: str = ""


class ResultSink(Protocol):
    """Contrat d'envoi des résultats de contrôle vers un système aval."""

    def send(self, payload: ControlResultPayload) -> SendReceipt:
        """Transmet le résultat au système aval et rend un accusé."""


class FakeResultSink:
    """Envoi simulé : écrit le payload dans untracked/fake_db/ et rend un accusé
    marqué « simulated »."""

    def __init__(self, root: Path, target: str = "fake://control_results") -> None:
        self.root = root
        self.target = target

    def send(self, payload: ControlResultPayload) -> SendReceipt:
        """Écrit le payload et rend l'accusé.

        Un échec ici ne fait PAS échouer l'exécution : l'Excel et le rapport sont
        valides, les rejeter parce qu'un système aval est indisponible ferait
        perdre le travail déjà fait.
        """
        body = payload.to_json()
        digest = sha256_text(body)
        send_id = str(uuid4())
        try:
            destination = self.root / payload.control_id
            destination.mkdir(parents=True, exist_ok=True)
            (destination / f"{payload.run_id}.json").write_text(body, encoding="utf-8")
            status, detail = cc.SEND_SENT, ""
        except OSError as err:  # pragma: no cover - dépend du système de fichiers
            status, detail = cc.SEND_FAILED, str(err)

        return SendReceipt(
            status=status,
            simulated=True,
            target=self.target,
            sent_at=now_iso(),
            payload_sha256=digest,
            send_id=send_id,
            detail=detail,
        )
