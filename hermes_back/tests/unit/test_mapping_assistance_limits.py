"""The AI correction of the mapping accepts the same file sizes as the rest of the application (500 MB).

It used to refuse an .xlsx mapping above 3 MB ("Mapping trop volumineux."), a limit missed when every upload
limit went to 500 MB.
"""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import mapping_assistance
from app.api.mapping_assistance import MappingContext, resolve_mapping
from app.core import control_store

CONTROL = "manual_entries_categorization"


@pytest.fixture
def ctx(tmp_path: Path) -> SimpleNamespace:
    control_store.save_version(
        tmp_path / "controls",
        CONTROL,
        {
            "control_id": CONTROL,
            "label": "Manual Entries Categorization",
            "data_ingestion": {
                "sources": {
                    "synthese_od": {"mode": "csv", "separator": ";"},
                    "mapping_categorization": {
                        "mode": "xlsx",
                        "sheet": "Mapping_Categorization_Formula",
                        "instruction": "Whole sheet.",
                    },
                }
            },
            "data_transformation": {"engine": "python", "transform_ref": "manual_entries_categorization.apply_rules@v1"},
            "process_control": {},
        },
    )
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    return SimpleNamespace(controls_root=tmp_path / "controls", inputs_root=inputs, db_path=tmp_path / "hermes.db")


def test_a_mapping_above_3_mb_is_read(ctx: SimpleNamespace):
    (ctx.inputs_root / "mapping.xlsx").write_bytes(os.urandom(4 * 1024 * 1024))  # 4 MB, not even a workbook
    with pytest.raises(HTTPException) as error:
        resolve_mapping(CONTROL, MappingContext(filename="mapping.xlsx", version="v001"), ctx, scope=None)
    # The size passes: the file is opened, and refused for what it is (not a workbook), not for its size.
    assert error.value.detail["message"] == "Classeur XLSX illisible."


def test_the_limit_is_the_one_of_the_mapping_correction(monkeypatch: pytest.MonkeyPatch, ctx: SimpleNamespace):
    monkeypatch.setitem(mapping_assistance.MAX_MAPPING_BYTES, ".xlsx", 1024)
    (ctx.inputs_root / "mapping.xlsx").write_bytes(b"x" * 2048)
    with pytest.raises(HTTPException) as error:
        resolve_mapping(CONTROL, MappingContext(filename="mapping.xlsx", version="v001"), ctx, scope=None)
    assert error.value.detail["message"] == "Mapping trop volumineux."
