"""What a rule does, said in words (rule editor).

The sentence is written from the compiled formula, not from what the user typed: it says what the engine will do.
It never needs an agreement in gender or number, so that any column name reads correctly in it.
"""

import pytest

from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import parse_expression
from app.services import categorization_rule_sentence as sentence


def _condition(formula: str, lang: str = "fr") -> str:
    return sentence.condition_sentence(parse_expression(formula), lang)


# --- one condition ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("[PCI] = '601000'", "PCI vaut « 601000 »"),
        ("[PCI] <> '601000'", "PCI ne vaut pas « 601000 »"),
        ("[PCI] != '601000'", "PCI ne vaut pas « 601000 »"),
        ("[Section] = ''", "Section est vide"),
        ("[Section] <> ''", "Section n'est pas vide"),
        ("[Amount] > 100", "Amount est au-dessus de 100"),
        ("[Amount] >= 100", "Amount vaut au moins 100"),
        ("[Amount] < 100.5", "Amount est en dessous de 100.5"),
        ("[Amount] <= 100", "Amount vaut au plus 100"),
        ("[Entity] = [Counterparty]", "Entity vaut Counterparty"),
        ("contains([PCI_Description], 'swap')", "PCI_Description contient « swap »"),
        ("isempty([Section])", "Section est vide"),
        ("in([PCI], '601000,602000', ',')", "PCI est parmi « 601000 », « 602000 »"),
        ("in([PCI], ' 601000 ; 602000 ', ';')", "PCI est parmi « 601000 », « 602000 »"),
        ("[PCI] in ('601000', '602000')", "PCI est parmi « 601000 », « 602000 »"),
        ("left([PCI], 3) = '601'", "PCI commence par « 601 »"),
        ("right([PCI], 2) = '00'", "PCI se termine par « 00 »"),
        ("left([PCI], 3) <> '601'", "PCI ne commence pas par « 601 »"),
        ("right([PCI], 2) <> '00'", "PCI ne se termine pas par « 00 »"),
        ("len([PCI]) = 6", "la longueur de PCI vaut 6"),
        ("find([Label], '-') > 0", "la position de « - » dans Label est au-dessus de 0"),
        ("true", "dans tous les cas"),
        ("false", "jamais"),
    ],
)
def test_a_condition_reads_as_a_sentence(formula: str, expected: str):
    assert _condition(formula) == expected


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("not contains([Label], 'swap')", "Label ne contient pas « swap »"),
        ("not isempty([Section])", "Section n'est pas vide"),
        ("not in([PCI], '601000,602000', ',')", "PCI n'est pas parmi « 601000 », « 602000 »"),
        ("not [PCI] in ('601000', '602000')", "PCI n'est pas parmi « 601000 », « 602000 »"),
        ("not ([PCI] = '601000')", "PCI ne vaut pas « 601000 »"),
        ("not ([PCI] <> '601000')", "PCI vaut « 601000 »"),
        ("not (left([PCI], 3) = '601')", "PCI ne commence pas par « 601 »"),
        ("not ([A] = '1' and [B] = '2')", "non (A vaut « 1 » et B vaut « 2 »)"),
        ("not ([Amount] > 100)", "non (Amount est au-dessus de 100)"),
    ],
)
def test_a_negation_is_said_in_the_verb_when_the_engine_reads_it_the_same(formula: str, expected: str):
    assert _condition(formula) == expected


def test_a_prefix_of_another_length_is_not_called_a_start():
    """`left([PCI], 2) = '601'` never holds: saying « commence par 601 » would hide the mistake."""
    assert _condition("left([PCI], 2) = '601'") == "le début de PCI (2 caractères) vaut « 601 »"
    assert _condition("right([PCI], 1) = 'X'") == "PCI se termine par « X »"
    assert _condition("left([PCI], 1) = [Code]") == "le premier caractère de PCI vaut Code"
    assert _condition("right([PCI], 1) = [Code]") == "le dernier caractère de PCI vaut Code"
    assert _condition("right([PCI], 4) = [Code]") == "la fin de PCI (4 caractères) vaut Code"


def test_and_or_keep_the_grouping_of_the_formula():
    assert _condition("[A] = '1' and [B] = '2' and [C] = '3'") == "A vaut « 1 » et B vaut « 2 » et C vaut « 3 »"
    assert _condition("[A] = '1' or [B] = '2'") == "A vaut « 1 » ou B vaut « 2 »"
    assert _condition("[A] = '1' and ([B] = '2' or [C] = '3')") == "A vaut « 1 » et (B vaut « 2 » ou C vaut « 3 »)"
    # `and` binds tighter than `or`: the reader sees the grouping the engine applies.
    assert _condition("[A] = '1' or [B] = '2' and [C] = '3'") == "A vaut « 1 » ou (B vaut « 2 » et C vaut « 3 »)"


def test_computed_values_are_said_too():
    assert _condition("[A] & '-' & [B] = 'X-Y'") == "A puis « - » puis B vaut « X-Y »"
    assert _condition("[Debit] - [Credit] > 0") == "Debit - Credit est au-dessus de 0"
    assert _condition("[A] = if([B] = '1', 'X', 'Y')") == "A vaut (« X » si B vaut « 1 », sinon « Y »)"
    assert _condition("-[Amount] > 0") == "-Amount est au-dessus de 0"


def test_the_sentence_exists_in_english():
    assert _condition("[PCI] = '601000' and not contains([Label], 'swap')", "en") == 'PCI equals "601000" and Label does not contain "swap"'
    assert (
        _condition("in([PCI], '601000,602000', ',') or isempty([Section])", "en") == 'PCI is one of "601000", "602000" or Section is empty'
    )
    assert _condition("left([PCI], 3) = '601'", "en") == 'PCI starts with "601"'
    assert _condition("[Amount] >= 100", "en") == "Amount is at least 100"


def test_an_unknown_language_reads_as_french():
    assert _condition("[PCI] = '601000'", "de") == "PCI vaut « 601000 »"


# --- a whole rule ----------------------------------------------------------------------------------------------------


def test_a_rule_with_one_condition_for_both_dimensions_is_one_sentence():
    text = sentence.rule_sentence(
        "if([PCI]='601000' and [Section]='A12','Fees',[Macro_Category])",
        "if([PCI]='601000' and [Section]='A12','Brokerage',[Submacro_Category])",
    )
    assert text == "Si PCI vaut « 601000 » et Section vaut « A12 » : macro « Fees », sous-macro « Brokerage »."


def test_a_rule_assigning_only_one_dimension_says_only_that_one():
    assert (
        sentence.rule_sentence("if([Entity]='NX000','Valuation',[Macro_Category])", None)
        == "Si Entity vaut « NX000 » : macro « Valuation »."
    )
    assert (
        sentence.rule_sentence(None, "if(isempty([Section]),'Unallocated',[Submacro_Category])")
        == "Si Section est vide : sous-macro « Unallocated »."
    )


def test_two_different_conditions_are_two_sentences():
    text = sentence.rule_sentence(
        "if([PCI]='601000','Fees',[Macro_Category])",
        "if([PCI]='601000' and [Section]='A12','Brokerage',[Submacro_Category])",
    )
    assert text == "Macro « Fees » si PCI vaut « 601000 ». Sous-macro « Brokerage » si PCI vaut « 601000 » et Section vaut « A12 »."


def test_a_computed_sub_macro_is_said_as_computed():
    text = sentence.rule_sentence(None, "if([PCI]='601000','Fees - ' & [Section],[Submacro_Category])")
    # The text assigned keeps its spaces: the engine does.
    assert text == "Si PCI vaut « 601000 » : sous-macro calculée « Fees -  » puis Section."


def test_the_guard_on_an_already_assigned_category_is_not_part_of_the_condition():
    guarded = "if([Macro_Category]<>'Missing',[Macro_Category],if([PCI]='601000','Fees',[Macro_Category]))"
    assert sentence.rule_sentence(guarded, None) == "Si PCI vaut « 601000 » : macro « Fees »."


def test_a_rule_that_always_applies_says_so():
    assert sentence.rule_sentence("if(true,'Other',[Macro_Category])", None) == "Dans tous les cas : macro « Other »."


def test_a_rule_sentence_in_english():
    text = sentence.rule_sentence("if([PCI]='601000','Fees',[Macro_Category])", "if([PCI]='601000','Brokerage',[Submacro_Category])", "en")
    assert text == 'If PCI equals "601000": macro "Fees", sub-macro "Brokerage".'


def test_no_formula_no_sentence():
    assert sentence.rule_sentence(None, None) == ""
    assert sentence.rule_sentence("  ", "") == ""


def test_a_formula_that_does_not_compile_has_no_sentence():
    assert sentence.rule_sentence("if([PCI]='601000','Fees'", None) == ""
    assert sentence.rule_sentence("[PCI]='601000'", None) == ""
