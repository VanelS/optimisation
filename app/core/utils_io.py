"""Chemins, nommage des fichiers produits, et confinement.

Tous les chemins du système sont construits par concaténation d'identifiants venus
de l'extérieur. Sans les deux règles de ce module, `control_id = "../../../etc/x"`
fait écrire hors de data/controls/ — et comme le marqueur CHAMPION s'écrit par
os.replace, c'est un écrasement atomique d'un chemin choisi par l'appelant.
L'API n'étant pas authentifiée, il n'y a pas de seconde
barrière derrière.
"""

import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

IDENTIFIER_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
VERSION_PATTERN: Final = re.compile(r"^v\d{3}$")
TIMESTAMP_FORMAT: Final = "%Y%m%d_%H%M%S"


class InvalidIdentifierError(ValueError):
    """Un identifiant ne respecte pas la forme autorisée."""


class PathOutsideScopeError(ValueError):
    """Un chemin résolu sort du répertoire dans lequel il devait rester."""


def validate_identifier(value: str, *, field: str = "identifiant") -> str:
    """Valide un identifiant destiné à composer un chemin.

    Liste blanche par expression régulière, jamais liste noire de motifs interdits :
    une liste noire oublie toujours un encodage (`%2e%2e`, séparateur Windows,
    caractère Unicode équivalent).
    """
    if not IDENTIFIER_PATTERN.match(value):
        raise InvalidIdentifierError(
            f"{field} invalide : {value!r}. Attendu : minuscules, chiffres, "
            "tiret ou souligné, 1 à 64 caractères, commençant par une lettre ou un chiffre."
        )
    return value


def validate_version(value: str) -> str:
    """Valide un numéro de version de la forme vNNN."""
    if not VERSION_PATTERN.match(value):
        raise InvalidIdentifierError(f"version invalide : {value!r}. Attendu : v001, v002, …")
    return value


def split_reference(reference: str) -> tuple[str, str | None]:
    """Découpe « template_id@v002 » en (« template_id », « v002 »).

    Le découpage a lieu AVANT validation, et chaque moitié est validée séparément :
    valider « template_id@v002 » d'un bloc obligerait à autoriser « @ » dans le
    motif, donc à l'autoriser aussi là où il ne doit pas être.
    """
    if "@" not in reference:
        return validate_identifier(reference, field="référence"), None
    name, _, version = reference.partition("@")
    return validate_identifier(name, field="référence"), validate_version(version)


def confine(base: Path, *segments: str) -> Path:
    """Compose un chemin sous `base` et vérifie qu'il y reste, APRÈS résolution.

    La vérification porte sur le chemin résolu, jamais sur la chaîne d'entrée :
    un lien symbolique placé dans base/ pointerait ailleurs sans qu'aucune
    inspection textuelle ne le voie.
    """
    resolved_base = base.resolve()
    candidate = Path(resolved_base, *segments).resolve()
    if candidate != resolved_base and not candidate.is_relative_to(resolved_base):
        raise PathOutsideScopeError(f"chemin hors périmètre : {candidate} n'est pas sous {resolved_base}")
    return candidate


def utc_timestamp(instant: datetime | None = None) -> str:
    """YYYYMMDD_HHMMSS en UTC.

    Un horodatage naïf devient ambigu deux fois par an et incomparable entre un
    poste en Europe/Paris et un conteneur en UTC. L'UI affiche l'heure locale ;
    le disque et la base stockent l'UTC.
    """
    return (instant or datetime.now(UTC)).astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def now_iso() -> str:
    """Horodatage ISO-8601 en UTC, pour la base et les métadonnées."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def clean_filename(name: str) -> str:
    """Réduit un nom quelconque à un fragment de nom de fichier sûr.

    Utilisé pour le nom d'une source dans un nom de fichier produit ; les noms de
    sources sont déjà validés, mais un classeur peut apporter un nom de feuille
    arbitraire.
    """
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9._-]+", "_", normalized).strip("_") or "sans_nom"


def run_directory(untracked_dir: Path, control_id: str, run_id: str) -> Path:
    """untracked/runs/<control_id>/<run_id>/ — créé s'il n'existe pas."""
    validate_identifier(control_id, field="control_id")
    path = confine(untracked_dir, "runs", control_id, clean_filename(run_id))
    path.mkdir(parents=True, exist_ok=True)
    return path


def output_name(prefix: str, step: str, timestamp: str, extension: str) -> str:
    """<prefix>_<step>_<date>.<ext>.

    L'heure figure dans le nom, pas seulement la date : deux exécutions du même
    contrôle le même jour — le cas normal quand on corrige et qu'on relance —
    écriraient sinon dans le même fichier, et la seconde écraserait la première
    sans un mot dès que le fichier voyage hors de son répertoire de run.
    """
    return f"{clean_filename(prefix)}_{step}_{timestamp}.{extension.lstrip('.')}"


class WriteToCodeError(PermissionError):
    """Une écriture vise l'arborescence du code source.

    HERMES ne modifie jamais HERMES. Aucun agent ne peut écrire,
    réécrire ou faire évoluer son propre code, ses prompts, ses transformations ou
    ses requêtes SQL. Une règle qui n'existe qu'en prose est une règle qu'on
    contourne le jour où c'est pratique : celle-ci est mécanique.
    """


CODE_ROOT: Final = Path(__file__).resolve().parents[1]  # …/backend/src


def forbid_write_to_code(path: Path) -> None:
    """Refuse tout chemin situé sous backend/src/.

    Couvre src/prompts/ et src/transform/sql/, c'est-à-dire les deux endroits où une
    auto-amélioration commencerait si elle devait commencer quelque part.
    """
    # `.resolve()` INCONDITIONNEL, et surtout pas `.absolute()` : ce dernier ne
    # normalise pas les « .. » et ne suit pas les liens symboliques. Or un fichier
    # qu'on va créer n'existe pas encore, donc une branche « si le fichier existe »
    # ne s'appliquerait jamais au cas qu'on veut fermer.
    # `Path.resolve()` fonctionne sur un chemin inexistant depuis Python 3.6.
    target = path.resolve()
    if target == CODE_ROOT or target.is_relative_to(CODE_ROOT):
        raise WriteToCodeError(
            f"écriture refusée dans le code source : {target}. HERMES ne modifie jamais "
            "HERMES — une transformation, une requête ou un prompt "
            "se committe par un humain."
        )


def write_atomically(path: Path, content: str) -> None:
    """Écrit un fichier par tmp + os.replace.

    Un plantage en cours d'écriture d'un marqueur CHAMPION laisserait sinon un
    fichier tronqué, et plus aucun contrôle ne se chargerait.
    """
    forbid_write_to_code(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_file = path.with_suffix(path.suffix + ".tmp")
    temp_file.write_text(content, encoding="utf-8")
    temp_file.replace(path)  # atomique, comme os.replace
