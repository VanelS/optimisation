"""Vue « Catégorisation » de la table des lignes : les filtres par colonne de l'explorateur (OD).

La liste des lignes traitées et la sélection « toutes les lignes filtrées » (lot par filtre) acceptent, en plus de
l'ancien ``{colonne: texte}``, la liste de filtres de l'explorateur : valeurs (``in`` / ``not_in``), ``contains``,
plage (``between``, nombres et dates, dates Excel comprises), ``empty`` / ``not_empty``. Mêmes règles et même SQL que
l'explorateur, sur le même parquet jugé.
"""

from pathlib import Path

import pandas as pd
import pyarrow as pa
import pytest
from pydantic import ValidationError

from app import config_control as cc
from app.api.categorization_evaluation_models import EvaluationFilters
from app.domain.audit_queries import AuditQueryInputError
from app.services import categorization_evaluation_processed_rows as processed_rows
from app.services import rows_explorer


@pytest.fixture
def processed(tmp_path: Path) -> Path:
    rows_explorer.clear_cache()
    frame = pd.DataFrame(
        {
            cc.COL_IDENTITY_KEY: [f"K{index}" for index in range(6)],
            cc.COL_CONTROL_STATUS: ["ok", "ko", "ok", "ko", "ok", "ok"],
            cc.COL_CONTROL_RULE: [None, "submacro_missing", None, "submacro_missing", None, None],
            "Entity": ["PA01", "NX02", "PA03", "NX02", "", None],
            "Amount BaseCcy M€": [1.5, -2.0, 10.0, 0.0, 25.5, None],
            # Dates Excel (numéro de série) : 46296 = 2026-10-01.
            "Accounting_Date": [46296, 46300, 46310, 46320, 46330, 46296],
            "Accounting_Entry_Comment": ["Frais de courtage", "Ajustement", "frais bancaires", None, "Écart", "x"],
        }
    )
    path = tmp_path / "run_processed_20261218_100000.parquet"
    frame.to_parquet(path)
    return path


def _keys(processed: Path, column_filters) -> list[str]:
    keys = [f"K{index}" for index in range(6)]
    links = pa.table({"identity_key": keys, "row_uid": [f"u{index}" for index in range(6)]})
    population = pa.table(
        {"row_uid": [f"u{index}" for index in range(6)], "version": [0] * 6, "status": ["new"] * 6, "categories_modified": [False] * 6},
        schema=processed_rows.POPULATION_SCHEMA,
    )
    filters = processed_rows.normalize_column_filters(column_filters)
    _, total, names, fetched = processed_rows.join_processed(
        processed, links, population, inner=False, projection=(cc.COL_IDENTITY_KEY,), column_filters=filters
    )
    found = [record[names.index(cc.COL_IDENTITY_KEY)] for record in fetched]
    assert total == len(found)
    return found


@pytest.mark.parametrize(
    ("column_filters", "expected"),
    [
        pytest.param([{"column": "Entity", "op": "in", "values": ["PA01", "NX02"]}], ["K0", "K1", "K3"], id="values"),
        pytest.param([{"column": "Entity", "op": "in", "values": ["PA03", None]}], ["K2", "K4", "K5"], id="values-and-empty"),
        pytest.param([{"column": "Entity", "op": "not_in", "values": ["NX02"]}], ["K0", "K2", "K4", "K5"], id="excluded-values"),
        pytest.param([{"column": "Accounting_Entry_Comment", "op": "contains", "value": "FRAIS"}], ["K0", "K2"], id="contains"),
        pytest.param([{"column": "Amount BaseCcy M€", "op": "between", "min": 0, "max": 10}], ["K0", "K2", "K3"], id="number-range"),
        pytest.param(
            [{"column": "Accounting_Date", "op": "between", "min": "2026-10-05", "max": "2026-10-24"}], ["K1", "K2"], id="excel-date-range"
        ),
        pytest.param([{"column": "Entity", "op": "empty"}], ["K4", "K5"], id="empty"),
        pytest.param([{"column": "Accounting_Entry_Comment", "op": "not_empty"}], ["K0", "K1", "K2", "K4", "K5"], id="not-empty"),
        pytest.param(
            [
                {"column": "Entity", "op": "in", "values": ["NX02", "PA01"]},
                {"column": "Amount BaseCcy M€", "op": "between", "min": -5, "max": None},
                {"column": "Accounting_Entry_Comment", "op": "not_empty"},
            ],
            ["K0", "K1"],
            id="combined-with-and",
        ),
    ],
)
def test_the_explorer_filters_select_the_processed_rows(processed: Path, column_filters, expected):
    assert _keys(processed, column_filters) == expected


def test_the_former_text_filters_still_work(processed: Path):
    assert _keys(processed, {"Accounting_Entry_Comment": "frais"}) == ["K0", "K2"]
    assert _keys(processed, {}) == [f"K{index}" for index in range(6)]
    assert _keys(processed, []) == [f"K{index}" for index in range(6)]


@pytest.mark.parametrize(
    "column_filters",
    [
        pytest.param([{"column": "Inconnue", "op": "contains", "value": "x"}], id="unknown-column"),
        pytest.param([{"column": "disposition", "op": "in", "values": ["accepted"]}], id="judgement-column"),
        pytest.param([{"column": "Entity", "op": "matches", "value": "x"}], id="unknown-operator"),
        pytest.param([{"column": "Entity", "op": "between", "min": 1, "max": 2}], id="range-on-text"),
        pytest.param(["Entity"], id="not-an-object"),
        pytest.param([{"column": "Entity", "op": "empty"}] * 41, id="too-many"),
    ],
)
def test_a_wrong_filter_is_refused_as_an_input_error(processed: Path, column_filters):
    with pytest.raises(AuditQueryInputError):
        _keys(processed, column_filters)


def test_the_bulk_filters_accept_both_forms():
    listed = EvaluationFilters.model_validate(
        {"status": "new", "column_filters": [{"column": "Entity", "op": "in", "values": ["PA01", None]}]}
    )
    assert processed_rows.normalize_column_filters(listed.model_dump(exclude_none=True)["column_filters"]) == [
        {"column": "Entity", "op": "in", "values": ["PA01", None]}
    ]
    texts = EvaluationFilters.model_validate({"column_filters": {"Entity": "PA"}})
    assert processed_rows.normalize_column_filters(texts.column_filters) == {"Entity": "PA"}
    with pytest.raises(ValidationError):
        EvaluationFilters.model_validate({"column_filters": [{"column": "Entity", "op": "in", "values": ["PA01"], "extra": 1}]})
