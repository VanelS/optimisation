"""NŒUD 1 — ingestion. Lit une ou plusieurs sources et pose l'identité technique."""
from app.main_pipeline_control.step1_data_ingestion.sources import (
    DatabaseDataSource,
    ExcelDataSource,
    SourceUnavailableError,
    StructureChangedError,
    read_source,
)
__all__ = [
    "DatabaseDataSource",
    "ExcelDataSource",
    "SourceUnavailableError",
    "StructureChangedError",
    "read_source",
]
