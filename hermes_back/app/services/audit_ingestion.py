"""Bind run provenance to read observations, emitting bounded Arrow batches.

Use in the existing synchronous pipeline workers. This adapter owns no database,
files, global registry or retained row population. The sink must persist each
batch before returning; it must not collect all observations in memory.
"""
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
import pyarrow as pa
from app.domain.audit_identity import (
    BusinessKeyDeclaration,
    PeriodDeclaration,
    build_business_key,
    occurrence_uid,
    resolve_business_identity,
)
from app.main_pipeline_control.step1_data_ingestion.observation import ReadObservation, ReadObserver
from app.services.audit_arrow import MAX_BATCH_ROWS, AuditContractError, record_batches, source_line_batch
@dataclass(frozen=True)
class SourceAuditContext:
    """Captured source contract; schema order and types are authoritative.

    Business key columns refer to the original reader column names, before
    aliases. An absent declared column makes identity unavailable, never guessed.
    Duplicate keys are resolved at publication, not with a process-local set.
    """
    execution_id: str
    capture_id: str
    source_name: str
    role: Literal["ecriture", "contexte"]
    captured_file_ref: str
    source_schema_version: str
    source_schema: pa.Schema
    business_key: BusinessKeyDeclaration | None = None
    business_period: str | None = None
    period: PeriodDeclaration | None = None
    def __post_init__(self) -> None:
        if self.period is not None and self.business_period is not None:
            raise AuditContractError("row period and explicitly declared legacy business_period are mutually exclusive")
def _line_metadata(context: SourceAuditContext, observation: ReadObservation, position: int, values: dict[str, Any]) -> dict[str, Any]:
    ordinal = observation.ordinal_start + position
    disposition = observation.dispositions[position]
    admission = {
        "retenue": "observee" if context.role == "ecriture" else "contexte",
        "exclue": "exclue",
        "hors_perimetre": "hors_perimetre",
        "non_resolue": "observee",
    }[disposition]
    key = None
    if context.business_key is not None:
        key = (
            resolve_business_identity(values, context.business_key, context.period)
            if context.period is not None
            else build_business_key(values, context.business_key, business_period=context.business_period)
        )
    return {
        "execution_id": context.execution_id,
        "row_uid": occurrence_uid(
            capture_id=context.capture_id, source_name=context.source_name, actual_sheet=observation.actual_sheet, record_ordinal=ordinal
        ),
        "source": context.source_name,
        "role": context.role,
        "fichier_capture_ref": context.captured_file_ref,
        "feuille_reelle": observation.actual_sheet,
        "ordinal_enregistrement": ordinal,
        "ligne_physique": observation.physical_rows[position] if observation.physical_rows is not None else None,
        "type_coordonnee": observation.coordinate_type,
        "cle_metier_version": key.version if key else None,
        "cle_metier_composants_json": key.components_json if key else None,
        "cle_metier_hash": key.sha256 if key else None,
        "cle_metier_disponible": key is not None and key.sha256 is not None,
        "admission": admission,
        "motif_exclusion": observation.exclusion_reason if disposition == "exclue" else None,
        "filtre_ref": observation.filter_ref if disposition == "exclue" else None,
        "valeurs_schema_version": context.source_schema_version,
    }
def observation_batch(context: SourceAuditContext, observation: ReadObservation) -> pa.RecordBatch:
    """Validate and convert one read batch without changing the source DataFrame.

    Numeric source columns may not silently become different numeric types.
    Decimal values must already satisfy the declared schema. pandas nulls are
    normalized by Arrow before business-key construction. No decisions are
    inferred from a retained read: later business filters may still exclude it.
    """
    count = len(observation.data)
    if count > MAX_BATCH_ROWS or len(observation.dispositions) != count:
        raise AuditContractError("invalid observation row bound or dispositions")
    if type(observation.ordinal_start) is not int or observation.ordinal_start < 1:
        raise AuditContractError("invalid observation ordinal")
    if observation.physical_rows is not None and len(observation.physical_rows) != count:
        raise AuditContractError("invalid observation physical coordinates")
    if list(observation.data.columns) != context.source_schema.names:
        raise AuditContractError("observation columns disagree with captured schema")
    try:
        inferred = pa.Table.from_pandas(observation.data, preserve_index=False)
        for declared, actual in zip(context.source_schema, inferred.schema, strict=True):
            if pa.types.is_floating(actual.type) and not pa.types.is_floating(declared.type):
                raise AuditContractError("source float cannot be silently converted")
            if pa.types.is_integer(actual.type) and pa.types.is_floating(declared.type):
                raise AuditContractError("source integer cannot be silently converted to float")
        originals = pa.Table.from_pandas(observation.data, schema=context.source_schema, preserve_index=False, safe=True)
        original_batch = pa.RecordBatch.from_arrays([column.combine_chunks() for column in originals.columns], schema=context.source_schema)
    except (pa.ArrowException, TypeError, ValueError):
        # Arrow exception messages can contain original financial values.
        raise AuditContractError("observation values disagree with captured schema") from None
    rows = original_batch.to_pylist()
    metadata = next(
        record_batches(
            "ligne_donnee",
            (_line_metadata(context, observation, position, row) for position, row in enumerate(rows)),
            batch_rows=MAX_BATCH_ROWS,
        )
    )
    return source_line_batch(metadata, original_batch, source_schema=context.source_schema)
def source_observer(context: SourceAuditContext, sink: Callable[[pa.RecordBatch], None]) -> ReadObserver:
    """Bind one source to a synchronous sink; collector failures abort the read."""
    def collect(observation: ReadObservation) -> None:
        sink(observation_batch(context, observation))
    return collect
