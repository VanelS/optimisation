"""Section setting: the 4 control families (summary, detail rows, KO reasons) and the overall row status."""

from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from app.api import executions
from app.main_pipeline_control.step2_data_transformation.transform.section_setting import (
    RULE_COLUMNS,
    STATUS_KO,
    STATUS_OK,
    STATUS_PENDING,
    compute_section_status,
)
from app.main_pipeline_control.step4_action.postprocess.section_setting_excel import (
    REASON_COLUMN,
    RESULT_COLUMN,
    SECTION_STATUS_COLUMN,
    build_section_setting_views,
    write_section_setting_excel,
)

SERVICE_KO = "Inconsistency on service: actual=CMF, expected=HP (HP - Section desactivated)"
FINANCING_KO = "Tick not coherent according the service assigned; Tick financing not coherent with financing synthesis (business empty)"


def _processed() -> pd.DataFrame:
    """Three sections: S1 all OK, S2 service KO + unit manager pending, S3 manager and financing KO."""
    rows = []
    for code in ("S1", "S2", "S3"):
        row = {
            "section_code": code,
            "section_label": f"Label {code}",
            "accounting_entity": "NX001",
            "area": "FR",
            "service_actual": "CMF",
            "service_expected": "CMF",
            "service_expected_comment": "Entity default: CMF",
            "comment_actual": "",
            "unit_mgr_actual": "DOE, John",
            "unit_mgr_expected": "(FDI Paris list)",
            "section_mgr_actual": "ROE, Jane",
            "section_mgr_expected": "(membre FDI listing)",
            "operational_responsibility": "Paris",
            "financing": False,
            "financing_business": "",
            "bu3": "Global Markets",
            "financing_tick_expected": pd.NA,
            "section_status": STATUS_OK,
        }
        for status_col, detail_col, ok_col, _ in RULE_COLUMNS:
            row[status_col], row[detail_col], row[ok_col] = STATUS_OK, "", True
        rows.append(row)
    df = pd.DataFrame(rows)

    def fail(code: str, rule: str, status: str, detail: str) -> None:
        mask = df["section_code"] == code
        df.loc[mask, f"ctrl_{rule}_status"] = status
        df.loc[mask, f"ctrl_{rule}_detail"] = detail
        df.loc[mask, f"ctrl_{rule}_ok"] = False

    fail("S2", "service", STATUS_KO, SERVICE_KO)
    df.loc[df["section_code"] == "S2", "service_expected"] = "HP"
    fail("S2", "unit_mgr", STATUS_PENDING, "Unit Manager not found in RPG FDI listing")
    fail("S3", "unit_mgr", STATUS_KO, "Unit Manager is out and must be replaced (statut=0)")
    fail("S3", "unit_mgr_authorized", STATUS_KO, "Unit Manager Paris not in authorized list: DOE, John")
    fail("S3", "financing", STATUS_KO, FINANCING_KO)
    df.loc[df["section_code"].isin(["S2", "S3"]), "section_status"] = STATUS_KO
    return df


@pytest.fixture
def families():
    views = build_section_setting_views(_processed())
    return {v.key: v for v in views if v.group == "families"}


def test_family_rows_also_carry_the_status_of_the_whole_section(families):
    # S3 passes the service control but fails others: both results are readable on its row (NXHMD75-3136).
    service = families["family_service"]
    row = service.df.set_index("Section").loc["S3"]
    assert (row[RESULT_COLUMN], row[SECTION_STATUS_COLUMN]) == (STATUS_OK, STATUS_KO)
    assert service.column_kinds[SECTION_STATUS_COLUMN] == "check"


def test_family_rows_of_an_old_run_have_no_section_status_column():
    views = build_section_setting_views(_processed().drop(columns="section_status"))
    assert all(SECTION_STATUS_COLUMN not in v.df.columns for v in views if v.group == "families")


def test_overall_status_priority_is_ko_then_pending_then_ok():
    assert compute_section_status([STATUS_OK, STATUS_PENDING, STATUS_KO]) == STATUS_KO
    assert compute_section_status([STATUS_OK, STATUS_PENDING]) == STATUS_PENDING
    assert compute_section_status([STATUS_OK, STATUS_OK]) == STATUS_OK


def test_four_families_come_first_with_one_row_per_section(families):
    views = build_section_setting_views(_processed())
    assert [v.key for v in views[:4]] == ["family_books", "family_service", "family_manager", "family_financing"]
    for view in families.values():
        assert list(view.df.columns[:2]) == [RESULT_COLUMN, "Section"]
        assert view.pinned_column == "Section"
        assert len(view.df) == 3


def test_a_failed_check_makes_the_family_ko_without_overwriting_the_other_checks(families):
    manager = families["family_manager"].df.set_index("Section")
    assert manager.loc["S1", RESULT_COLUMN] == STATUS_OK
    assert manager.loc["S2", RESULT_COLUMN] == STATUS_PENDING
    assert manager.loc["S3", RESULT_COLUMN] == STATUS_KO
    assert manager.loc["S3", "Unit Manager FDI"] == STATUS_KO
    assert manager.loc["S3", "Section Manager FDI"] == STATUS_OK
    assert manager.loc["S3", "Manager hierarchy coherency"] == STATUS_OK
    # The service failure of S2 stays in the service family.
    assert families["family_service"].df.set_index("Section").loc["S3", RESULT_COLUMN] == STATUS_OK


def test_ko_reason_names_the_actual_and_expected_values(families):
    service = families["family_service"].df.set_index("Section")
    assert service.loc["S2", REASON_COLUMN] == SERVICE_KO
    assert service.loc["S2", "Expected service"] == "HP"
    assert service.loc["S1", REASON_COLUMN] == ""
    manager = families["family_manager"].df.set_index("Section")
    assert manager.loc["S3", REASON_COLUMN] == (
        "Unit Manager FDI: Unit Manager is out and must be replaced (statut=0); "
        "Unit Manager authorized list: Unit Manager Paris not in authorized list: DOE, John"
    )


def test_summary_is_the_aggregation_of_the_detail_rows(families):
    for view in families.values():
        counts = view.df[RESULT_COLUMN].value_counts()
        assert view.summary["n_ok"] == counts.get(STATUS_OK, 0)
        assert view.summary["n_ko"] == counts.get(STATUS_KO, 0)
        assert view.summary["n_pending"] == counts.get(STATUS_PENDING, 0)
    assert families["family_manager"].summary == {
        "n_ok": 1,
        "n_ko": 1,
        "n_pending": 1,
        "reasons": [("Unit Manager Paris not in authorized list", 1), ("Unit Manager is out and must be replaced", 1)],
        "rules": [
            ("unit_mgr", "Unit Manager FDI", 1),
            ("section_mgr", "Section Manager FDI", 0),
            ("mgr_hierarchy", "Manager hierarchy coherency", 0),
            ("unit_mgr_authorized", "Unit Manager authorized list", 1),
        ],
    }
    assert families["family_financing"].summary["reasons"] == [
        ("Tick financing not coherent with financing synthesis", 1),
        ("Tick not coherent according the service assigned", 1),
    ]


def test_columns_are_typed_for_the_ui(families):
    kinds = families["family_service"].column_kinds
    assert kinds[RESULT_COLUMN] == "result"
    assert kinds["Section"] == "id"
    assert kinds["Service coherency"] == "check"
    assert kinds["Service"] == "source"
    assert kinds["Expected service"] == "computed"
    assert kinds[REASON_COLUMN] == "computed"


def test_excel_deliverable_keeps_its_sheets(tmp_path: Path):
    path = write_section_setting_excel(_processed(), tmp_path / "out.xlsx")
    assert load_workbook(path).sheetnames[0] == "Analysis Base"
    assert "Service Control" not in load_workbook(path).sheetnames
    assert "All columns" not in load_workbook(path).sheetnames


def test_renamed_columns_carry_their_former_technical_name(api):
    meta = api.section_setting_results_meta("run-1", ctx=None, scope=None)
    sources = {v.key: {c.name: c.source for c in v.columns} for g in meta.groups for v in g.views}
    service = sources["family_service"]
    assert (service["Section"], service["Expected service"]) == ("section_code", "service_expected")
    assert (service["Service coherency"], service[REASON_COLUMN]) == ("ctrl_service_status", "ctrl_service_detail")
    # Computed here, or built from several columns: no former name.
    assert service[RESULT_COLUMN] is None
    assert sources["family_manager"][REASON_COLUMN] is None
    # The same displayed name maps to a different column from one view to the next.
    assert sources["anomalies_unit_mgr"]["Check_FDI"] == "ctrl_unit_mgr_ok"
    assert sources["anomalies_sec_mgr"]["Check_FDI"] == "ctrl_section_mgr_ok"
    assert sources["analysis_base"]["Service_attendu"] == "service_expected"
    assert sources["reporting_service"]["Service"] == "service_actual"
    # A column absent from the run (old run) is filled by a fallback: it has no former name to show.
    assert sources["control_service"]["Check_Service_EntityRule"] is None


def test_every_processed_column_stays_reachable_under_its_technical_name(api):
    processed = _processed()
    meta = api.section_setting_results_meta("run-1", ctx=None, scope=None)
    view = next(v for g in meta.groups if g.key == "overview" for v in g.views if v.key == "all_columns")
    names = {c.name: c.source for c in view.columns}
    assert names.pop("Section") == "section_code"
    assert set(names) == set(processed.columns) - {"section_code"}
    assert set(names.values()) == {None}
    page = _page(api, "all_columns", filters='{"ctrl_financing_status": "KO"}')
    assert [(r["Section"], r["ctrl_financing_detail"]) for r in page.rows] == [("S3", FINANCING_KO)]


def test_control_service_shows_the_cs_columns_under_their_former_name():
    processed = _processed().assign(cs_check_service_entity=True)
    service = next(v for v in build_section_setting_views(processed) if v.key == "control_service")
    assert service.column_sources["Check_Service_EntityRule"] == "cs_check_service_entity"


def test_meta_exposes_families_and_a_conformity_that_reconciles(monkeypatch):
    views = build_section_setting_views(_processed())
    monkeypatch.setattr(executions, "_ss_validate_run", lambda ctx, run_id, scope=None: ({}, Path(".")))
    monkeypatch.setattr(executions, "_ss_build_views", lambda directory, found: views)

    meta = executions.section_setting_results_meta("run-1", ctx=None, scope=None)

    assert meta.default_view == "family_books"
    assert meta.groups[0].key == "families"
    assert [(f.key, f.view_key, f.total, f.n_ok, f.n_ko, f.n_pending) for f in meta.families] == [
        ("books", "family_books", 3, 3, 0, 0),
        ("service", "family_service", 3, 2, 1, 0),
        ("manager", "family_manager", 3, 1, 1, 1),
        ("financing", "family_financing", 3, 2, 1, 0),
    ]
    assert meta.families[1].reasons[0].label == "Inconsistency on service"
    # 1 section OK out of 3: the rate follows the overall status, not the service anomalies alone.
    assert (meta.kpi.n_ok, meta.kpi.n_ko, meta.kpi.conformity_pct) == (1, 2, 33.3)
    result_column = meta.groups[0].views[0].columns[0]
    assert (result_column.name, result_column.kind) == (RESULT_COLUMN, "result")


@pytest.fixture
def api(monkeypatch):
    views = build_section_setting_views(_processed())
    monkeypatch.setattr(executions, "_ss_validate_run", lambda ctx, run_id, scope=None: ({}, Path(".")))
    monkeypatch.setattr(executions, "_ss_build_views", lambda directory, found: views)
    monkeypatch.setattr(executions, "_ss_build_diagnostics", lambda directory: {})
    return executions


def _page(api, view: str, **params):
    defaults = {"limit": 50, "offset": 0, "search": None, "sort": None, "direction": None, "filters": None, "ko_rules": None}
    return api.section_setting_results_data("run-1", view, ctx=None, scope=None, **(defaults | params))


def test_meta_counts_the_ko_of_each_rule(api):
    manager = api.section_setting_results_meta("run-1", ctx=None, scope=None).families[2]
    assert [(r.rule_id, r.n_ko) for r in manager.rule_counts] == [
        ("unit_mgr", 1),
        ("section_mgr", 0),
        ("mgr_hierarchy", 0),
        ("unit_mgr_authorized", 1),
    ]


def test_failing_rule_filter_keeps_the_sections_where_one_of_the_rules_is_ko(api):
    assert [r["Section"] for r in _page(api, "family_manager", ko_rules="unit_mgr,mgr_hierarchy").rows] == ["S3"]
    # S2 is pending on that rule, not KO.
    assert _page(api, "family_manager", ko_rules="section_mgr").rows == []
    # An unknown rule is ignored, like an unknown filter column.
    assert _page(api, "family_manager", ko_rules="nope").total == 3


def test_failing_rule_filter_combines_with_the_other_filters(api):
    page = _page(api, "family_manager", ko_rules="unit_mgr", filters='{"Section": "S2"}')
    assert page.total == 0
    page = _page(api, "family_manager", ko_rules="unit_mgr", search="doe")
    assert [r["Section"] for r in page.rows] == ["S3"]


def test_exact_match_keeps_only_the_cells_equal_to_the_term(api):
    # Contains (default): "S" is in every section code.
    assert _page(api, "family_manager", filters='{"Section": "S"}').total == 3
    # Exact: the cell must be the term itself, whatever the case.
    assert _page(api, "family_manager", filters='{"Section": "S"}', exact=True).total == 0
    assert [r["Section"] for r in _page(api, "family_manager", filters='{"Section": "s2"}', exact=True).rows] == ["S2"]
    # Same for the global search: a cell equal to the term, in any column.
    assert _page(api, "family_manager", search="label s", exact=True).total == 0
    assert [r["Section"] for r in _page(api, "family_manager", search="label s3", exact=True).rows] == ["S3"]
    # The result filter of the page is an exact value already: it still works.
    assert [r["Section"] for r in _page(api, "family_manager", filters='{"Global result": "KO"}', exact=True).rows] == ["S3"]


def test_export_returns_the_filtered_rows_as_csv(api):
    import asyncio

    async def read(response) -> str:
        return b"".join([chunk async for chunk in response.body_iterator]).decode("utf-8-sig")

    params = {"search": None, "sort": None, "direction": None, "filters": None, "ko_rules": None, "keys": None}
    export = api.section_setting_results_export("run-1", "family_manager", ctx=None, scope=None, **(params | {"ko_rules": "unit_mgr"}))
    lines = asyncio.run(read(export)).strip().splitlines()
    assert lines[0].startswith("Global result;Section;")
    assert [line.split(";")[1] for line in lines[1:]] == ["S3"]

    picked = api.section_setting_results_export("run-1", "family_manager", ctx=None, scope=None, **(params | {"keys": "S1,S2"}))
    assert sorted(line.split(";")[1] for line in asyncio.run(read(picked)).strip().splitlines()[1:]) == ["S1", "S2"]
