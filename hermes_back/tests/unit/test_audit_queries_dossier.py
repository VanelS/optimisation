"""Categorization dossier and row path over a published audit with compacted rule misses.

The publication is built by hand (parquet tables + JSON resources) and its verification is
stubbed: these tests cover the read side only (``app.services.audit_queries``).
"""

import json
import time
from dataclasses import asdict
from datetime import UTC, datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from app.domain.audit_queries import AuditQueryIntegrityError
from app.services import audit_queries
from app.services.audit_arrow import SCHEMAS
from app.services.audit_settings import AuditResourceLimits

LIMITS = AuditResourceLimits(
    batch_rows=1000,
    batch_bytes=10**7,
    resource_bytes=10**6,
    staging_bytes=10**8,
    duckdb_memory_bytes=256 * 2**20,
    duckdb_temp_bytes=64 * 2**20,
    duckdb_threads=1,
    query_timeout_seconds=10,
    page_rows=50,
    response_bytes=10**6,
    concurrent_runs=1,
)
RULE_DIGEST = "b" * 64


def _filled(table: str, values: dict) -> dict:
    defaults = {pa.string(): "", pa.int64(): 0, pa.bool_(): False, pa.float64(): 0.0}
    row = {"schema_version": 1, "execution_id": "R1"}
    for field in SCHEMAS[table]:
        if field.name in row or field.name in values:
            continue
        if field.nullable:
            row[field.name] = None
        elif pa.types.is_list(field.type):
            row[field.name] = []
        elif pa.types.is_timestamp(field.type):
            row[field.name] = datetime(2026, 1, 1, tzinfo=UTC)
        else:
            row[field.name] = defaults[field.type]
    return {**row, **values}


def _evaluation(evaluation_id: str, stage: str, rank: int, kind: str, step_rank: int) -> dict:
    return _filled(
        "evaluation",
        {
            "evaluation_id": evaluation_id,
            "row_uid": "u1",
            "etape_id": stage,
            "etape_rang": step_rank,
            "etape_type": kind,
            "rang": rank,
            "dimension": "macro",
            "statut": "proposee",
            "champs_proposes": ["macro"],
            "champs_attribues": ["macro"],
            "macro_proposee": "Frais",
        },
    )


@pytest.fixture
def publication(tmp_path, monkeypatch):
    tables = {
        "ligne_donnee": [_filled("ligne_donnee", {"row_uid": "u1", "source": "ecritures", "role": "ecriture"})],
        "evaluation": [_evaluation("e_hit", "rules_pass1", 0, "regles", 1), _evaluation("e_ml", "ml", 0, "ml", 3)],
        "evaluation_regle": [_filled("evaluation_regle", {"evaluation_id": "e_hit", "regle_id": "R7", "tests_executes_json": "[]"})],
        "evaluation_ml": [_filled("evaluation_ml", {"evaluation_id": "e_ml"})],
        "resultat": [_filled("resultat", {"row_uid": "u1", "statut": "ok", "macro_evaluation_id": "e_hit"})],
    }
    files = []
    for table, rows in tables.items():
        path = tmp_path / "pub" / f"{table}.parquet"
        path.parent.mkdir(exist_ok=True)
        pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMAS[table]), path)
        files.append({"path": f"pub/{table}.parquet", "table": table})
    dictionary = {
        "schema_version": "audit-rule-miss-dictionary@1",
        "execution_id": "R1",
        "invocation_id": "I1",
        "stages": ["rules_pass1"],
        "rules": [
            {
                "rule_id": "R9",
                "regle_version": "v1",
                "regle_empreinte": RULE_DIGEST,
                "rule_ref": f"resources/{RULE_DIGEST}.bin",
                "columns": {"macro": ["compte"], "sous_macro": []},
            }
        ],
        "traces": [[{"kind": "condition", "index": 0, "matched": False}]],
    }
    boundary = {
        "sequence": 0,
        "stage": "rules_pass1",
        "before": {"macro": None, "sous_macro": None},
        "after": {"macro": "Frais", "sous_macro": None},
        "eligible": True,
        "executed": True,
        "entry_reason": "uncategorized",
        "outcome_reason": "no_residual_reason",
        "conflicts": {"macro": False, "sous_macro": False},
    }
    row_document = {
        "schema_version": "audit-row-stages@2",
        "execution_id": "R1",
        "invocation_id": "I1",
        "row_uid": "u1",
        "stages": [boundary],
        "rule_misses": {
            "version": "audit-rule-misses@1",
            "dictionary_ref": "resources/dictionary.json",
            "items": [[0, 5, 0, 0, 0]],
            "operands": {"0": {"compte": {"present": True, "value": "6061"}}},
        },
    }
    for name, document in (("dictionary.json", dictionary), ("row.json", row_document)):
        content = json.dumps(document).encode()
        (tmp_path / "pub" / name).write_bytes(content)
        files.append(
            {
                "path": f"pub/{name}",
                "size": len(content),
                "resource_ref": f"resources/{name}",
                "resource_version": document["schema_version"],
            }
        )
    manifest = {
        "execution_id": "R1",
        "audit_statut": "complet",
        "diagnostic": False,
        "resource_limits": asdict(LIMITS),
        "execution_snapshot": {"controle_id": "manual_entries_categorization"},
        "files": files,
    }
    monkeypatch.setattr(audit_queries, "read_publication_manifest", lambda root, reference: manifest)
    return tmp_path


def _ids(page: dict) -> list[str]:
    return [item["evaluation_id"] for item in page["items"]]


def test_dossier_rebuilds_compacted_rule_misses_and_stage_boundaries(publication):
    dossier = audit_queries.dossier_categorisation(
        publication, {"ref": "R1"}, "u1", invocation_id="I1", limit=50, deadline=time.monotonic() + 10
    )

    assert dossier["availability"] == "available"
    assert _ids(dossier["evaluations"]) == ["e_hit", "I1.rules_pass1.5", "e_ml"]
    proofs = {item["evaluation_id"]: item["preuve"] for item in dossier["evaluations"]["items"]}
    assert proofs["e_hit"]["regle_id"] == "R7"
    assert proofs["I1.rules_pass1.5"]["regle_id"] == "R9"
    assert proofs["e_ml"] is not None
    assert [stage["stage"] for stage in dossier["stages"]] == ["rules_pass1"]
    assert dossier["final_proofs"]["macro"]["evaluation_id"] == "e_hit"
    assert dossier["links"]["total"] == 0


def test_dossier_filters_boundaries_by_invocation_and_reports_unknown_rows(publication):
    other = audit_queries.dossier_categorisation(publication, {"ref": "R1"}, "u1", invocation_id="I2", limit=50)
    assert other["stages"] == [] and other["evaluations"]["total"] == 3

    missing = audit_queries.dossier_categorisation(publication, {"ref": "R1"}, "u404", limit=50)
    assert missing == {"availability": "unavailable", "reason": "occurrence_not_published"}

    assert audit_queries.dossier_categorisation(publication, None, "u1") == {
        "availability": "unavailable",
        "reason": "audit_not_published",
    }


def test_row_path_includes_rule_misses_and_ml_evaluations(publication):
    path = audit_queries.parcours_ligne(publication, {"ref": "R1"}, "u1", limit=50)

    assert _ids(path["evaluations"]) == ["e_hit", "I1.rules_pass1.5", "e_ml"]
    assert all(item["preuve"] is not None for item in path["evaluations"]["items"])


def test_reader_stamps_stage_boundaries_and_rejects_corrupt_misses(publication):
    with audit_queries._operation(publication, {"ref": "R1"}, None, False) as reader:
        [(ref, boundary)] = reader.row_stage_documents("resources/row.json")
        assert ref == "resources/row.json"
        assert (boundary["execution_id"], boundary["invocation_id"], boundary["row_uid"]) == ("R1", "I1", "u1")
        assert boundary["before"] == {"macro": None, "sous_macro": None}

    row = publication / "pub" / "row.json"
    document = json.loads(row.read_bytes())
    document["rule_misses"]["items"] = [[0, 5, 3, 0, 0]]  # unknown rule index
    row.write_bytes(json.dumps(document).encode())
    with pytest.raises(AuditQueryIntegrityError):
        audit_queries.dossier_categorisation(publication, {"ref": "R1"}, "u1", limit=50)


def test_chat_publication_verification_is_the_full_manifest_check():
    from app.services.audit_publication import read_publication_manifest

    assert audit_queries.verified_publication_manifest is read_publication_manifest
