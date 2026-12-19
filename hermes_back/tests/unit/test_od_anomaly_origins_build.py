"""Le traitement OD rend l'origine de ses anomalies : un résumé dans ses métriques, une table dans ses artefacts.

Le diagnostic est une aide. Il ne change ni la synthèse ni les contrôles, et son échec ne coûte pas le run.
"""

import json
from pathlib import Path

import pandas as pd
import pytest
from od_origins_support import ENTRIES, frame, sources

from app import config as app_config
from app.main_pipeline_control.graph import nodes
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.step2_data_transformation.transform import od_anomaly_origins, od_data_generation


def _with_an_unknown_account() -> dict[str, pd.DataFrame]:
    return sources(entries_od=frame(ENTRIES, PCI=["999999", "702000"]))


def test_build_reports_the_origins_of_its_anomalies():
    _synthesis, stats = od_data_generation.build(_with_an_unknown_account())

    (origin,) = stats["anomaly_origins"]["columns"]["PCI_Classification"]["origins"]
    assert (origin["code"], origin["source"], origin["values"]) == ("key_absent", "accounts", [{"value": "999999", "n_rows": 1}])
    detail = stats["artifacts"]["control_anomaly_origins"]
    assert list(detail.columns) == od_anomaly_origins.DETAIL_COLUMNS and set(detail["Value"]) == {"999999"}
    json.dumps(stats["anomaly_origins"])


def test_build_leaves_the_synthesis_and_the_controls_unchanged(monkeypatch: pytest.MonkeyPatch):
    synthesis, stats = od_data_generation.build(_with_an_unknown_account())
    assert "anomaly_origins" in stats
    monkeypatch.setattr(od_anomaly_origins, "diagnose", lambda *_tables: ({"version": 1, "columns": {}}, pd.DataFrame()))

    bare_synthesis, bare = od_data_generation.build(_with_an_unknown_account())

    pd.testing.assert_frame_equal(synthesis, bare_synthesis)
    assert (stats["control_counts"], stats["draft"]) == (bare["control_counts"], bare["draft"])
    assert "anomaly_origins" not in stats["control_counts"]


def test_a_clean_build_writes_no_origin_file():
    _synthesis, stats = od_data_generation.build(sources())

    assert stats["anomaly_origins"] == {"version": 1, "columns": {}}
    assert "control_anomaly_origins" not in stats["artifacts"]


def test_a_failing_diagnosis_does_not_fail_the_build(monkeypatch: pytest.MonkeyPatch):
    calls: list[int] = []

    def broken(*_tables):
        calls.append(1)
        raise RuntimeError("diagnostic cassé")

    monkeypatch.setattr(od_anomaly_origins, "diagnose", broken)

    synthesis, stats = od_data_generation.build(_with_an_unknown_account())

    assert calls == [1] and len(synthesis) == 2
    assert "anomaly_origins" not in stats and "control_anomaly_origins" not in stats["artifacts"]


def test_the_action_writes_the_origins_as_anomaly_origins_csv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Le fichier que l'écran propose : `anomaly_origins.csv`, à côté de `synthese_od.csv`."""
    untracked = tmp_path / "untracked"
    monkeypatch.setattr(app_config, "get_untracked_dir", lambda: untracked)
    synthesis, stats = od_data_generation.build(_with_an_unknown_account())
    paths = {}
    for name in ("full_data", "synthese_od", "control_anomaly_origins"):
        paths[name] = str(tmp_path / f"{name}.parquet")
        stats["artifacts"][name].to_parquet(paths[name])
    state = {
        "run_id": "01RUNTEST",
        "control_id": "od_data_generation",
        "run_timestamp": "20261219_080000",
        "processed_path": paths["synthese_od"],
        "status_counts": {"ok": 1, "ko": 1},
        "n_new_ko": 1,
        "transform_artifact_paths": paths,
    }
    params = ControlParams.model_validate(
        {
            "control_id": "od_data_generation",
            "label": "OD",
            "data_ingestion": {"sources": {"entries_od": {"mode": "csv"}}},
            "data_transformation": {"engine": "python", "transform_ref": "passthrough.copy"},
            "process_control": {},
        }
    )

    nodes.node_action(state, {"configurable": {"params": params}})

    written = pd.read_csv(
        untracked / "runs" / "od_data_generation" / "01RUNTEST" / "anomaly_origins.csv", sep=";", encoding="utf-8-sig", dtype=str
    )
    assert list(written.columns) == od_anomaly_origins.DETAIL_COLUMNS
    assert set(written["Value"]) == {"999999"} and len(synthesis) == 2
