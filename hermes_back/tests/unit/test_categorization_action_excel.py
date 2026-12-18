"""Catégorisation des entrées manuelles : un seul classeur, celui des périmètres, avec une feuille Global.

Plus de classeur principal séparé (``…_processed_<ts>.xlsx``) ni d'archive CC&C : la feuille Global
du classeur des périmètres porte toutes les lignes du résultat.
"""

from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from app import config as app_config
from app.main_pipeline_control.graph import nodes
from app.main_pipeline_control.models.control_params import ControlParams

CONTROL = "manual_entries_categorization"
TIMESTAMP = "20261218_081500"


def _params() -> ControlParams:
    return ControlParams.model_validate(
        {
            "control_id": CONTROL,
            "label": CONTROL,
            "data_ingestion": {"sources": {"entries_od": {"mode": "csv"}}},
            "data_transformation": {
                "engine": "python",
                "transform_ref": "passthrough.copy",
                "params": {"location_apac_entities": ["PA868"]},
            },
            "process_control": {},
        }
    )


@pytest.fixture
def untracked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "untracked"
    monkeypatch.setattr(app_config, "get_untracked_dir", lambda: root)
    return root


def test_the_categorization_writes_only_the_perimeter_workbook_with_every_row(tmp_path: Path, untracked: Path):
    result = pd.DataFrame(
        {
            "Key": ["0|1", "1|1", "2|1"],
            "Entity": ["NX000", "PA868", "XX001"],
            "macro_category": ["Fees", "Missing", "Fees"],
            "submacro_category": ["Brokerage", "Missing", "Brokerage"],
            "PCI_Classification": ["PnL", "Bilan", "PnL"],
            "Account_Typology": ["STANDARD", "STANDARD", "STANDARD"],
            "Operator_Name": ["Opérateur", "Opérateur", "Opérateur"],
            "control_status": ["ok", "ko", "ok"],
        }
    )
    processed = tmp_path / "processed.parquet"
    result.to_parquet(processed)
    state = {
        "run_id": "01RUNCAT",
        "control_id": CONTROL,
        "run_timestamp": TIMESTAMP,
        "processed_path": str(processed),
        "status_counts": {"ok": 2, "ko": 1},
        "n_new_ko": 1,
    }

    output = nodes.node_action(state, {"configurable": {"params": _params()}})

    run_dir = untracked / "runs" / CONTROL / "01RUNCAT"
    perimeters = run_dir / f"{CONTROL}_perimeters_{TIMESTAMP}.xlsx"
    assert sorted(path.name for path in run_dir.iterdir()) == [perimeters.name]  # ni _processed_.xlsx ni archive CC&C
    # Le classeur des périmètres est l'Excel du run : l'export Excel reste proposé (excel_available).
    assert output["excel_path"] == output["perimeters_path"] == str(perimeters)
    assert "cc_c_distribution_path" not in output
    workbook = load_workbook(perimeters, read_only=True)
    rows = list(workbook["Global"].iter_rows(values_only=True))
    assert [row[rows[0].index("Key")] for row in rows[1:]] == ["0|1", "1|1", "2|1"]
