"""The OD generation delivers its results as CSV only: the full Excel took minutes and repeated the CSVs.

Other controls keep their Excel workbook.
"""

from pathlib import Path

import pandas as pd
import pytest

from app import config as app_config
from app.main_pipeline_control.graph import nodes
from app.main_pipeline_control.models.control_params import ControlParams

TIMESTAMP = "20261218_061500"


def _params(control_id: str) -> ControlParams:
    return ControlParams.model_validate(
        {
            "control_id": control_id,
            "label": control_id,
            "data_ingestion": {"sources": {"entries_od": {"mode": "csv"}}},
            "data_transformation": {"engine": "python", "transform_ref": "passthrough.copy"},
            "process_control": {},
        }
    )


def _state(tmp_path: Path, control_id: str) -> dict:
    synthesis = pd.DataFrame({"Entity": ["NX001", "NX002"], "Amount": ["10", "20"], "control_status": ["ok", "ko"]})
    processed = tmp_path / "processed.parquet"
    synthesis.to_parquet(processed)
    full_data = tmp_path / "full_data.parquet"
    pd.concat([synthesis, synthesis]).to_parquet(full_data)
    control = tmp_path / "control_section.parquet"
    synthesis.head(1).to_parquet(control)
    return {
        "run_id": "01RUNTEST",
        "control_id": control_id,
        "run_timestamp": TIMESTAMP,
        "processed_path": str(processed),
        "status_counts": {"ok": 1, "ko": 1},
        "n_new_ko": 1,
        "transform_artifact_paths": {"full_data": str(full_data), "synthese_od": str(processed), "control_section": str(control)},
    }


@pytest.fixture
def untracked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "untracked"
    monkeypatch.setattr(app_config, "get_untracked_dir", lambda: root)
    return root


def test_the_od_generation_writes_its_csv_files_and_no_excel(tmp_path: Path, untracked: Path):
    output = nodes.node_action(_state(tmp_path, "od_data_generation"), {"configurable": {"params": _params("od_data_generation")}})
    run_dir = untracked / "runs" / "od_data_generation" / "01RUNTEST"
    assert "excel_path" not in output
    assert not list(run_dir.glob("*.xlsx"))
    assert sorted(path.name for path in run_dir.glob("*.csv")) == ["full_data.csv", "section.csv", "synthese_od.csv"]
    assert len(pd.read_csv(run_dir / "full_data.csv", sep=";", encoding="utf-8-sig")) == 4


def test_another_control_keeps_its_excel_workbook(tmp_path: Path, untracked: Path):
    output = nodes.node_action(_state(tmp_path, "revenue_check"), {"configurable": {"params": _params("revenue_check")}})
    excel = Path(output["excel_path"])
    assert excel.name == f"revenue_check_processed_{TIMESTAMP}.xlsx"
    assert excel.is_file()
