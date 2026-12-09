"""Registre des requêtes SQL versionnées. Module PUR (lecture de fichiers exclue :
elle est faite par le nœud, qui passe le texte).

Le SQL est versionné comme le code Python. L'argument qui écarte le Python inline —
« rend chaque transformation intestable par la suite de tests » — s'applique mot
pour mot à une requête qui voyage dans le JSON : ni relue, ni committée, ni
couverte par un test.
"""

import re
from dataclasses import dataclass
from pathlib import Path

GRAIN_PATTERN = re.compile(r"^--\s*grain\s*:\s*(row|aggregated)\s*$", re.MULTILINE)
MULTIPLE_STATEMENT_PATTERN = re.compile(r";\s*\S")


class QueryNotFoundError(KeyError):
    """La référence SQL demandée n'existe pas."""


class InvalidQueryError(ValueError):
    """La requête ne respecte pas le contrat du registre SQL."""


@dataclass(frozen=True)
class SqlEntry:
    """Une requête enregistrée."""

    name: str
    version: str
    text: str
    grain: str

    @property
    def reference(self) -> str:
        """« revenue.reconcile@v002 »."""
        return f"{self.name}@{self.version}"


def _root(base: Path) -> Path:
    return base / "sql"


def list_queries(base: Path) -> list[SqlEntry]:
    """Catalogue complet — sert l'outil `list_sql_refs` de l'agent créateur."""
    root = _root(base)
    if not root.is_dir():
        return []
    entries: list[SqlEntry] = []
    for directory in sorted(p for p in root.iterdir() if p.is_dir()):
        for file in sorted(directory.glob("v*.sql")):
            text = file.read_text(encoding="utf-8")
            entries.append(
                SqlEntry(
                    name=directory.name,
                    version=file.stem,
                    text=text,
                    grain=declared_grain(text),
                )
            )
    return entries


def declared_grain(text: str) -> str:
    """Lit `-- grain: aggregated` en tête de requête. « row » par défaut.

    Une requête qui agrège sans le déclarer casserait la traçabilité de ligne sans
    que rien ne le signale ; le déclarer permet au nœud de vérifier que
    `_source_rows` est bien produite.
    """
    found = GRAIN_PATTERN.search(text)
    return found.group(1) if found else "row"


def resolve_sql(base: Path, reference: str) -> SqlEntry:
    """Résout « nom@vNNN », ou « nom » seul via le marqueur CHAMPION."""
    name, _, version = reference.partition("@")
    directory = _root(base) / name
    if not directory.is_dir():
        available = sorted({e.name for e in list_queries(base)})
        raise QueryNotFoundError(f"requête inconnue : {reference!r}. Disponibles : {available or 'aucune'}")
    if not version:
        champion = directory / "CHAMPION"
        if not champion.is_file():
            raise QueryNotFoundError(f"{name} : aucun marqueur CHAMPION, préciser @vNNN")
        version = champion.read_text(encoding="utf-8").strip()

    file = directory / f"{version}.sql"
    if not file.is_file():
        raise QueryNotFoundError(f"{name}@{version} : fichier absent ({file})")
    text = file.read_text(encoding="utf-8")
    validate_query(text, reference=f"{name}@{version}")
    return SqlEntry(name=name, version=version, text=text, grain=declared_grain(text))


def validate_query(text: str, *, reference: str = "<requête>") -> None:
    """Vérifie le contrat : une seule instruction, un SELECT.

    L'interdiction d'accès fichier n'est PAS faite ici par liste noire de noms :
    elle est faite en fermant le moteur (`enable_external_access=false`) avant
    d'exécuter. Une liste noire oublie toujours un membre — read_text, read_blob,
    glob, INSTALL, ou le simple `FROM '/chemin.parquet'`.
    """
    body = "\n".join(line for line in text.splitlines() if not line.strip().startswith("--")).strip()
    if not body:
        raise InvalidQueryError(f"{reference} : requête vide")
    if MULTIPLE_STATEMENT_PATTERN.search(body.rstrip().rstrip(";")):
        raise InvalidQueryError(f"{reference} : une seule instruction SELECT autorisée")
    first_word = body.split(None, 1)[0].upper()
    if first_word not in {"SELECT", "WITH"}:
        raise InvalidQueryError(f"{reference} : la requête doit commencer par SELECT ou WITH (trouvé {first_word!r})")
