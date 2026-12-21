"""Une formule se réécrit depuis son arbre : relue, elle redonne le même arbre.

L'application ne garde pas le texte des formules du mapping, seulement leur arbre (AST). L'export des règles réécrit
la formule depuis cet arbre ; le fichier exporté doit se réimporter et redonner exactement les mêmes règles.
"""

import random

import pytest

from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import parse_expression
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_formula import (
    FormulaWriteError,
    same_expression,
    without_positions,
    write_expression,
)

FORMULAS = [
    "if([PCI]='601000' and [Section]='A12','Fees',[Macro_Category])",
    "if([Macro_Category]<>'Missing',[Macro_Category],if([Entity]='NX000','Valuation',[Macro_Category]))",
    "if(contains([PCI_Description],'swap'),'Funding',[Macro_Category])",
    "if(in([Entity],'NX000, PA868',','),'Fees','Missing')",
    "if(not in([Entity],'NX000,PA868',','),'Fees',[Macro_Category])",
    "if([A]='x' or [B]='y' and [C]<>'z','M',[Macro_Category])",
    "if(([A]='x' or [B]='y') and [C]<>'z','M',[Macro_Category])",
    "if(not ([A]='x' and [B]='y'),'M',[Macro_Category])",
    "if(not [A]='x' and [B]='y','M',[Macro_Category])",
    "if((not [A]='x')=true,'M',[Macro_Category])",
    "if([A] in ('x','y') and not [B] in ('z'),'M',[Macro_Category])",
    "if(([A]=[B]) in (true),'M',[Macro_Category])",
    "if(len([A])-find([A],'-')>=2,'M',[Macro_Category])",
    "if(len([A])-(find([A],'-')-1)>2*(1+3)/4,'M',[Macro_Category])",
    "if(-len([A])<-(1+2) and +1=1,'M',[Macro_Category])",
    "if(1--2=3 and 1.5e3>.5,'M',[Macro_Category])",
    "if(isempty([A]),'Missing',[Desk] & ' vs ' & Left([Mnemo],3))",
    "if([A]='x',[Desk] & (' ' & [B]),[Submacro_Category])",
    "if(([A]='x')=([B]='y'),'M',[Macro_Category])",
    "if([A]='x'=true,'M',[Macro_Category])",
    "if([A] != 'x' and [B] <= 'y' and [C] >= 'z' and [D] < 'w' and [E] > 'v','M',[Macro_Category])",
]


@pytest.mark.parametrize("formula", FORMULAS)
def test_a_rewritten_formula_reads_back_as_the_same_tree(formula):
    tree = parse_expression(formula)
    rewritten = write_expression(tree)
    assert without_positions(parse_expression(rewritten)) == without_positions(tree)
    assert same_expression(parse_expression(rewritten), tree)


@pytest.mark.parametrize("formula", FORMULAS)
def test_rewriting_twice_gives_the_same_text(formula):
    rewritten = write_expression(parse_expression(formula))
    assert write_expression(parse_expression(rewritten)) == rewritten


def test_the_text_is_the_usual_spelling_of_a_mapping_formula():
    tree = parse_expression("if( [PCI]='601000'   and [Section] = \"A12\" , 'Fees' ,[Macro_Category] )")
    assert write_expression(tree) == "if([PCI] = '601000' and [Section] = 'A12', 'Fees', [Macro_Category])"


def test_parentheses_are_written_only_where_the_reading_needs_them():
    assert write_expression(parse_expression("(([A]='x') or ([B]='y')) and (([C]='z'))")) == "([A] = 'x' or [B] = 'y') and [C] = 'z'"
    assert write_expression(parse_expression("[A]='x' or ([B]='y' and [C]='z')")) == "[A] = 'x' or [B] = 'y' and [C] = 'z'"
    assert write_expression(parse_expression("1-(2-3)")) == "1 - (2 - 3)"
    assert write_expression(parse_expression("(1-2)-3")) == "1 - 2 - 3"


@pytest.mark.parametrize("text", ["it's", 'say "hi"', "back\\slash", "tab\tand\nline", "", "  spaces  ", "''", "\\'"])
def test_a_text_value_keeps_every_character(text):
    tree = {"type": "literal", "position": 0, "value": text}
    assert parse_expression(write_expression(tree))["value"] == text


@pytest.mark.parametrize("value", [0, 7, 601000, 1.5, 0.1, 1e-07, 1e22, 3.0, True, False])
def test_a_number_or_a_boolean_keeps_its_value_and_its_type(value):
    read = parse_expression(write_expression({"type": "literal", "position": 0, "value": value}))["value"]
    assert read == value and type(read) is type(value)


@pytest.mark.parametrize(
    "tree",
    [
        {"type": "identifier", "position": 0, "name": "len"},
        {"type": "literal", "position": 0, "value": None},
        {"type": "literal", "position": 0, "value": -3},
        {"type": "literal", "position": 0, "value": float("inf")},
        {"type": "column", "position": 0, "value": "a]b"},
        {"type": "column", "position": 0, "value": "  "},
        {"type": "call", "position": 0, "name": "not", "args": []},
        {"type": "binary", "position": 0, "op": "in", "left": {}, "right": {}},
        {"type": "mystery", "position": 0},
    ],
)
def test_a_tree_the_reader_could_not_have_produced_is_refused(tree):
    with pytest.raises(FormulaWriteError):
        write_expression(tree)


def _random_tree(rng: random.Random, depth: int) -> dict:
    """An arbitrary tree among those the reader can produce."""
    leaf = depth <= 0 or rng.random() < 0.25
    if leaf:
        if rng.random() < 0.5:
            return {"type": "column", "position": 0, "value": rng.choice(["A", "PCI Description", "Macro_Category", "é à"])}
        return {"type": "literal", "position": 0, "value": rng.choice(["x", "it's", "", 0, 12, 2.5, True, False, "a,b"])}
    kind = rng.choice(["binary", "binary", "binary", "unary", "membership", "call"])
    if kind == "binary":
        op = rng.choice(["or", "and", "=", "<>", "!=", ">", ">=", "<", "<=", "&", "+", "-", "*", "/"])
        return {"type": "binary", "position": 0, "op": op, "left": _random_tree(rng, depth - 1), "right": _random_tree(rng, depth - 1)}
    if kind == "unary":
        return {"type": "unary", "position": 0, "op": rng.choice(["not", "-", "+"]), "operand": _random_tree(rng, depth - 1)}
    if kind == "membership":
        items = [_random_tree(rng, depth - 1) for _ in range(rng.randint(1, 3))]
        return {"type": "membership", "position": 0, "value": _random_tree(rng, depth - 1), "items": items}
    name = rng.choice(["if", "contains", "in", "isempty", "left", "right", "len", "find"])
    arity = {"if": 3, "contains": 2, "in": 3, "isempty": 1, "left": 2, "right": 2, "len": 1, "find": 2}[name]
    return {"type": "call", "position": 0, "name": name, "args": [_random_tree(rng, depth - 1) for _ in range(arity)]}


def test_any_tree_the_reader_can_produce_reads_back_the_same():
    rng = random.Random(20261221)
    for _ in range(3000):
        tree = _random_tree(rng, 5)
        text = write_expression(tree)
        assert without_positions(parse_expression(text)) == without_positions(tree), text
