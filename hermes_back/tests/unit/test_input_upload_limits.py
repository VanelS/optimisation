"""Source files of a run may weigh up to 500 MB, whatever their format."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import inputs

MB = 1024 * 1024
USER = {"sub": "u1", "email": "controller@hermes.local"}


@pytest.fixture
def ctx(tmp_path: Path):
    return SimpleNamespace(inputs_root=tmp_path / "inputs", controls_root=tmp_path / "controls")


@pytest.mark.parametrize("suffix", [".xlsx", ".xlsm", ".xlsb", ".csv", ".dset"])
def test_a_500_mb_file_is_accepted_in_every_format(ctx, suffix):
    started = inputs.chunked_init(ctx, inputs.ChunkedUploadInit(filename=f"entries_od{suffix}", total_size=500 * MB), USER)
    try:
        assert started["upload_id"]
    finally:
        inputs._cleanup_upload(started["upload_id"])


@pytest.mark.parametrize("suffix", [".xlsx", ".xlsb", ".csv"])
def test_a_file_above_500_mb_is_refused(ctx, suffix):
    with pytest.raises(HTTPException) as refused:
        inputs.chunked_init(ctx, inputs.ChunkedUploadInit(filename=f"entries_od{suffix}", total_size=500 * MB + 1), USER)
    assert refused.value.status_code == 422
    assert "500" in refused.value.detail


def test_a_converted_xlsb_may_exceed_its_upload_size():
    # A 500 MB .xlsb unpacks to a larger CSV: the cap on the converted file must not undo the upload limit.
    assert inputs.MAX_CONVERTED_CSV_MB > inputs.MAX_UPLOAD_MB_XLSB
