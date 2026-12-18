"""500 MB for every file the user brings: workbooks of the sources module and mapping corrections too."""

from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services import mapping_correction

MB = 1024 * 1024


def test_the_workbook_route_accepts_500_mb():
    assert Settings().upload_max_bytes == 500 * MB


def test_a_mapping_correction_accepts_500_mb_in_both_formats():
    assert mapping_correction.MAX_MAPPING_BYTES == {".xlsx": 500 * MB, ".csv": 500 * MB}


def test_a_mapping_over_the_limit_is_still_refused(monkeypatch):
    monkeypatch.setattr(mapping_correction, "MAX_MAPPING_BYTES", {".xlsx": 10, ".csv": 10})
    source = SimpleNamespace(sheet=None, encoding="utf-8", separator=";")
    with pytest.raises(mapping_correction.MappingCorrectionError, match="trop volumineux"):
        mapping_correction.MappingDocument(b"x" * 11, ".csv", source)
