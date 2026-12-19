"""Explorateur des lignes d'une exécution : catalogue des colonnes, filtres serveur, valeurs, export."""

import json

import pandas as pd
import pytest

from app import config_control as cc
from app.main_pipeline_control.step4_action.postprocess import rows_catalog as catalog
from app.services import rows_explorer as explorer


def _frame() -> pd.DataFrame:
    rows = []
    for index in range(30):
        ko = index % 3 == 0
        rows.append(
            {
                cc.COL_SOURCE_NAME: "synthese_od",
                cc.COL_SOURCE_SHEET: "OD",
                cc.COL_SOURCE_ROW: index + 2,
                cc.COL_IDENTITY_KEY: f"DOC{index:03d}|1",
                cc.COL_CONTROL_STATUS: "ko" if ko else "ok",
                cc.COL_CONTROL_RULE: "submacro_missing" if ko else None,
                cc.COL_CONTROL_DETAIL: "sous-macro absente" if ko else None,
                "Key": f"DOC{index:03d}|1",
                "Document_Nb": f"DOC{index:03d}",
                "Entity": ["PA01", "NX02", "PA03"][index % 3],
                "Amount BaseCcy M€": float(index) - 10.5,
                "Base_Ccy": "EUR",
                "PCI": f"60{index % 4}000",
                "Accounting_Event_Code": "RPRISA" if index % 2 else "ORDSOU",
                "Accounting_Entry_Comment": "Frais de courtage" if index % 5 == 0 else "Ajustement",
                "Accounting_Date": 46296 + index,
                "macro_category": "Fees" if index % 2 else "Valuation",
                "submacro_category": "Missing" if ko else "Brokerage",
                "categorization_source": "RULE",
                "rule_macro": "Fees",
                "Department_Letter": "A",
                "Department": "Finance",
                "Isin": None if index % 4 else "FR0000000001",
                "Is_Flag": index % 2 == 0,
            }
        )
    return pd.DataFrame(rows)


@pytest.fixture
def parquet(tmp_path):
    path = tmp_path / "run_processed_20261217_120000.parquet"
    _frame().to_parquet(path)
    explorer.clear_cache()
    return path


def _query(**kwargs) -> explorer.ExplorerQuery:
    return explorer.ExplorerQuery(**kwargs)


# --- catalogue -------------------------------------------------------------


def test_columns_come_in_business_order_control_first(parquet):
    columns = explorer.catalog_for(parquet)

    groups = [column.group for column in columns]
    assert groups == sorted(groups, key=catalog.GROUP_ORDER.index)
    assert [column.name for column in columns[:4]] == [cc.COL_CONTROL_STATUS, cc.COL_CONTROL_RULE, cc.COL_CONTROL_DETAIL, "disposition"]
    names = {column.name: column for column in columns}
    assert names["macro_category"].group == "categorization"
    assert names["Amount BaseCcy M€"].group == "entry" and names["Amount BaseCcy M€"].kind == "number"
    assert names["Department"].group == "context" and names["Department_Letter"].group == "departments"
    assert names["rule_macro"].group == "pipeline"
    assert names[cc.COL_SOURCE_ROW].group == "source"
    assert names["Isin"].group == "other"


def test_excel_serial_dates_are_read_as_dates(parquet):
    columns = {column.name: column for column in explorer.catalog_for(parquet)}

    assert columns["Accounting_Date"].kind == "date"

    page = explorer.page(parquet, {}, (), _query(columns=["Accounting_Date"]), limit=1, offset=0)
    assert page["rows"][0]["values"]["Accounting_Date"] == "2026-10-01"


def test_default_visible_groups_hide_traceability_departments_and_source(parquet):
    visible = {column.name for column in explorer.catalog_for(parquet) if column.default_visible}

    assert {"macro_category", "Key", "Isin", "Department"} <= visible
    assert not {"rule_macro", "Department_Letter", cc.COL_SOURCE_ROW} & visible


# --- page ------------------------------------------------------------------


def test_a_page_returns_requested_columns_with_judgement_fields(parquet):
    page = explorer.page(parquet, {}, ("Key",), _query(columns=["Entity", "PCI"]), limit=5, offset=0)

    assert page["total"] == 30 and page["total_all"] == 30
    row = page["rows"][0]
    assert set(row["values"]) == {"Entity", "PCI"}
    assert row["identity_key"] == "DOC000|1" and row["identity"] == {"Key": "DOC000|1"}
    assert row["control_status"] == "ko" and row["source"]["row"] == 2


def test_filters_combine_and_count_server_side(parquet):
    filters = [
        {"column": "Entity", "op": "in", "values": ["PA01", "PA03"]},
        {"column": "Amount BaseCcy M€", "op": "between", "min": 0},
        {"column": "Accounting_Entry_Comment", "op": "contains", "value": "courtage"},
    ]

    page = explorer.page(
        parquet, {}, (), _query(filters=explorer.parse_filters(json.dumps(filters), explorer.catalog_for(parquet))), limit=50, offset=0
    )

    keys = [row["identity_key"] for row in page["rows"]]
    assert keys == ["DOC015|1", "DOC020|1"]  # PA01 ou PA03, montant positif, commentaire « Frais de courtage »
    assert page["total"] == 2 and page["total_all"] == 30


def test_empty_and_date_range_filters(parquet):
    columns = explorer.catalog_for(parquet)
    empty = explorer.parse_filters(json.dumps([{"column": "Isin", "op": "empty"}]), columns)
    dates = explorer.parse_filters(
        json.dumps([{"column": "Accounting_Date", "op": "between", "min": "2026-10-03", "max": "2026-10-04"}]), columns
    )

    assert explorer.page(parquet, {}, (), _query(filters=empty), limit=50, offset=0)["total"] == 22
    assert [row["identity_key"] for row in explorer.page(parquet, {}, (), _query(filters=dates), limit=50, offset=0)["rows"]] == [
        "DOC002|1",
        "DOC003|1",
    ]


def test_status_rule_and_current_dispositions_filter_like_the_judgement_page(parquet):
    dispositions = {("DOC003|1", "submacro_missing"): {"judgment": "accepted", "author": "alice", "date": "2026-12-01"}}
    columns = explorer.catalog_for(parquet)
    unjudged = explorer.parse_filters(json.dumps([{"column": "disposition", "op": "in", "values": ["none"]}]), columns)

    ko = explorer.page(parquet, dispositions, (), _query(status="ko", rule_name="submacro_missing"), limit=50, offset=0)
    pending = explorer.page(parquet, dispositions, (), _query(status="ko", filters=unjudged), limit=50, offset=0)

    assert ko["total"] == 10
    assert next(row for row in ko["rows"] if row["identity_key"] == "DOC003|1")["disposition"]["judgment"] == "accepted"
    assert pending["total"] == 9 and "DOC003|1" not in [row["identity_key"] for row in pending["rows"]]


def test_sort_by_any_column_keeps_empty_values_last(parquet):
    ascending = explorer.page(parquet, {}, (), _query(sort="Isin", columns=["Isin"]), limit=30, offset=0)
    descending = explorer.page(parquet, {}, (), _query(sort="Amount BaseCcy M€", desc=True), limit=2, offset=0)

    assert ascending["rows"][0]["values"]["Isin"] == "FR0000000001" and ascending["rows"][-1]["values"]["Isin"] is None
    assert [row["identity_key"] for row in descending["rows"]] == ["DOC029|1", "DOC028|1"]


def test_paging_is_stable_in_source_order(parquet):
    first = explorer.page(parquet, {}, (), _query(), limit=10, offset=0)
    second = explorer.page(parquet, {}, (), _query(), limit=10, offset=10)

    assert [row["source"]["row"] for row in first["rows"] + second["rows"]] == list(range(2, 22))


# --- validation ------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "pas du json",
        json.dumps({"column": "Entity"}),
        json.dumps([{"column": "colonne_inconnue", "op": "in", "values": ["x"]}]),
        json.dumps([{"column": "Entity", "op": "drop table", "values": ["x"]}]),
        json.dumps([{"column": "Entity", "op": "in", "values": ["x"] * 1001}]),
        json.dumps([{"column": "Amount BaseCcy M€", "op": "between", "min": "beaucoup"}]),
    ],
)
def test_invalid_filters_are_refused(parquet, raw):
    with pytest.raises(explorer.ExplorerInputError):
        explorer.parse_filters(raw, explorer.catalog_for(parquet))


def test_an_unknown_sort_or_column_is_refused(parquet):
    with pytest.raises(explorer.ExplorerInputError):
        explorer.page(parquet, {}, (), _query(sort="colonne_inconnue"), limit=1, offset=0)
    with pytest.raises(explorer.ExplorerInputError):
        explorer.page(parquet, {}, (), _query(columns=["colonne_inconnue"]), limit=1, offset=0)


def test_quotes_in_values_and_column_names_are_data_not_sql(tmp_path):
    frame = _frame()
    frame['Nom "étrange"'] = ["a'b"] + ["c"] * 29
    path = tmp_path / "quotes.parquet"
    frame.to_parquet(path)
    explorer.clear_cache()
    filters = explorer.parse_filters(json.dumps([{"column": 'Nom "étrange"', "op": "in", "values": ["a'b"]}]), explorer.catalog_for(path))

    assert explorer.page(path, {}, (), _query(filters=filters), limit=5, offset=0)["total"] == 1


# --- valeurs d'une colonne -------------------------------------------------


def test_values_of_a_column_ignore_its_own_filter_but_keep_the_others(parquet):
    columns = explorer.catalog_for(parquet)
    filters = explorer.parse_filters(
        json.dumps([{"column": "Entity", "op": "in", "values": ["PA01"]}, {"column": "macro_category", "op": "in", "values": ["Fees"]}]),
        columns,
    )

    result = explorer.values(parquet, {}, _query(filters=filters), "Entity", search=None, limit=10)

    assert {item["value"]: item["count"] for item in result["values"]} == {"PA01": 5, "NX02": 5, "PA03": 5}
    assert result["empty"] == 0 and result["truncated"] is False


def test_values_can_be_searched_and_count_empties(parquet):
    result = explorer.values(parquet, {}, _query(), "Isin", search="fr00", limit=10)
    disposition = explorer.values(parquet, {}, _query(status="ko"), "disposition", search=None, limit=10)

    assert result["values"] == [{"value": "FR0000000001", "count": 8}] and result["empty"] == 22
    assert disposition["values"] == [{"value": "none", "count": 10}]


# --- export ----------------------------------------------------------------


def test_export_writes_the_filtered_rows_with_a_bom_and_semicolons(parquet, tmp_path):
    columns = explorer.catalog_for(parquet)
    filters = explorer.parse_filters(json.dumps([{"column": "Entity", "op": "in", "values": ["NX02"]}]), columns)
    target = tmp_path / "export.csv"

    count = explorer.export_csv(parquet, {}, _query(status="ok", filters=filters, columns=["Key", "Entity", "Accounting_Date"]), target)

    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    lines = raw.decode("utf-8-sig").strip().splitlines()
    assert lines[0] == "control_status;control_rule;control_detail;disposition;Key;Entity;Accounting_Date"
    assert count == 10 and len(lines) == 11
    assert lines[1].split(";")[4:] == ["DOC001|1", "NX02", "2026-10-02"]


# --- routes ----------------------------------------------------------------


@pytest.fixture
def client(parquet, monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import deps, executions
    from app.core.scope import Scope
    from app.services.auth.security import get_current_user

    found = {"run_id": "RUN", "control_id": "manual_entries_categorization", "control_version": "v001"}
    events = []
    version = SimpleNamespace(params=SimpleNamespace(process_control=SimpleNamespace(identity_columns=["Key"])))
    monkeypatch.setattr(executions, "_run_context", lambda ctx, run_id, scope=None, phase=None: (found, parquet.parent))
    monkeypatch.setattr(executions, "_processed_parquet", lambda directory: parquet)
    monkeypatch.setattr(executions.control_store, "read_control", lambda root, reference: version)
    monkeypatch.setattr(executions, "_current_dispositions", lambda ctx, control_id: {})
    monkeypatch.setattr(executions, "get_connection", lambda path: SimpleNamespace(commit=lambda: None))
    monkeypatch.setattr(executions, "append_event", lambda conn, **event: events.append(event))
    app = FastAPI()
    app.include_router(executions.router)
    app.state.context = SimpleNamespace(db_path="db", controls_root="controls")
    app.dependency_overrides[get_current_user] = lambda: {"sub": "alice", "role": "manager"}
    app.dependency_overrides[executions.get_scope] = lambda: Scope(all=True, user_sub="alice", user_name="Alice")
    app.dependency_overrides[deps.context] = lambda: app.state.context
    test_client = TestClient(app)
    test_client.events = events
    return test_client


def test_route_returns_a_filtered_page_with_its_catalog(client):
    filters = json.dumps([{"column": "Entity", "op": "in", "values": ["PA01"]}])

    response = client.get("/api/executions/RUN/rows-explorer", params={"filters": filters, "columns": json.dumps(["Entity"]), "limit": 3})

    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["total_all"], len(body["rows"])) == (10, 30, 3)
    assert body["selected"] == ["Entity"] and body["rows"][0]["values"] == {"Entity": "PA01"}
    assert body["columns"][0] == {"name": "control_status", "group": "control", "kind": "status", "default_visible": True}


def test_route_refuses_an_invalid_filter_with_422(client):
    response = client.get("/api/executions/RUN/rows-explorer", params={"filters": json.dumps([{"column": "x", "op": "in", "values": [1]}])})

    assert response.status_code == 422 and "colonne inconnue" in response.json()["detail"]


def test_route_lists_values_of_a_column(client):
    response = client.get("/api/executions/RUN/rows-explorer/values", params={"column": "Entity", "status": "ko"})

    assert response.status_code == 200
    assert response.json() == {"column": "Entity", "values": [{"value": "PA01", "count": 10}], "empty": 0, "truncated": False}


def test_route_exports_the_filtered_rows_and_records_it(client):
    response = client.get("/api/executions/RUN/rows-explorer/export", params={"status": "ko", "columns": json.dumps(["Key"])})

    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert "manual_entries_categorization_RUN_lignes.csv" in response.headers["content-disposition"]
    assert len(response.content.decode("utf-8-sig").strip().splitlines()) == 11
    assert client.events[0]["action_type"] == "rows_exported" and client.events[0]["metadata"]["rows"] == 10


# --- vides dans une liste, lignes à juger, jugement du lot ------------------


def test_a_value_list_can_include_empty_cells(parquet):
    columns = explorer.catalog_for(parquet)
    with_empties = explorer.parse_filters(json.dumps([{"column": "Isin", "op": "in", "values": [None, "FR0000000001"]}]), columns)
    only_empties = explorer.parse_filters(json.dumps([{"column": "Isin", "op": "in", "values": [None]}]), columns)
    neither = explorer.parse_filters(json.dumps([{"column": "Isin", "op": "not_in", "values": [None]}]), columns)

    assert explorer.page(parquet, {}, (), _query(filters=with_empties), limit=1, offset=0)["total"] == 30
    assert explorer.page(parquet, {}, (), _query(filters=only_empties), limit=1, offset=0)["total"] == 22
    assert explorer.page(parquet, {}, (), _query(filters=neither), limit=1, offset=0)["total"] == 8


def test_judgeable_rows_are_unjudged_non_ok_rows_with_a_rule(parquet):
    dispositions = {("DOC003|1", "submacro_missing"): {"judgment": "accepted", "author": "alice", "date": "2026-12-01"}}
    columns = explorer.catalog_for(parquet)
    pa = explorer.parse_filters(json.dumps([{"column": "Entity", "op": "in", "values": ["PA01"]}]), columns)

    counted = explorer.page(parquet, dispositions, (), _query(judgeable=True), limit=1, offset=0)
    keys = explorer.judgeable_keys(parquet, dispositions, _query(filters=pa))

    assert counted["total"] == 9
    assert keys == [(f"DOC{index:03d}|1", "submacro_missing") for index in range(0, 30, 3) if index != 3]


def test_route_judges_every_filtered_row_in_one_batch(client, parquet, monkeypatch):
    from app.api import executions

    created = []
    refreshed = []

    class Occurrences:
        def __init__(self, *args):
            pass

        def get_occurrence(self, occurrence_id):
            return {"period_key": "2026-12"}

        def compute_disposition_validity(self, control_id, period_key):
            return ("2026-12", None)

        def refresh(self, occurrence_id):
            refreshed.append(occurrence_id)

    def create_dispositions(path, items):
        created.extend(items)
        return len(items) - 1, 1

    monkeypatch.setattr(executions, "_occurrence_service", lambda ctx: Occurrences())
    monkeypatch.setattr(executions.repository, "create_dispositions", create_dispositions)
    found = {"run_id": "RUN", "control_id": "manual_entries_categorization", "control_version": "v001", "occurrence_id": 7}
    monkeypatch.setattr(executions, "_run_context", lambda ctx, run_id, scope=None, phase=None: (found, parquet.parent))
    body = {
        "filters": [{"column": "Entity", "op": "in", "values": ["PA01"]}],
        "judgment": "accepted",
        "reason": "Écritures de courtage validées",
        "author": "Alice Martin",
        "reason_category": "authorised_exception",
        "expected_count": 10,
    }

    response = client.post("/api/executions/RUN/rows-explorer/judge", json=body)

    assert response.status_code == 200 and response.json() == {"created": 9, "conflicts": 1}
    assert len(created) == 10 and {item.judgment for item in created} == {"accepted"}
    assert created[0].identity_key == "DOC000|1" and created[0].valid_from_period == "2026-12"
    assert refreshed == [7]
    event = client.events[-1]
    assert event["action_type"] == "dispositions_batch_created" and event["metadata"]["created"] == 9


def test_route_refuses_a_batch_that_changed_since_it_was_counted(client):
    body = {"status": "ko", "judgment": "rejected", "reason": "Anomalie", "author": "Alice Martin", "expected_count": 3}

    response = client.post("/api/executions/RUN/rows-explorer/judge", json=body)

    assert response.status_code == 409 and "10" in response.json()["detail"]


def test_a_batch_of_dispositions_is_written_at_once_and_never_overwrites(tmp_path):
    from app.core import repository

    def new(disposition_id: str, key: str) -> repository.NewDisposition:
        return repository.NewDisposition(
            disposition_id=disposition_id,
            control_id="manual_entries_categorization",
            identity_key=key,
            rule_name="submacro_missing",
            judgment="accepted",
            reason="Courtage validé",
            author="Alice Martin",
            control_version="v001",
            run_id="RUN",
            reason_category="authorised_exception",
        )

    db = tmp_path / "hermes.db"
    repository.create_disposition(db, new("d0", "DOC003|1"))

    assert repository.create_dispositions(db, [new("d1", "DOC000|1"), new("d2", "DOC003|1"), new("d3", "DOC006|1")]) == (2, 1)
    active = {row["identity_key"]: row["disposition_id"] for row in repository.list_dispositions(db, "manual_entries_categorization")}
    assert active == {"DOC000|1": "d1", "DOC003|1": "d0", "DOC006|1": "d3"}
