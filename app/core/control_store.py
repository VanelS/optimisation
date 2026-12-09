"""Le magasin de contrôles : `data/controls/<id>/vNNN.json` + marqueur `CHAMPION`.

Règle non négociable : **une version publiée ne se modifie jamais**. Modifier un contrôle crée `vNNN+1` et fait basculer `CHAMPION`. Le motif
n'est pas esthétique — une exécution journalise `control_version` ; si `v002` peut
être réécrit après coup, ce numéro ne désigne plus rien de stable et toute
l'auditabilité s'effondre.

Ce module ne connaît que des chemins et du JSON. La validation métier reste dans
`ControlParams` (module pur), la construction du graphe dans `graph/builder.py`.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from app.core.utils_io import (
    confine,
    split_reference,
    validate_identifier,
    validate_version,
    write_atomically,
)
from app.main_pipeline_control.models.control_params import ControlParams

CHAMPION_MARKER: Final = "CHAMPION"
VERSION_GLOB: Final = "v[0-9][0-9][0-9].json"


class ControlNotFoundError(KeyError):
    """Le contrôle ou la version demandée n'existe pas."""


@dataclass(frozen=True)
class ControlVersion:
    """Une version de contrôle lue sur disque."""

    control_id: str
    version: str
    path: Path
    params: ControlParams
    is_champion: bool


def control_directory(root: Path, control_id: str) -> Path:
    """`data/controls/<control_id>/`, confiné.

    `control_id` vient de l'extérieur et compose un chemin : sans la contrainte de
    forme ET la vérification sur le chemin RÉSOLU, un `../../../etc/cron.d/x` fait
    écrire hors du magasin — et §6.2 impose `os.replace`, donc un écrasement
    atomique d'un chemin choisi par l'appelant (§11.1c).
    """
    validate_identifier(control_id, field="control_id")
    return confine(root, control_id)


def iter_champion_paths(root: Path):
    """Itère sur les chemins JSON des versions champion actives.

    Utilisé au démarrage pour la validation Pydantic de tous les contrôles.
    N'échoue pas si root n'existe pas — mode dégradé acceptable.
    """
    if not root.is_dir():
        return
    for control_dir in sorted(root.iterdir()):
        if not control_dir.is_dir():
            continue
        champion = champion_version(root, control_dir.name)
        if champion:
            path = control_dir / f"{champion}.json"
            if path.is_file():
                yield path


def list_controls(root: Path) -> list[str]:
    """Les identifiants de contrôles présents."""
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and any(p.glob(VERSION_GLOB)))


def list_versions(root: Path, control_id: str) -> list[str]:
    """Les versions d'un contrôle, dans l'ordre croissant."""
    directory = control_directory(root, control_id)
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob(VERSION_GLOB))


def champion_version(root: Path, control_id: str) -> str | None:
    """La version marquée CHAMPION, ou None si le marqueur manque."""
    marker = control_directory(root, control_id) / CHAMPION_MARKER
    if not marker.is_file():
        return None
    return marker.read_text(encoding="utf-8").strip() or None


def version_path(root: Path, control_id: str, version: str) -> Path:
    """Chemin d'une version précise, sans la lire."""
    return control_directory(root, control_id) / f"{validate_version(version)}.json"


def read_control(root: Path, reference: str) -> ControlVersion:
    """Lit « control_id » (= champion) ou « control_id@vNNN ».

    La version est DÉRIVÉE DU NOM DE FICHIER et jamais d'un champ du document : elle
    vivait en double dans la révision 1, et c'était le champ interne qui partait dans
    MLflow — tous les runs d'un contrôle neuf étaient étiquetés de la version de
    l'exemple recopié.
    """
    control_id, version = split_reference(reference)
    directory = control_directory(root, control_id)
    if not directory.is_dir():
        raise ControlNotFoundError(f"contrôle inconnu : {control_id!r}. Disponibles : {list_controls(root) or 'aucun'}")
    champion = champion_version(root, control_id)
    if version is None:
        version = champion
        if version is None:
            raise ControlNotFoundError(f"{control_id} : aucun marqueur CHAMPION, préciser @vNNN")

    path = directory / f"{version}.json"
    if not path.is_file():
        raise ControlNotFoundError(f"{control_id}@{version} : absent. Versions : {list_versions(root, control_id)}")
    params = ControlParams.model_validate_json(path.read_text(encoding="utf-8"))
    return ControlVersion(
        control_id=control_id,
        version=version,
        path=path,
        params=params.with_version(version),
        is_champion=version == champion,
    )


def read_raw(root: Path, reference: str) -> dict[str, Any]:
    """Le JSON brut d'une version — sert `GET /api/controls/{id}/versions/{v}`."""
    control_id, version = split_reference(reference)
    if version is None:
        version = champion_version(root, control_id) or ""
    path = version_path(root, control_id, version or "v001")
    if not path.is_file():
        raise ControlNotFoundError(f"{control_id}@{version} : absent")
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def next_version(root: Path, control_id: str) -> str:
    """La version suivante. Fondée sur le MAXIMUM présent, pas sur le compte.

    Compter les fichiers redonnerait `v003` après la suppression manuelle de `v002`,
    donc réutiliserait un numéro déjà journalisé par des runs — deux exécutions
    distinctes porteraient alors la même `control_version`.
    """
    existing = list_versions(root, control_id)
    highest = max((int(v[1:]) for v in existing), default=0)
    return f"v{highest + 1:03d}"


def save_version(
    root: Path,
    control_id: str,
    payload: dict[str, Any],
    *,
    make_champion: bool = True,
) -> ControlVersion:
    """Écrit une NOUVELLE version. N'écrase jamais une version publiée (§6.2).

    Le document est validé avant écriture : un JSON invalide posé sur disque casse
    ensuite le chargement de tout le contrôle, y compris de ses versions saines.
    """
    validate_identifier(control_id, field="control_id")
    body = {k: v for k, v in payload.items() if k != "version"} | {"control_id": control_id}
    params = ControlParams.model_validate(body)

    version = next_version(root, control_id)
    directory = control_directory(root, control_id)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{version}.json"
    write_atomically(destination, json.dumps(body, ensure_ascii=False, indent=2))
    if make_champion:
        # Atomique (tmp + os.replace) : un plantage en cours d'écriture laisserait
        # sinon un marqueur tronqué, et plus aucun contrôle ne se chargerait.
        write_atomically(directory / CHAMPION_MARKER, version)

    return ControlVersion(
        control_id=control_id,
        version=version,
        path=destination,
        params=params.with_version(version),
        is_champion=make_champion,
    )


def promote(root: Path, control_id: str, version: str) -> str:
    """Fait basculer le CHAMPION vers une version EXISTANTE."""
    if not version_path(root, control_id, version).is_file():
        raise ControlNotFoundError(f"{control_id}@{version} : absent, bascule refusée")
    write_atomically(control_directory(root, control_id) / CHAMPION_MARKER, version)
    return version


def delete_version(root: Path, control_id: str, version: str) -> str:
    """Supprime une version. Refuse de supprimer le champion."""
    champion = champion_version(root, control_id)
    if version == champion:
        raise ValueError(f"Impossible de supprimer la version champion ({version})")
    path = version_path(root, control_id, version)
    if not path.is_file():
        raise ControlNotFoundError(f"{control_id}@{version} introuvable")
    path.unlink()
    return version


def describe(root: Path, control_id: str) -> dict[str, Any]:
    """Résumé d'un contrôle pour la liste : label, champion, versions, sources.

    `source_names` est rendu ici pour que l'UI puisse demander un fichier PAR SOURCE
    déclarée sans avoir à ouvrir la définition et à en
    parcourir la structure. Un front qui interprète le document de contrôle finit par
    en connaître le schéma, donc par devoir suivre ses évolutions (CLAUDE.md §7).
    """
    champion = champion_version(root, control_id)
    label = ""
    source_names: list[str] = []
    if champion:
        try:
            params = read_control(root, f"{control_id}@{champion}").params
            label = params.label
            source_names = list(params.source_names)
        except (ControlNotFoundError, ValueError):
            label = "(définition illisible)"
    return {
        "control_id": control_id,
        "label": label,
        "champion": champion,
        "versions": list_versions(root, control_id),
        "source_names": source_names,
    }
