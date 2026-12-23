"""Rapport des filtres de périmètre (ticket NXHMD75-3185).

Un filtre retire une écriture du périmètre ; une règle lui donne une catégorie. Le rapport compte les écritures
retirées filtre par filtre, dans un ordre fixe, chaque écriture étant comptée au premier filtre qui l'écarte : le
volume de départ moins les écritures retirées donne le volume final.
"""

import json

import pandas as pd
from od_origins_support import ACCOUNTS, ENTRIES, PERIMETERS, frame, sources

from app.main_pipeline_control.step2_data_transformation.transform import filter_report, od_data_generation
from app.main_pipeline_control.step2_data_transformation.transform import manual_entries_categorization as M


def _balanced(report: dict) -> bool:
    return report["start"] - sum(step["removed"] for step in report["filters"]) == report["final"]


# ---- la cascade ----


def test_a_row_is_counted_at_the_first_filter_that_removes_it():
    index = pd.RangeIndex(5)
    first = pd.Series([True, True, False, False, False], index=index)
    second = pd.Series([False, True, True, False, False], index=index)

    report = filter_report.cascade(5, [("first", first), ("second", second)])

    assert report == {
        "start": 5,
        "filters": [{"key": "first", "removed": 2, "remaining": 3}, {"key": "second", "removed": 1, "remaining": 2}],
        "final": 2,
    }
    assert _balanced(report)


def test_a_cascade_without_filter_keeps_everything():
    assert filter_report.cascade(3, []) == {"start": 3, "filters": [], "final": 3}


def test_counts_alone_make_a_report():
    report = filter_report.from_counts(10, [("not_fdi", 3), ("blank_key", 1)])

    assert report["filters"] == [{"key": "not_fdi", "removed": 3, "remaining": 7}, {"key": "blank_key", "removed": 1, "remaining": 6}]
    assert report["final"] == 6 and _balanced(report)


# ---- l'enrichissement ----


def test_build_reports_its_filters_in_the_order_of_the_ticket():
    synthesis, stats = od_data_generation.build(sources())
    report = stats["filter_report"]

    assert [step["key"] for step in report["filters"]] == [
        "empty_rows",
        "section_nt",
        "entry_type_auto",
        "pci_excluded",
        "account_typology",
        "normative_code",
    ]
    assert report["start"] == len(ENTRIES["Entity"]) and report["final"] == len(synthesis)
    assert _balanced(report)
    json.dumps(report)


def test_the_entity_filter_comes_first_when_it_is_active():
    _synthesis, stats = od_data_generation.build(sources(), filter_synthesis_entities=True, synthesis_entities=["NX000"])
    report = stats["filter_report"]

    assert [step["key"] for step in report["filters"]][:2] == ["empty_rows", "entity"]
    assert next(step for step in report["filters"] if step["key"] == "entity")["removed"] == 1
    assert _balanced(report)


def test_the_report_matches_the_synthesis_whatever_the_filter():
    data = sources(entries_od=frame(ENTRIES, Normative_Code=["FRE", "LOC"]))
    synthesis, stats = od_data_generation.build(data)
    report = stats["filter_report"]

    assert next(step for step in report["filters"] if step["key"] == "normative_code")["removed"] == 1
    assert report["final"] == len(synthesis) == 1 and _balanced(report)


def test_an_empty_row_of_the_file_is_counted_as_removed():
    data = sources(entries_od=frame(ENTRIES, Document_Nb=["0004512345", ""]))
    synthesis, stats = od_data_generation.build(data)
    report = stats["filter_report"]

    assert report["filters"][0] == {"key": "empty_rows", "removed": 1, "remaining": 1}
    assert report["final"] == len(synthesis) and _balanced(report)


def test_the_business_mask_is_the_union_of_its_filters():
    full = od_data_generation._enrich_entries(
        frame(ENTRIES),
        od_data_generation._build_pci(frame(ACCOUNTS), sources()["mapping_pci_exception"]),
        od_data_generation._build_perimeters(
            frame(PERIMETERS),
            sources()["accounting_entities"],
            sources()["excluded_sections"],
            sources()["mapping_section_exception"],
            sources()["mapping_bu_agr"],
        ),
        sources(),
    )
    removed = pd.Series(False, index=full.index)
    for _key, mask in od_data_generation._business_filters(full):
        removed |= mask

    assert list(od_data_generation._business_mask(full)) == list(~removed)


# ---- la catégorisation ----


def test_the_categorization_reports_its_two_filters():
    rows = pd.DataFrame(
        {
            "Key": ["K0", "", "K2", "K3"],
            "Department": ["FDI", "FDI", "OPS", "FDI"],
            "Journal": ["A", "A", "A", "B"],
        }
    )
    _out, metrics = M.apply_rules({"synthese_od": rows}, categorization_rules=[], enable_ai_fallback=False, steps={})
    report = metrics["campaign_summary"]["filters"]

    assert report == {
        "start": 4,
        "filters": [{"key": "not_fdi", "removed": 1, "remaining": 3}, {"key": "blank_key", "removed": 1, "remaining": 2}],
        "final": 2,
    }
