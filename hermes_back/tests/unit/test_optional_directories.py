"""The OD generation runs without the Windows and people directories: they are optional whatever the control document says."""

from pathlib import Path

from app.api import controls
from app.core import control_store
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.optional_sources import optional_by_design
from app.main_pipeline_control.orchestrator.runner import check_sources
from app.main_pipeline_control.step2_data_transformation.transform.od_data_generation import REQUIRED_SOURCES

DIRECTORIES = {"directory_windows", "directory_people"}


def _definition(control_id: str = "od_data_generation") -> dict:
    sources = {name: {"mode": "csv"} for name in ("entries_od", "accounts", *sorted(DIRECTORIES))}
    return {
        "control_id": control_id,
        "label": "OD",
        "data_ingestion": {"sources": sources},  # every source declared required, the default
        "data_transformation": {"engine": "python", "transform_ref": "od_data_generation.build"},
        "process_control": {},
    }


def test_the_directories_are_optional_for_the_od_generation():
    params = ControlParams.model_validate(_definition())
    assert set(params.required_source_names) == {"entries_od", "accounts"}
    assert set(params.optional_source_names) == DIRECTORIES
    check_sources(params, {"entries_od": "e.csv", "accounts": "a.csv"})  # no directory: accepted


def test_another_control_keeps_them_required():
    params = ControlParams.model_validate(_definition("other_control"))
    assert DIRECTORIES <= set(params.required_source_names)


def test_the_transform_never_requires_what_is_optional_by_design():
    assert optional_by_design("od_data_generation") == DIRECTORIES
    assert not REQUIRED_SOURCES & optional_by_design("od_data_generation")


def test_the_launch_screen_shows_them_as_optional(tmp_path: Path):
    control_store.save_version(tmp_path, "od_data_generation", _definition())
    fields = controls._maquette_fields(tmp_path, "od_data_generation", "v001")
    assert set(fields["optional_source_names"]) == DIRECTORIES
