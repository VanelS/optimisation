"""Magasin de templates de rapport — upload durci et résolution versionnée.

L'ordre des sept vérifications n'est pas cosmétique :
chaque étape protège la suivante. Vérifier la taille reçue AVANT de décompresser est
ce qui distingue un refus à 2 Ko d'un processus tué par le noyau ; analyser le Jinja
AVANT de stocker est ce qui évite de poser un fichier hostile sur le disque en
attendant qu'un run le rende.

Le stockage suit la convention déjà en place pour le SQL et les contrôles :
`data/templates/<template_id>/vNNN.<ext>` plus un marqueur `CHAMPION`.
"""

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from app.core.utils_hash import sha256_bytes
from app.core.utils_io import (
    confine,
    split_reference,
    validate_identifier,
    write_atomically,
)
from app.main_pipeline_control.step4_action.postprocess.render import analyze_template, docx_template_source

ALLOWED_EXTENSIONS: Final = {".html": "pdf", ".docx": "docx"}
XML_PART_SUFFIXES: Final = (".xml", ".rels")
MAX_ZIP_ENTRIES: Final = 500
CHAMPION_MARKER: Final = "CHAMPION"


class TemplateRefusedError(ValueError):
    """Le fichier uploadé ne passe pas une des vérifications de §8.2.

    Le motif exact est cité : un refus opaque conduit l'utilisateur à tâtonner, puis
    à demander qu'on désactive la vérification.
    """


class TemplateNotFoundError(KeyError):
    """La référence de template demandée n'existe pas."""


@dataclass(frozen=True)
class TemplateRecord:
    """Un template stocké, tel qu'il est rendu à l'utilisateur après upload."""

    template_id: str
    version: str
    extension: str
    report_format: str
    sha256: str
    placeholders: list[str]
    path: Path

    @property
    def reference(self) -> str:
        """« mon_template@v002 »."""
        return f"{self.template_id}@{self.version}"


# ------------------------------------------------------------------------------
# Les vérifications de §8.2, dans l'ordre
# ------------------------------------------------------------------------------
def _check_extension(filename: str) -> str:
    """Étape 2 : extension en liste blanche, cohérente avec les formats de §5.5c."""
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise TemplateRefusedError(
            f"extension refusée : {extension!r}. Seuls {sorted(ALLOWED_EXTENSIONS)} sont "
            "acceptés — xlsx et pptx sont hors v1 parce qu'openpyxl et python-pptx ne "
            "sont pas des moteurs de template (contrat du bac à sable Jinja2)."
        )
    return extension


def _check_size(content: bytes, max_size_mb: int) -> None:
    """Étape 3 : taille du fichier reçu, AVANT toute décompression."""
    limit = max_size_mb * 1024 * 1024
    if len(content) > limit:
        raise TemplateRefusedError(f"template trop volumineux : {len(content)} octets > {limit} (TEMPLATE_MAX_SIZE_MB={max_size_mb}).")


def _check_zip_safety(content: bytes, max_unzipped_mb: int) -> None:
    """Étape 4 : bombe zip et XXE, sans jamais faire confiance à l'en-tête.

    Un `.docx` est une archive ZIP : 2 Ko peuvent décompresser en gigaoctets. La
    parade se fait en DEUX temps, parce qu'aucun des deux ne suffit :

    1. la somme des tailles DÉCLARÉES rejette une bombe naïve sans rien décompresser ;
    2. mais l'en-tête d'un ZIP est écrit par celui qui le fabrique — il peut annoncer
       10 Ko et en produire 10 Go. Chaque entrée est donc relue par un flux borné au
       reste du budget + 1 octet : si l'octet de trop arrive, on refuse sans avoir
       jamais tenu plus que la limite en mémoire.
    """
    limit = max_unzipped_mb * 1024 * 1024
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ZIP_ENTRIES:
                raise TemplateRefusedError(
                    f"archive à {len(entries)} entrées > {MAX_ZIP_ENTRIES} : un .docx légitime en compte quelques dizaines."
                )
            declared = sum(entry.file_size for entry in entries)
            if declared > limit:
                raise TemplateRefusedError(
                    f"taille décompressée annoncée {declared} octets > {limit} (TEMPLATE_MAX_UNZIPPED_MB={max_unzipped_mb})."
                )
            _inspect_entries(archive, entries, limit, max_unzipped_mb)
    except zipfile.BadZipFile as err:
        raise TemplateRefusedError(f"archive .docx illisible : {err}") from err


def _inspect_entries(
    archive: zipfile.ZipFile,
    entries: list[zipfile.ZipInfo],
    limit: int,
    max_unzipped_mb: int,
) -> None:
    """Décompresse UNE fois chaque entrée, borné, et vérifie XXE au passage."""
    remaining = limit
    for entry in entries:
        with archive.open(entry) as stream:
            blob = stream.read(remaining + 1)
        if len(blob) > remaining:
            raise TemplateRefusedError(
                f"taille décompressée réelle > {limit} octets "
                f"(TEMPLATE_MAX_UNZIPPED_MB={max_unzipped_mb}) — l'en-tête de l'archive "
                "annonçait moins."
            )
        remaining -= len(blob)
        _check_no_doctype(entry.filename, blob)


def _check_no_doctype(name: str, blob: bytes) -> None:
    """Refuse toute déclaration DOCTYPE dans une partie XML — parade XXE.

    Une entité externe (`<!ENTITY x SYSTEM "file:///etc/passwd">`) fait lire le disque
    par le parseur, avant même que Jinja entre en jeu. On refuse la FORME plutôt que
    d'énumérer les entités dangereuses : une partie OOXML légitime ne porte jamais de
    DTD, donc « pas de DOCTYPE » est une propriété vérifiable, là où une liste
    d'entités interdites en oublierait toujours une — le même argument que pour
    DuckDB (§5.3b) et pour les identifiants de chemin (§11.1c).
    """
    if not name.lower().endswith(XML_PART_SUFFIXES):
        return
    if b"<!DOCTYPE" in blob.upper():
        raise TemplateRefusedError(
            f"déclaration DOCTYPE refusée dans {name} : une partie OOXML légitime n'en "
            "porte jamais, et une entité externe ferait lire le disque au parseur."
        )


def analyze_upload(content: bytes, extension: str) -> list[str]:
    """Étapes 5-6 : analyse Jinja BLOQUANTE, puis placeholders rendus à l'utilisateur.

    Voir la docstring de `render.py` : c'est ici qu'un `{{ cycler.__init__ }}` est
    refusé, au moment où l'utilisateur peut encore corriger son fichier. Le bac à
    sable du rendu reste la seconde barrière, il ne remplace pas celle-ci.
    """
    if extension == ".html":
        return analyze_template(content.decode("utf-8", errors="replace"))
    return analyze_template(docx_template_source(content))


# ------------------------------------------------------------------------------
# Stockage et résolution
# ------------------------------------------------------------------------------
def _next_version(directory: Path) -> str:
    """vNNN suivant. Une version n'écrase jamais la précédente : un rapport déjà
    produit doit rester reproductible depuis le template exact qui l'a produit."""
    existing = [p for p in directory.glob("v*") if p.suffix in ALLOWED_EXTENSIONS]
    return f"v{len(existing) + 1:03d}"


def store_template(
    root: Path,
    template_id: str,
    filename: str,
    content: bytes,
    *,
    max_size_mb: int,
    max_unzipped_mb: int,
    make_champion: bool = True,
) -> TemplateRecord:
    """Les sept étapes de §8.2, dans l'ordre. Rien n'est écrit avant la cinquième."""
    validate_identifier(template_id, field="template_id")
    extension = _check_extension(filename)
    _check_size(content, max_size_mb)
    if extension == ".docx":
        _check_zip_safety(content, max_unzipped_mb)
    placeholders = analyze_upload(content, extension)

    directory = confine(root, template_id)
    directory.mkdir(parents=True, exist_ok=True)
    version = _next_version(directory)
    destination = directory / f"{version}{extension}"
    destination.write_bytes(content)
    if make_champion:
        write_atomically(directory / CHAMPION_MARKER, version)

    return TemplateRecord(
        template_id=template_id,
        version=version,
        extension=extension,
        report_format=ALLOWED_EXTENSIONS[extension],
        sha256=sha256_bytes(content),
        placeholders=placeholders,
        path=destination,
    )


def resolve_template(root: Path, reference: str) -> Path:
    """Résout « template_id@vNNN », ou « template_id » seul via le CHAMPION.

    La référence est découpée AVANT validation et chaque moitié validée séparément :
    valider « template_id@v002 » d'un bloc obligerait à autoriser « @ » dans le motif
    des identifiants, donc à l'autoriser aussi là où il n'a rien à faire (§11.1c).
    """
    template_id, version = split_reference(reference)
    directory = confine(root, template_id)
    if not directory.is_dir():
        raise TemplateNotFoundError(f"template inconnu : {reference!r}. Disponibles : {list_template_ids(root) or 'aucun'}")
    if version is None:
        champion = directory / CHAMPION_MARKER
        if not champion.is_file():
            raise TemplateNotFoundError(f"{template_id} : aucun marqueur CHAMPION, préciser @vNNN")
        version = champion.read_text(encoding="utf-8").strip()

    for extension in ALLOWED_EXTENSIONS:
        candidate = directory / f"{version}{extension}"
        if candidate.is_file():
            return candidate
    raise TemplateNotFoundError(f"{template_id}@{version} : aucun fichier dans {directory}")


def list_template_ids(root: Path) -> list[str]:
    """Les identifiants disponibles — sert l'API et l'agent créateur."""
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def describe_templates(root: Path) -> list[dict[str, object]]:
    """Catalogue lisible : id, versions, champion. Sert `GET /api/templates`."""
    catalogue: list[dict[str, object]] = []
    for template_id in list_template_ids(root):
        directory = root / template_id
        champion_file = directory / CHAMPION_MARKER
        catalogue.append(
            {
                "template_id": template_id,
                "versions": sorted(p.stem for p in directory.iterdir() if p.suffix in ALLOWED_EXTENSIONS),
                "champion": champion_file.read_text(encoding="utf-8").strip() if champion_file.is_file() else None,
            }
        )
    return catalogue
