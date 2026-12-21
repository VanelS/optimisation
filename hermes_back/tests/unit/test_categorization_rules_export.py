"""Export des règles de catégorisation : un classeur que l'import relit et qui redonne les mêmes règles.

L'application garde l'arbre des formules, pas leur texte : l'export réécrit les deux formules de chaque règle
(macro, sous-macro), y compris pour une règle saisie dans l'écran, qui n'a jamais eu de formule. L'empreinte d'une
règle ne dépend que de ces deux formules : ni du numéro, ni du statut, ni de la mise en forme du fichier d'origine.
"""

from io import BytesIO

import openpyxl
import pandas as pd
import pytest

from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import compile_mapping
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_formula import without_positions
from app.services import categorization_rules_export as rules_export

FEES = (
    "if([PCI]='601000' and [Section]='A12','Fees',[Macro_Category])",
    "if([PCI]='601000' and [Section]='A12','Brokerage',[Submacro_Category])",
)
VALUATION = ("if([Macro_Category]<>'Missing',[Macro_Category],if([Entity]='NX000','Valuation',[Macro_Category]))", None)
FUNDING = ("if(contains([PCI_Description],'swap'),'Funding',[Macro_Category])", None)
DESK = (
    "if([Entity]='PA868','Fees',[Macro_Category])",
    "if([Entity]='PA868',[Desk] & ' vs ' & Left([Mnemo],3),[Submacro_Category])",
)
ASYMMETRIC = (
    "if([PCI]='601000' and [Section]='A12','Fees',[Macro_Category])",
    "if([PCI]='601000' and [Desk]='FX','Brokerage',[Submacro_Category])",
)
SUBMACRO_ONLY = (None, "if(in([Entity],'NX000, PA868',','),'Brokerage','Missing')")
LEGACY = {
    "rule_id": 7,
    "enabled": False,
    "macro_category": "Fees",
    "submacro_category": "Brokerage",
    "conditions": [
        {"column": "PCI", "op": "eq", "value": "601000"},
        {"column": "Entity", "op": "in", "value": ["NX000", "PA868"]},
        {"column": "Desk", "op": "not_in", "value": ["X"]},
        {"column": "Label", "op": "neq", "value": ""},
    ],
}


def _compiled(*rows: tuple) -> list[dict]:
    frame = pd.DataFrame(list(rows), columns=["Formula_Macro_Category", "Formula_Submacro_Category"])
    return compile_mapping(frame)["rules"]


def _content(rule: dict) -> dict:
    """A rule without what an import may legitimately change: its number, its status, positions in the source text."""
    return without_positions({key: value for key, value in rule.items() if key not in ("rule_id", "enabled")})


# --- formulas ----------------------------------------------------------------------------------------------------


def test_the_formulas_of_an_imported_rule_are_rewritten_from_its_tree():
    (rule,) = _compiled(FEES)
    assert rules_export.rule_formulas(rule) == (
        "if([PCI] = '601000' and [Section] = 'A12', 'Fees', [Macro_Category])",
        "if([PCI] = '601000' and [Section] = 'A12', 'Brokerage', [Submacro_Category])",
    )


@pytest.mark.parametrize("row", [FEES, VALUATION, FUNDING, ASYMMETRIC, SUBMACRO_ONLY])
def test_the_exported_formulas_compile_back_to_the_same_rule(row):
    (rule,) = _compiled(row)
    (again,) = _compiled(rules_export.rule_formulas(rule))
    assert _content(again) == _content(rule)


def test_a_computed_sub_macro_compiles_back_to_the_same_assignment():
    (rule,) = _compiled(DESK)
    (again,) = _compiled(rules_export.rule_formulas(rule))
    assert without_positions(again["submacro_assignment_expression"]) == without_positions(rule["submacro_assignment_expression"])
    assert again["submacro_category"] == "{dynamic: [Desk] & ' vs ' & left([Mnemo], 3)}"


def test_a_rule_without_a_dimension_has_no_formula_for_it():
    (macro_only,) = _compiled(FUNDING)
    (submacro_only,) = _compiled(SUBMACRO_ONLY)
    assert rules_export.rule_formulas(macro_only)[1] is None
    assert rules_export.rule_formulas(submacro_only)[0] is None


def test_a_rule_entered_in_the_application_gets_the_formulas_of_its_conditions():
    macro, submacro = rules_export.rule_formulas(LEGACY)
    condition = "[PCI] = '601000' and in([Entity], 'NX000,PA868', ',') and not in([Desk], 'X', ',') and [Label] <> ''"
    assert macro == f"if({condition}, 'Fees', [Macro_Category])"
    assert submacro == f"if({condition}, 'Brokerage', [Submacro_Category])"
    (again,) = _compiled((macro, submacro))
    assert again["conditions"] == LEGACY["conditions"]
    assert (again["macro_category"], again["submacro_category"]) == ("Fees", "Brokerage")


def test_conditions_specific_to_one_dimension_go_to_its_formula_only():
    rule = {**LEGACY, "conditions": [{"column": "PCI", "op": "eq", "value": "601000"}]}
    rule["macro_conditions"] = [{"column": "Section", "op": "eq", "value": "A12"}]
    rule["submacro_conditions"] = [{"column": "Desk", "op": "eq", "value": "FX"}]
    assert rules_export.rule_formulas(rule) == (
        "if([PCI] = '601000' and [Section] = 'A12', 'Fees', [Macro_Category])",
        "if([PCI] = '601000' and [Desk] = 'FX', 'Brokerage', [Submacro_Category])",
    )


@pytest.mark.parametrize(
    ("condition", "text"),
    [
        ({"column": "Label", "op": "contains", "value": "swap"}, "contains([Label], 'swap')"),
        ({"column": "PCI", "op": "starts_with", "value": "601"}, "left([PCI], 3) = '601'"),
        ({"column": "PCI", "op": "starts_with", "value": ""}, "true"),
        ({"column": "PCI", "op": "eq", "value": 601000}, "[PCI] = '601000'"),
        ({"column": "Entity", "op": "in", "value": ["a,b", " c"]}, "[Entity] in ('a,b', ' c')"),
        ({"column": "Entity", "op": "not_in", "value": ["a,b"]}, "not [Entity] in ('a,b')"),
        ({"column": "Entity", "op": "in", "value": []}, "false"),
        ({"column": "Entity", "op": "not_in", "value": []}, "true"),
        (
            {
                "expression_version": 1,
                "expression": {"type": "call", "position": 0, "name": "isempty", "args": [{"type": "column", "position": 8, "value": "A"}]},
            },
            "isempty([A])",
        ),
    ],
)
def test_each_kind_of_condition_has_its_formula(condition, text):
    rule = {"rule_id": 1, "macro_category": "M", "submacro_category": "S", "macro_only": True, "conditions": [condition]}
    assert rules_export.rule_formulas(rule) == (f"if({text}, 'M', [Macro_Category])", None)


def test_a_sub_macro_template_is_written_as_its_expression():
    rule = {**LEGACY, "conditions": [{"column": "PCI", "op": "eq", "value": "1"}], "submacro_category": "{dynamic: [Desk] & ' ' & [BU]}"}
    assert rules_export.rule_formulas(rule)[1] == "if([PCI] = '1', [Desk] & ' ' & [BU], [Submacro_Category])"
    nested = "if([PCI]='1',if(isempty([BU]),'Missing',[BU]),[Submacro_Category])"
    (compiled,) = _compiled((None, nested))
    assert compiled["submacro_category"].startswith("{expression_v1:")
    templated = {**rule, "submacro_category": compiled["submacro_category"]}
    assert rules_export.rule_formulas(templated)[1] == "if([PCI] = '1', if(isempty([BU]), 'Missing', [BU]), [Submacro_Category])"


@pytest.mark.parametrize(
    "rule",
    [
        {**LEGACY, "conditions": [{"column": "PCI", "op": "regex", "value": "^6"}]},
        {**LEGACY, "submacro_category": "{dynamic: RIGHT([Mnemo], len-3)}"},
        {**LEGACY, "macro_assignment_expression": {"type": "identifier", "position": 0, "name": "len"}},
    ],
)
def test_a_rule_no_formula_can_express_is_reported_with_its_number(rule):
    with pytest.raises(rules_export.RuleNotExportableError) as error:
        rules_export.rule_formulas(rule)
    assert error.value.rule_id == 7


# --- fingerprint -------------------------------------------------------------------------------------------------


def test_the_fingerprint_ignores_the_number_the_status_and_the_spelling_of_the_source():
    (rule,) = _compiled(FEES)
    (spaced,) = _compiled(
        (
            'if( [PCI] = "601000"  and  [Section] = "A12" , "Fees" , [Macro_Category] )',
            "IF([PCI]='601000' AND [Section]='A12','Brokerage',[Submacro_Category])",
        )
    )
    renumbered = {**rule, "rule_id": 99, "enabled": False}
    assert rules_export.rule_fingerprint(spaced) == rules_export.rule_fingerprint(rule) == rules_export.rule_fingerprint(renumbered)


def test_the_fingerprint_changes_with_the_content():
    fees, changed, asymmetric = _compiled(FEES, (FEES[0].replace("A12", "A13"), FEES[1].replace("A12", "A13")), ASYMMETRIC)
    prints = {rules_export.rule_fingerprint(rule) for rule in (fees, changed, asymmetric)}
    assert len(prints) == 3


def test_a_rule_entered_in_the_application_and_its_export_have_the_same_fingerprint():
    (again,) = _compiled(rules_export.rule_formulas(LEGACY))
    assert rules_export.rule_fingerprint(again) == rules_export.rule_fingerprint(LEGACY)


def test_a_rule_without_formula_still_has_a_stable_fingerprint():
    odd = {**LEGACY, "conditions": [{"column": "PCI", "op": "regex", "value": "^6"}]}
    assert rules_export.rule_fingerprint(odd) == rules_export.rule_fingerprint({**odd, "rule_id": 3, "enabled": True})
    assert rules_export.rule_fingerprint(odd) != rules_export.rule_fingerprint(LEGACY)


# --- description -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "description"),
    [
        (FEES, "Si [PCI] = '601000' and [Section] = 'A12' : macro « Fees », sous-macro « Brokerage »."),
        (VALUATION, "Si [Entity] = 'NX000' : macro « Valuation »."),
        (SUBMACRO_ONLY, "Si in([Entity], 'NX000, PA868', ',') : sous-macro « Brokerage »."),
        (DESK, "Si [Entity] = 'PA868' : macro « Fees », sous-macro calculée [Desk] & ' vs ' & left([Mnemo], 3)."),
        (
            ASYMMETRIC,
            "Macro « Fees » si [PCI] = '601000' and [Section] = 'A12'. Sous-macro « Brokerage » si [PCI] = '601000' and [Desk] = 'FX'.",
        ),
    ],
)
def test_the_description_is_computed_from_the_conditions(row, description):
    (rule,) = _compiled(row)
    assert rules_export.rule_description(rule) == description


def test_the_description_of_a_rule_entered_in_the_application_reads_the_same_way():
    rule = {**LEGACY, "conditions": LEGACY["conditions"][:1]}
    assert rules_export.rule_description(rule) == "Si [PCI] = '601000' : macro « Fees », sous-macro « Brokerage »."


def test_a_rule_without_formula_has_no_description():
    assert rules_export.rule_description({**LEGACY, "conditions": [{"column": "PCI", "op": "regex", "value": "^6"}]}) == ""


# --- workbook ----------------------------------------------------------------------------------------------------


def _sheets(content: bytes) -> dict[str, list[tuple]]:
    book = openpyxl.load_workbook(BytesIO(content))
    return {name: list(book[name].iter_rows(values_only=True)) for name in book.sheetnames}


def test_the_workbook_lists_the_rules_with_their_formulas_and_where_they_come_from():
    fees, funding = _compiled(FEES, FUNDING)
    rules = [{**funding, "rule_id": 12, "enabled": False}, {**fees, "rule_id": 4}]
    sheets = _sheets(rules_export.export_workbook(rules, control_id="manual_entries_categorization", version="v003", total_rules=300))
    assert list(sheets) == ["Mapping_Categorization_Formula", "Hermes_Export"]
    rows = sheets["Mapping_Categorization_Formula"]
    assert rows[0] == (
        "Rule_ID",
        "Active",
        "Macro_Category",
        "Submacro_Category",
        "Description",
        "Formula_Macro_Category",
        "Formula_Submacro_Category",
    )
    # Rules are listed by number, whatever their order in the application.
    assert rows[1] == (
        4,
        "Oui",
        "Fees",
        "Brokerage",
        "Si [PCI] = '601000' and [Section] = 'A12' : macro « Fees », sous-macro « Brokerage ».",
        "if([PCI] = '601000' and [Section] = 'A12', 'Fees', [Macro_Category])",
        "if([PCI] = '601000' and [Section] = 'A12', 'Brokerage', [Submacro_Category])",
    )
    assert rows[2] == (
        12,
        "Non",
        "Funding",
        None,
        "Si contains([PCI_Description], 'swap') : macro « Funding ».",
        "if(contains([PCI_Description], 'swap'), 'Funding', [Macro_Category])",
        None,
    )
    assert len(rows) == 3
    info = dict(row[:2] for row in sheets["Hermes_Export"] if row[0])
    assert info["format"] == rules_export.FORMAT
    assert (info["control_id"], info["version"], info["rule_count"], info["total_rules"]) == (
        "manual_entries_categorization",
        "v003",
        2,
        300,
    )
    assert info["exported_at"]


def test_a_text_that_looks_like_an_excel_formula_stays_a_text():
    rule = {**LEGACY, "macro_category": "=1+1", "conditions": [{"column": "PCI", "op": "eq", "value": "=cmd"}]}
    book = openpyxl.load_workbook(BytesIO(rules_export.export_workbook([rule], control_id="c", version="v001", total_rules=1)))
    sheet = book["Mapping_Categorization_Formula"]
    assert [cell.data_type for cell in sheet[2]] == ["n", "s", "s", "s", "s", "s", "s"]
    assert sheet["C2"].value == "=1+1"


def test_a_rule_no_formula_can_express_stops_the_export_and_is_named():
    odd = {**LEGACY, "rule_id": 31, "conditions": [{"column": "PCI", "op": "regex", "value": "^6"}]}
    with pytest.raises(rules_export.RuleNotExportableError) as error:
        rules_export.export_workbook([LEGACY, odd], control_id="c", version="v001", total_rules=2)
    assert error.value.rule_id == 31
