"""Définitions de test du run fusionné « Écritures manuelles » (enrichissement OD puis catégorisation).

Module d'appui partagé par les tests `test_fused_run_*` : il ne contient aucun test.
"""

from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from app import config
from app.core import control_store, repository
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner
from app.main_pipeline_control.step2_data_transformation.transform import registry

CATEGORIZATION = "manual_entries_categorization"
OD = "od_data_generation"
#: Enrichissement de test : recopie la source et rend les deux artefacts que l'action OD écrit en CSV.
ENRICH = "fused_test.enrich@v1"
ENTRIES = "Key;Department;PCI_Classification;Amount\nK1;FDI;Missing;10\nK2;FDI;Classified;20\nK3;OPS;Classified;30\n"
#: Les mêmes écritures sans anomalie de cohérence : le run fusionné va jusqu'à la catégorisation.
CLEAN_ENTRIES = ENTRIES.replace("Missing", "Classified")
Q1 = "Key;Macro_Category\nK1;Fees\n"

if ENRICH not in registry._REGISTRY:

    @registry.register("fused_test.enrich", version="v1")
    def _enrich(sources: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, dict[str, Any]]:
        frame = sources["entries_od"].copy()
        return frame, {"artifacts": {"full_data": frame.copy(), "synthese_od": frame.copy()}}


def enrichment_definition(*, transform_ref: str = "passthrough.copy@v1", rule_status: str = "ko") -> dict[str, Any]:
    """Enrichissement à une source, avec un contrôle de cohérence : le PCI ne doit pas être « Missing »."""
    return {
        "control_id": OD,
        "label": "Enrichissement OD (test)",
        "data_ingestion": {"sources": {"entries_od": {"mode": "csv", "separator": ";"}}},
        "data_transformation": {"engine": "python", "transform_ref": transform_ref, "params": {}},
        "process_control": {
            "identity_columns": ["Key"],
            "rules": [
                {
                    "name": "pci_missing",
                    "status": rule_status,
                    "any_of": [{"column": "PCI_Classification", "op": "eq", "value": "Missing"}],
                }
            ],
        },
    }


def categorization_definition(
    *, enrichment: bool = True, transform_ref: str = "manual_entries_categorization.apply_rules@v1", q1_required: bool = False
) -> dict[str, Any]:
    """Catégorisation avec ses trois sources ; `enrichment` ajoute le bloc qui en fait un run fusionné."""
    definition: dict[str, Any] = {
        "control_id": CATEGORIZATION,
        "label": "Écritures manuelles (test)",
        "data_ingestion": {
            "sources": {
                "synthese_od": {"mode": "csv", "separator": ";", "encoding": "utf-8-sig"},
                "synthese_od_q1": {"mode": "csv", "separator": ";", "required": q1_required},
                "mapping_categorization": {"mode": "xlsx", "sheet": "Mapping", "cell_range": "A1:Z100", "required": False},
            }
        },
        "data_transformation": {
            "engine": "python",
            "transform_ref": transform_ref,
            "params": {
                "rules_source": "inline",
                "categorization_rules": [],
                "enable_ai_fallback": False,
                "enable_ai_submacro_completion": False,
            },
        },
        "process_control": {"identity_columns": ["Key"]},
    }
    if enrichment:
        definition["enrichment"] = {"control_id": OD}
    return definition


def save_controls(controls_root: Path, **definitions: dict[str, Any]) -> None:
    """Enregistre chaque définition comme nouvelle version champion de son contrôle."""
    for definition in definitions.values():
        control_store.save_version(controls_root, definition["control_id"], definition)


def make_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, entries: str = ENTRIES, **definitions: dict[str, Any]
) -> dict[str, Path]:
    """Dossier de données, base, contrôles et fichiers d'entrée d'un run fusionné de test."""
    untracked = tmp_path / "untracked"
    monkeypatch.setenv("UNTRACKED_DIR", str(untracked))
    monkeypatch.setattr(config, "get_untracked_dir", lambda: untracked)
    controls = tmp_path / "controls"
    save_controls(
        controls,
        **{"enrichment": enrichment_definition(transform_ref=ENRICH), "categorization": categorization_definition(), **definitions},
    )
    db_path = tmp_path / "hermes.db"
    run_migrations(db_path)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "entries.csv").write_text(entries, encoding="utf-8")
    (inputs / "q1.csv").write_text(Q1, encoding="utf-8")
    return {"db": db_path, "controls": controls, "inputs": inputs, "untracked": untracked}


FUSED_SOURCES = {"entries_od": "entries.csv", "synthese_od_q1": "q1.csv"}


def launch(
    workspace: dict[str, Path], *, sources: dict[str, str] | None = None, run: bool = True, choose: Any = "available", **options: Any
) -> dict[str, Any]:
    """Lance le contrôle fusionné et rend sa ligne d'exécution.

    Un run sans KO s'arrête pour le choix des étapes : par défaut il est repris avec toutes les étapes que sa porte
    permet (`choose="available"`), ou avec `choose` ; `choose=None` le laisse arrêté.

    `run=False` : le worker ne s'exécute pas (ligne `queued`) ; ses arguments sont rendus sous la clé `_worker_args`.
    """
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    worker_args: list[tuple[Any, ...]] = []
    if not run:
        runner._run = lambda *args, **kwargs: worker_args.append(args)  # type: ignore[method-assign]
    try:
        submitted = runner.submit(
            CATEGORIZATION, dict(FUSED_SOURCES if sources is None else sources), inputs_root=workspace["inputs"], **options
        )
        runner.wait(submitted.run_id, timeout=120)
    finally:
        runner.shutdown(wait=True)
    execution = repository.get_execution(workspace["db"], submitted.run_id) or {}
    gate = ((execution.get("transform_metrics") or {}).get("fusion") or {}).get("gate") or {}
    if run and choose is not None and execution.get("status") == repository.STATUS_HALTED and gate.get("reason") == "choice":
        chosen = {step: True for step, possible in gate["available"].items() if possible} if choose == "available" else choose
        execution = resume(workspace, submitted.run_id, steps=chosen)
    if worker_args:
        execution["_worker_args"] = worker_args[0]
    return execution


def resume(
    workspace: dict[str, Path], run_id: str, *, author_id: str | None = "sub:u1", launched_by: str | None = "Ada", steps: Any = None
) -> dict[str, Any]:
    """Reprend un run arrêté (nouveau serveur : autre `ExecutionRunner`) et rend sa ligne d'exécution à la fin."""
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    try:
        runner.resume(run_id, author_id=author_id, launched_by=launched_by, steps=steps)
        runner.wait(run_id, timeout=120)
    finally:
        runner.shutdown(wait=True)
    return repository.get_execution(workspace["db"], run_id) or {}


def through_the_gate(runner: ExecutionRunner, db_path: Path, run_id: str) -> dict[str, Any]:
    """Run arrêté pour le choix des étapes : le reprend avec toutes celles que sa porte permet, et rend sa ligne.

    Un run arrêté pour un KO de cohérence reste arrêté : c'est au test de décider de le reprendre.
    """
    execution = repository.get_execution(db_path, run_id) or {}
    gate = ((execution.get("transform_metrics") or {}).get("fusion") or {}).get("gate") or {}
    if execution.get("status") == repository.STATUS_HALTED and gate.get("reason") == "choice":
        chosen = {step: True for step, possible in gate["available"].items() if possible}
        runner.resume(run_id, author_id="sub:u1", launched_by="Ada", steps=chosen)
        runner.wait(run_id, timeout=120)
        execution = repository.get_execution(db_path, run_id) or {}
    return execution


def steps(workspace: dict[str, Path], run_id: str) -> dict[str, str]:
    return {step["step_key"]: step["status"] for step in repository.list_steps(workspace["db"], run_id)}


def history(workspace: dict[str, Path], run_id: str) -> list[tuple[str, str]]:
    """(type d'action, résultat) des événements d'historique du run, du plus ancien au plus récent."""
    from app.core.database import get_connection

    rows = get_connection(workspace["db"]).execute(
        "SELECT action_type, result FROM history_events WHERE run_id = ? ORDER BY occurred_at, rowid", (run_id,)
    )
    return [(row["action_type"], row["result"]) for row in rows]
