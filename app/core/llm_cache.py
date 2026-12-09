"""Cache disque des réponses de LLM — obligation n°2 de CLAUDE.md §13.

**Une réponse de LLM est payée : la perdre, c'est la repayer.** Elle est donc écrite
sur disque DÈS SA RÉCEPTION, brute, avant tout parsing, tout post-traitement, toute
validation.

L'ordre est contre-intuitif et il est le cœur du mécanisme :

    reponse = appeler_llm(prompt)          # payé
    cache.put(cle, reponse)                # sauvé AVANT tout
    resultat = parser(reponse)             # si ça lève, la réponse est acquise

Parser avant d'écrire fait perdre la réponse dès que le parsing lève — et le parsing
est précisément ce qui casse le plus souvent.

La clé vient de `utils_hash.llm_cache_key` et hache TROIS choses : l'entrée, le
prompt et le modèle. Une clé qui ignore le prompt sert une réponse obsolète comme si
elle était fraîche : c'est un faux résultat, pire qu'une erreur.
"""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CachedResponse:
    """Une réponse servie par le cache, et ce qu'elle a coûté quand elle a été payée."""

    raw: str
    key: str
    model: str
    created_at: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_eur: float = 0.0


class LlmCache:
    """Cache sur disque, un fichier JSON par clé.

    Un fichier par clé plutôt qu'une base : on peut lire une réponse à la main quand
    un parsing échoue, et supprimer une entrée douteuse sans outil. C'est ce qui
    permet de diagnostiquer sans repayer.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str) -> CachedResponse | None:
        """Rend la réponse si elle a déjà été payée, sinon None.

        Une entrée corrompue est traitée comme une ABSENCE, pas comme une erreur :
        faire échouer tout un run à cause d'un fichier de cache tronqué reviendrait
        à transformer un incident bénin en perte totale.
        """
        path = self._path(key)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return CachedResponse(**payload)
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            logger.warning("entrée de cache illisible (%s) : %s — on repaiera", path.name, error)
            return None

    def put(
        self,
        key: str,
        raw: str,
        *,
        model: str,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_eur: float = 0.0,
    ) -> Path:
        """Écrit la réponse BRUTE. À appeler avant tout parsing."""
        entry = CachedResponse(
            raw=raw,
            key=key,
            model=model,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_eur=cost_eur,
        )
        path = self._path(key)
        # Écriture directe et non atomique, à dessein : un fichier tronqué est relu
        # comme une absence (cf. `get`), donc le pire cas est de repayer un appel.
        # Passer par write_atomically ferait passer l'écriture par la garde
        # anti-auto-modification, dont ce répertoire n'a pas besoin.
        path.write_text(json.dumps(vars(entry), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def stats(self) -> dict[str, Any]:
        """Nombre d'entrées et coût cumulé déjà payé — sert la restitution d'un run."""
        entries = list(self.root.glob("*.json"))
        total = 0.0
        for path in entries:
            try:
                total += float(json.loads(path.read_text(encoding="utf-8")).get("cost_eur", 0.0))
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
        return {"n_entries": len(entries), "cost_eur": round(total, 4)}
