"""Les objets partagés par toutes les routes : chemins et pool d'exécution.

Rassemblés ici pour une raison de TEST : `state` de l'application est réassignable,
donc un test peut pointer le magasin de contrôles et la base sur un `tmp_path` sans
toucher aux variables d'environnement du processus. Un singleton de module rendrait
ça impossible et ferait écrire les tests dans les vrais répertoires.
"""

from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request, status

from app import config
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner


@dataclass
class AppContext:
    """Tout ce dont les routes ont besoin, en un objet."""

    db_path: Path
    controls_root: Path
    templates_root: Path
    inputs_root: Path
    evidence_root: Path
    untracked_dir: Path
    runner: ExecutionRunner

    @classmethod
    def from_config(cls) -> "AppContext":
        """Construit le contexte depuis la configuration d'exploitation."""
        data_dir = config.get_data_dir()
        controls_root = data_dir / "controls"
        db_path = config.get_db_path()
        return cls(
            db_path=db_path,
            controls_root=controls_root,
            templates_root=data_dir / "templates",
            inputs_root=data_dir / "inputs",
            evidence_root=data_dir / "evidence",
            untracked_dir=config.get_untracked_dir(),
            runner=ExecutionRunner(db_path=db_path, controls_root=controls_root),
        )

    def ensure_directories(self) -> None:
        """Crée les répertoires attendus. Une API qui répond 500 « répertoire absent »
        au premier appel est une API qu'on croit cassée."""
        for path in (self.controls_root, self.templates_root, self.inputs_root, self.evidence_root):
            path.mkdir(parents=True, exist_ok=True)


def context(request: Request) -> AppContext:
    """Dépendance FastAPI : le contexte porté par l'application."""
    ctx: AppContext | None = getattr(request.app.state, "context", None)
    if ctx is None:  # pragma: no cover - impossible via create_app
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="contexte d'application non initialisé")
    return ctx
