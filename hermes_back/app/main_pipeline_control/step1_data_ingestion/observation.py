"""Synchronous, run-local read observations, separate from legacy DataFrames.

The consumer binds source/capture identity and assigns row_uid from the ordinal.
Rows outside a declared block were read for boundary verification, not excluded
financial writings. No admission is asserted when boundary validation fails.
"""
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal
import pandas as pd
ReadDisposition = Literal["retenue", "exclue", "hors_perimetre", "non_resolue"]
CoordinateType = Literal["excel", "enregistrement_csv", "enregistrement_dset", "enregistrement_parquet"]
OBSERVATION_BATCH_ROWS = 4096
@dataclass(frozen=True)
class ReadObservation:
    """Owned bounded snapshot; consumers must not retain an unbounded history.

    ordinal_start is 1-based within the actual read, including exclusions and
    boundary probes. physical_rows is absent for record-based file formats.
    The reading contract remains in the capture; filter_ref identifies its rule.
    """
    data: pd.DataFrame
    actual_sheet: str | None
    coordinate_type: CoordinateType
    ordinal_start: int
    physical_rows: tuple[int, ...] | None
    dispositions: tuple[ReadDisposition, ...]
    exclusion_reason: str | None = None
    filter_ref: str | None = None
ReadObserver = Callable[[ReadObservation], None]
def observe_read(
    observer: ReadObserver,
    data: pd.DataFrame,
    *,
    actual_sheet: str | None,
    coordinate_type: CoordinateType,
    physical_rows: Sequence[int] | None = None,
    dispositions: Sequence[ReadDisposition] | None = None,
    exclusion_reason: str | None = None,
    filter_ref: str | None = None,
) -> None:
    """Emit copied batches before legacy mutation; consumer failures propagate.

    Empty reads emit an explicit empty observation. This bounds the additional
    copy by rows, not bytes, and does not make pandas ingestion streaming.
    """
    if physical_rows is not None and len(physical_rows) != len(data):
        raise ValueError("read observation coordinate alignment mismatch")
    if dispositions is not None and len(dispositions) != len(data):
        raise ValueError("read observation admission alignment mismatch")
    for start in range(0, max(len(data), 1), OBSERVATION_BATCH_ROWS):
        end = min(start + OBSERVATION_BATCH_ROWS, len(data))
        batch_dispositions: tuple[ReadDisposition, ...] = (
            tuple(dispositions[start:end]) if dispositions is not None else tuple("retenue" for _ in range(end - start))
        )
        observer(
            ReadObservation(
                data=data.iloc[start:end].copy(deep=True),
                actual_sheet=actual_sheet,
                coordinate_type=coordinate_type,
                ordinal_start=start + 1,
                physical_rows=tuple(physical_rows[start:end]) if physical_rows is not None else None,
                dispositions=batch_dispositions,
                exclusion_reason=exclusion_reason,
                filter_ref=filter_ref,
            )
        )
