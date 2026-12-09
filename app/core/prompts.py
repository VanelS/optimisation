"""Chargement des prompts versionnés — même mécanisme que le registre SQL.

`src/prompts/<famille>/vNNN/*.txt` + un marqueur `CHAMPION`. Un prompt est du CODE :
il se commite, se relit et se versionne. Un prompt qui voyage dans un JSON n'est ni
relu ni couvert par un test, et on ne sait plus lequel a produit quel résultat.

`prompt_set_sha` entre dans la clé du cache LLM : sans lui, changer un prompt sert
une réponse obsolète comme si elle était fraîche, et on conclut « le nouveau prompt
n'apporte rien » (CLAUDE.md §13.2).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from app.core.utils_hash import sha256_text

PROMPTS_ROOT: Final = Path(__file__).resolve().parents[1] / "prompts"
CHAMPION_MARKER: Final = "CHAMPION"


class PromptNotFoundError(KeyError):
    """La famille ou la version de prompt demandée n'existe pas."""


@dataclass(frozen=True)
class PromptSet:
    """Les fichiers d'une version de prompt, et leur empreinte collective."""

    family: str
    version: str
    parts: dict[str, str]

    @property
    def sha256(self) -> str:
        """Empreinte de TOUS les fichiers, pas seulement du système.

        Modifier `user.txt` sans changer `system.txt` change le prompt réellement
        envoyé : une empreinte qui n'en couvrirait qu'un servirait un cache périmé.
        """
        joined = "\n".join(f"{name}\n{self.parts[name]}" for name in sorted(self.parts))
        return sha256_text(joined)

    def render(self, part: str, **values: object) -> str:
        """Substitue les valeurs dans un fichier. `str.format`, jamais Jinja.

        Un prompt n'a pas besoin d'un moteur de template, et en utiliser un
        rouvrirait la question du bac à sable que §5.5c vient de fermer.
        """
        if part not in self.parts:
            raise PromptNotFoundError(f"{self.family}@{self.version} : pas de {part!r}")
        return self.parts[part].format(**values)


def load_prompts(family: str, version: str | None = None, *, root: Path | None = None) -> PromptSet:
    """Charge une famille de prompts, au CHAMPION par défaut."""
    base = (root or PROMPTS_ROOT) / family
    if not base.is_dir():
        raise PromptNotFoundError(f"famille de prompts inconnue : {family!r} ({base})")

    if version is None:
        marker = base / CHAMPION_MARKER
        if not marker.is_file():
            raise PromptNotFoundError(f"{family} : aucun marqueur CHAMPION, préciser une version")
        version = marker.read_text(encoding="utf-8").strip()

    directory = base / version
    if not directory.is_dir():
        raise PromptNotFoundError(f"{family}@{version} : absent ({directory})")
    parts = {p.stem: p.read_text(encoding="utf-8") for p in sorted(directory.glob("*.txt"))}
    if not parts:
        raise PromptNotFoundError(f"{family}@{version} : aucun fichier .txt")
    return PromptSet(family=family, version=version, parts=parts)
