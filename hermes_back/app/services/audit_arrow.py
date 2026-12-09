"""Explicit Arrow contracts and bounded validation; all operations synchronous.

Call from a worker, not directly from an async endpoint. No pandas conversion
or filesystem access here. Source structs retain their declared Arrow types;
different source schemas must not be blindly unioned during later querying.
"""
import json
from collections.abc import Iterable, Iterator, Mapping
from datetime import date, datetime
from decimal import Decimal
from itertools import islice
from typing import Any
import pyarrow as pa
from pydantic import ValidationError
from app.domain.audit_contracts import (
    AIEvaluationRecord,
    AuditRecord,
    EvaluationRecord,
    ExecutionRecord,
    HistoryEvaluationRecord,
    LineageRecord,
    MLEvaluationRecord,
    ResultRecord,
    RuleEvaluationRecord,
    SourceLineRecord,
)
SCHEMA_VERSION = 1
MAX_BATCH_ROWS = 16_000
TEXT = pa.string()
INTEGER = pa.int64()
UTC_TIMESTAMP = pa.timestamp("us", tz="UTC")
TEXT_LIST = pa.list_(pa.field("element", TEXT, nullable=False))
class AuditContractError(ValueError):
    """A batch cannot be stored safely; messages never contain source values."""
def _schema(table: str, fields: list[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    return pa.schema(
        [pa.field("schema_version", INTEGER, nullable=False), pa.field("execution_id", TEXT, nullable=False)]
        + [pa.field(name, kind, nullable=nullable) for name, kind, nullable in fields],
        metadata={b"audit_table": table.encode(), b"schema_version": b"1"},
    )
MODELS: Mapping[str, type[AuditRecord]] = {
    "execution": ExecutionRecord,
    "ligne_donnee": SourceLineRecord,
    "evaluation": EvaluationRecord,
    "evaluation_regle": RuleEvaluationRecord,
    "evaluation_historique": HistoryEvaluationRecord,
    "evaluation_ia": AIEvaluationRecord,
    "evaluation_ml": MLEvaluationRecord,
    "resultat": ResultRecord,
    "lignage": LineageRecord,
}
SCHEMAS: Mapping[str, pa.Schema] = {
    "execution": _schema(
        "execution",
        [
            ("controle_id", TEXT, False),
            ("definition_version", TEXT, False),
            ("definition_empreinte", TEXT, False),
            ("regles_empreinte", TEXT, True),
            ("code_version", TEXT, True),
            ("capture_id", TEXT, False),
            ("demarree_le", UTC_TIMESTAMP, False),
            ("terminee_le", UTC_TIMESTAMP, True),
            ("statut", TEXT, False),
            ("audit_statut", TEXT, False),
            ("remplace_execution_id", TEXT, True),
            ("generation_id", TEXT, False),
            ("entree_empreinte", TEXT, True),
            ("entrees_empreinte", TEXT, False),
            ("manifeste_entree_ref", TEXT, False),
            ("strategies_ref", TEXT, False),
        ],
    ),
    "ligne_donnee": _schema(
        "ligne_donnee",
        [
            ("row_uid", TEXT, False),
            ("source", TEXT, False),
            ("role", TEXT, False),
            ("fichier_capture_ref", TEXT, False),
            ("feuille_reelle", TEXT, True),
            ("ordinal_enregistrement", INTEGER, False),
            ("ligne_physique", INTEGER, True),
            ("type_coordonnee", TEXT, False),
            ("cle_metier_version", TEXT, True),
            ("cle_metier_composants_json", TEXT, True),
            ("cle_metier_hash", TEXT, True),
            ("cle_metier_disponible", pa.bool_(), False),
            ("cle_metier_ambigue", pa.bool_(), False),
            ("admission", TEXT, False),
            ("motif_exclusion", TEXT, True),
            ("filtre_ref", TEXT, True),
            ("valeurs_schema_version", TEXT, False),
        ],
    ),
    "evaluation": _schema(
        "evaluation",
        [
            ("evaluation_id", TEXT, False),
            ("row_uid", TEXT, False),
            ("etape_id", TEXT, False),
            ("etape_rang", INTEGER, False),
            ("etape_type", TEXT, False),
            ("strategie", TEXT, False),
            ("strategie_version", TEXT, False),
            ("rang", INTEGER, False),
            ("dimension", TEXT, False),
            ("statut", TEXT, False),
            ("champs_proposes", TEXT_LIST, False),
            ("champs_attribues", TEXT_LIST, False),
            ("macro_proposee", TEXT, True),
            ("sous_macro_proposee", TEXT, True),
            ("raison", TEXT, False),
            ("contexte_ref", TEXT, True),
        ],
    ),
    "evaluation_regle": _schema(
        "evaluation_regle",
        [
            ("evaluation_id", TEXT, False),
            ("regle_id", TEXT, False),
            ("regle_version", TEXT, False),
            ("regle_empreinte", TEXT, False),
            ("passe", TEXT, False),
            ("dimension", TEXT, False),
            ("condition_echouee", TEXT, True),
            ("condition_ref", TEXT, True),
            ("tests_executes_json", TEXT, False),
            ("valeurs_avant_json", TEXT, True),
            ("valeurs_apres_json", TEXT, True),
        ],
    ),
    "evaluation_historique": _schema(
        "evaluation_historique",
        [
            ("evaluation_id", TEXT, False),
            ("critere", TEXT, False),
            ("normalisation_version", TEXT, False),
            ("cle_rapprochement", TEXT, True),
            ("snapshot_ref", TEXT, True),
            ("snapshot_version", TEXT, True),
            ("snapshot_empreinte", TEXT, True),
            ("nombre_correspondances", INTEGER, False),
            ("ecritures_references", TEXT_LIST, False),
            ("resolution", TEXT, False),
            ("politique_selection", TEXT, False),
            ("preuve_retenue_ref", TEXT, True),
        ],
    ),
    "evaluation_ia": _schema(
        "evaluation_ia",
        [
            ("evaluation_id", TEXT, False),
            ("fournisseur", TEXT, False),
            ("modele", TEXT, False),
            ("modele_version", TEXT, True),
            ("prompt_version", TEXT, False),
            ("prompt_empreinte", TEXT, False),
            ("contexte_empreinte", TEXT, False),
            ("ressources_empreinte", TEXT, False),
            ("appel_passerelle_ref", TEXT, True),
            ("tentative", INTEGER, False),
            ("lot_ref", TEXT, False),
            ("seuil", pa.float64(), False),
            ("confiance", pa.float64(), True),
            ("explication_ref", TEXT, True),
            ("issue_technique", TEXT, False),
            ("proposition_assainie_json", TEXT, True),
            ("decision", TEXT, False),
        ],
    ),
    "evaluation_ml": _schema(
        "evaluation_ml",
        [
            ("evaluation_id", TEXT, False),
            ("modele_id", TEXT, False),
            ("modele_empreinte", TEXT, True),
            ("taxonomie_empreinte", TEXT, True),
            ("seuil", pa.float64(), False),
            ("confiance", pa.float64(), True),
            ("type_score", TEXT, False),
            ("candidats_json", TEXT, False),
            ("decision", TEXT, False),
        ],
    ),
    "resultat": _schema(
        "resultat",
        [
            ("row_uid", TEXT, False),
            ("macro_automatique", TEXT, True),
            ("sous_macro_automatique", TEXT, True),
            ("statut", TEXT, False),
            ("macro_evaluation_id", TEXT, True),
            ("sous_macro_evaluation_id", TEXT, True),
            ("macro_origine", TEXT, True),
            ("sous_macro_origine", TEXT, True),
            ("macro_etape_id", TEXT, True),
            ("sous_macro_etape_id", TEXT, True),
            ("confiance_ref", TEXT, True),
            ("explication_ref", TEXT, True),
            ("artifact_id", TEXT, True),
            ("result_uid", TEXT, True),
        ],
    ),
    "lignage": _schema(
        "lignage",
        [
            ("lien_id", TEXT, False),
            ("etape_id", TEXT, False),
            ("artifact_id", TEXT, False),
            ("result_uid", TEXT, False),
            ("row_uid_source", TEXT, False),
            ("row_uid_cible", TEXT, True),
            ("evaluation_id", TEXT, True),
            ("dimension", TEXT, True),
            ("nature", TEXT, False),
        ],
    ),
}
def record_batches(table: str, records: Iterable[Mapping[str, Any]], *, batch_rows: int = 4096) -> Iterator[pa.RecordBatch]:
    """Consume lazily, validate each row, retain only a bounded batch of dicts.

    Emits one explicit empty batch for an empty table. It does not validate
    cross-batch uniqueness or foreign keys. Batch row bounds do not bound bytes
    of a single financial row; publication must also enforce memory budgets.
    """
    if table not in MODELS:
        raise AuditContractError("unknown audit table")
    if type(batch_rows) is not int or not 1 <= batch_rows <= MAX_BATCH_ROWS:
        raise AuditContractError("invalid audit batch row bound")
    model = MODELS[table]
    schema = SCHEMAS[table]
    iterator = iter(records)
    emitted = False
    while raw := list(islice(iterator, batch_rows)):
        try:
            normalized = [model.model_validate(row).model_dump(mode="python") for row in raw]
            batch = pa.RecordBatch.from_pylist(normalized, schema=schema)
            batch.validate(full=True)
        except (ValidationError, pa.ArrowException, OverflowError) as error:
            raise AuditContractError(f"invalid {table} batch") from error
        yield batch
        emitted = True
    if not emitted:
        yield pa.RecordBatch.from_pylist([], schema=schema)
def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return {"decimal": str(value)}
    if isinstance(value, datetime | date):
        return {"iso8601": value.isoformat()}
    if isinstance(value, bytes):
        return {"hex": value.hex()}
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_value(item) for item in value]
    return value
def source_line_batch(metadata: pa.RecordBatch, originals: pa.RecordBatch, *, source_schema: pa.Schema) -> pa.RecordBatch:
    """Attach source-specific structs without type inference or amount casts.

    The original RecordBatch must already match the captured source schema.
    The common JSON view is typed by field, canonical, and never substitutes
    for the original struct. Nonfinite values are refused in the JSON view.
    """
    if not metadata.schema.equals(SCHEMAS["ligne_donnee"], check_metadata=True):
        raise AuditContractError("source metadata schema mismatch")
    if not originals.schema.equals(source_schema, check_metadata=True) or len(set(source_schema.names)) != len(source_schema.names):
        raise AuditContractError("original source schema mismatch or duplicate fields")
    if metadata.num_rows != originals.num_rows or metadata.num_rows > MAX_BATCH_ROWS:
        raise AuditContractError("source batch row bound or alignment mismatch")
    if len(source_schema) == 0:
        raise AuditContractError("original source schema requires at least one field")
    try:
        originals.validate(full=True)
        for field, column in zip(source_schema, originals.columns, strict=True):
            if not field.nullable and column.null_count:
                raise AuditContractError("null in required original source field")
        projections = [
            json.dumps(
                [{"name": field.name, "type": str(field.type), "value": _json_value(row[field.name])} for field in source_schema],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            for row in originals.to_pylist()
        ]
        values = pa.StructArray.from_arrays(originals.columns, fields=list(source_schema))
        schema = metadata.schema.append(pa.field("valeurs_originales", values.type, nullable=False)).append(
            pa.field("valeurs_originales_json", TEXT, nullable=False)
        )
        return pa.RecordBatch.from_arrays([*metadata.columns, values, pa.array(projections, type=TEXT)], schema=schema)
    except (pa.ArrowException, TypeError, ValueError) as error:
        raise AuditContractError("invalid original source batch") from error
