"""Signatures stables. Module PUR.

Toutes les clés du système passent par ici : identité métier d'une ligne, signature
d'en-tête, clé de cache LLM. Aucune n'est construite par concaténation de chaînes —
voir `_canonical_sha256`.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    """Hache un dictionnaire par sa forme JSON canonique, jamais par concaténation.

    Une concaténation « a » + « bc » et « ab » + « c » donne les mêmes octets pour
    des entrées différentes. Un JSON trié rend la frontière entre champs explicite.
    """
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def sha256_file(path: Path, block_size: int = 65_536) -> str:
    """Empreinte d'un fichier, lue par blocs pour ne pas charger un classeur entier."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(block_size), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    """Empreinte d'un texte — prompts, requêtes SQL, définitions de contrôle."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(content: bytes) -> str:
    """Empreinte d'un contenu binaire déjà en mémoire — template uploadé.

    Distincte de `sha256_text` à dessein : hacher un `.docx` après un décodage en
    texte donnerait une empreinte du décodage, pas du fichier, et deux archives
    différentes pourraient la partager.
    """
    return hashlib.sha256(content).hexdigest()


def fingerprint(value: Any) -> str:
    """Empreinte SHA-256 canonique d'une structure de données arbitraire."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def compute_header_signature(columns: Iterable[str]) -> str:
    """Signature de la structure de colonnes d'une source.

    L'ordre compte : deux colonnes permutées changent le sens de la donnée lue,
    donc la signature doit changer aussi.
    """
    return _canonical_sha256({"colonnes": list(columns)})


def business_identity_key(values: Mapping[str, Any]) -> str:
    """Clé MÉTIER d'une ligne, calculée depuis les `identity_columns` déclarées.

    Jamais depuis `_source_row` : un numéro de ligne désigne une position, pas une
    entité. Une filiale insérée en position 3 décale tout ce qui suit, et toutes les
    dispositions déjà enregistrées cesseraient de correspondre.
    """
    return _canonical_sha256({str(key): values[key] for key in sorted(values)})


def llm_cache_key(
    *,
    input_sha: str,
    instruction: str,
    prompt_set_sha: str,
    model: str,
    temperature: float,
) -> str:
    """Clé du cache d'appels LLM : entrée, prompt, modèle — les trois, plus la
    température.

    Une clé qui ignore le prompt sert une réponse obsolète comme si elle était
    fraîche, et on conclut « le nouveau prompt n'apporte rien » (CLAUDE.md §13.2).
    """
    return _canonical_sha256(
        {
            "entree_sha": input_sha,
            "instruction": instruction,
            "prompt_set_sha": prompt_set_sha,
            "modele": model,
            "temperature": temperature,
        }
    )
