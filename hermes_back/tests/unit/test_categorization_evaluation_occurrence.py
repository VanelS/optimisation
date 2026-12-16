"""Évaluation d'une écriture retrouvée par sa position dans le fichier source (utilisée par le chatbot)."""

from contextlib import contextmanager

import duckdb
import pytest

from app.services import categorization_evaluation_source as source
from app.services import categorization_evaluations as evaluations

REFERENCE = {"schema_version": "run-outputs@1", "execution_id": "RUN"}


@pytest.fixture
def reader(monkeypatch):
    reader = source.RunOutputsReader(REFERENCE)
    reader.connection = duckdb.connect(":memory:")
    reader.execute(
        """CREATE TABLE ligne_donnee AS SELECT * FROM (VALUES
            ('u1','ecriture','admise','synthese_od','OD',1,2,NULL,'jope','Jeanne Operatrice'),
            ('u2','ecriture','admise','synthese_od','OD',2,3,NULL,'jope','Jeanne Operatrice'),
            ('u3','ecriture','admise','synthese_od','Autre',1,2,NULL,NULL,NULL)
        ) t(row_uid,role,admission,source,feuille_reelle,ordinal_enregistrement,ligne_physique,cle_metier_hash,operator_id,operator_name)"""
    )
    reader.execute(
        """CREATE TABLE resultat AS SELECT * FROM (VALUES
            ('u1','Fees','Brokerage','RULE','RULE'),
            ('u2','Valuation','MtM','AI','AI'),
            ('u3','Fees','Custody','Q1','Q1')
        ) t(row_uid,macro_automatique,sous_macro_automatique,macro_origine,sous_macro_origine)"""
    )
    states = [
        {
            "row_uid": "u2",
            "run_id": "RUN",
            "publication": REFERENCE,
            "initial_macro": "Valuation",
            "initial_submacro": "MtM",
            "business_macro": "Valuation",
            "business_submacro": "Reserve",
            "status": "to_follow",
            "version": 1,
            "author": "alice",
        }
    ]

    @contextmanager
    def operation(root, reference, run_id, found=None):
        yield reader

    monkeypatch.setattr(evaluations, "_operation", operation)
    monkeypatch.setattr(evaluations.store, "list_evaluations", lambda db, run_id: states)
    return reader


def _find(sheet, ordinal):
    return evaluations.find_occurrence(
        "db", "root", REFERENCE, "RUN", source_name="synthese_od", source_sheet=sheet, record_ordinal=ordinal, found={}
    )


def test_the_occurrence_at_a_source_position_carries_its_evaluation(reader):
    row = _find("OD", 2)

    assert row["row_uid"] == "u2"
    assert (row["status"], row["business_submacro"], row["effective_submacro"]) == ("to_follow", "Reserve", "Reserve")
    assert row["categories_modified"] is True
    assert row["macro_origin"] == "AI"


def test_an_occurrence_without_evaluation_is_new_with_its_automatic_categories(reader):
    row = _find("OD", 1)

    assert (row["row_uid"], row["status"], row["effective_macro"], row["effective_submacro"]) == ("u1", "new", "Fees", "Brokerage")


def test_the_sheet_distinguishes_two_records_with_the_same_ordinal(reader):
    assert _find("Autre", 1)["row_uid"] == "u3"


def test_an_unknown_position_returns_nothing(reader):
    assert _find("OD", 99) is None
