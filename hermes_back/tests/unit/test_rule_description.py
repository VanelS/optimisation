"""A judge rule may carry a written description, plain or per language, shown next to its name in the results."""

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from pydantic import ValidationError

from app.api import executions
from app.core import control_store
from app.main_pipeline_control.models.control_params import Rule

CONDITION = [{"column": "Section_T_NT", "op": "ne", "value": "T"}]


def test_a_rule_accepts_a_plain_or_bilingual_description():
    assert Rule(name="r", status="ko", all_of=CONDITION).description is None
    assert Rule(name="r", status="ko", all_of=CONDITION, description="Section non traitée").description == "Section non traitée"
    bilingual = {"fr": "Section non traitée", "en": "Section not treated"}
    assert Rule(name="r", status="ko", all_of=CONDITION, description=bilingual).description == bilingual


def test_a_description_in_another_language_is_refused():
    with pytest.raises(ValidationError):
        Rule(name="r", status="ko", all_of=CONDITION, description={"de": "Abschnitt"})


def _definition(rules: list[dict]) -> dict:
    return {
        "control_id": "od_data_generation",
        "label": "Génération OD",
        "data_ingestion": {"sources": {"entries_od": {"mode": "csv"}}},
        "data_transformation": {"engine": "python", "transform_ref": "od_data_generation.build"},
        "process_control": {"identity_columns": ["Key"], "rules": rules},
    }


def test_the_rules_summary_returns_the_description(tmp_path: Path, monkeypatch):
    described = {"fr": "Section non traitée", "en": "Section not treated"}
    rules = [
        {"name": "section_not_treated", "status": "ko", "all_of": CONDITION, "description": described},
        {"name": "bu_missing", "status": "ko", "all_of": [{"column": "BU3_BU5_ShortName", "op": "eq", "value": "Missing"}]},
    ]
    control_store.save_version(tmp_path / "controls", "od_data_generation", _definition(rules))
    parquet = tmp_path / "processed.parquet"
    pd.DataFrame(
        {
            "control_rule": ["section_not_treated", "section_not_treated", "bu_missing"],
            "control_status": ["ko", "ok", "ko"],
            "control_detail": ["NT", None, "Missing"],
        }
    ).to_parquet(parquet)
    found = {"control_id": "od_data_generation", "control_version": "v001"}
    monkeypatch.setattr(executions, "_run_context", lambda ctx, run_id, scope, phase=None: (found, tmp_path))
    monkeypatch.setattr(executions, "_processed_parquet", lambda directory: parquet)
    ctx = SimpleNamespace(controls_root=tmp_path / "controls", db_path=tmp_path / "hermes.db")

    summary = {s.rule_name: s for s in executions.rules_summary("RUN1", ctx, scope=None)}

    assert summary["section_not_treated"].description == described
    assert summary["bu_missing"].description is None
