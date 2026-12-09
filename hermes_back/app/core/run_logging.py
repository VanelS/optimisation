"""Journal dédié à un run : `untracked/runs/<control>/<run_id>/run.log`.
`app.log` mélange tous les runs, l'API et le bruit des sondes. Ce module ajoute,
le temps d'un run, un second sink Loguru qui ne retient que les lignes portant le
`run_id` du run (via `logger.contextualize`) : l'histoire complète d'un run se lit
dans un seul fichier, sans filtrer `app.log`.
Le contexte Loguru est porté par `contextvars` : il est propre au thread worker qui
exécute le run, donc deux runs simultanés ne se mélangent pas. Tout échec de
journalisation est avalé : un problème de disque ne doit jamais faire échouer un
contrôle.
"""
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from loguru import logger
RUN_LOG_NAME = "run.log"
_FORMAT = "{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {extra[run_id]} | {name}:{line} | {message}"
def _belongs_to(run_id: str):
    def accept(record: Any) -> bool:
        return record["extra"].get("run_id") == run_id
    return accept
@contextmanager
def run_log_scope(run_id: str, run_dir: Path) -> Iterator[None]:
    """Contextualise les logs avec `run_id` et les copie dans `run_dir/run.log`."""
    sink_id: int | None = None
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        sink_id = logger.add(
            run_dir / RUN_LOG_NAME,
            level="DEBUG",
            format=_FORMAT,
            encoding="utf-8",
            filter=_belongs_to(run_id),
            enqueue=False,
        )
    except OSError as error:
        logger.warning("journal du run {} indisponible : {}", run_id, error)
    try:
        with logger.contextualize(run_id=run_id):
            yield
    finally:
        if sink_id is not None:
            try:
                logger.remove(sink_id)
            except ValueError:
                pass

