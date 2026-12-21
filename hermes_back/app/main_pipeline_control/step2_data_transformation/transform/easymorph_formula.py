"""Écriture d'une formule depuis son arbre (AST) : l'inverse de ``easymorph_expression.parse_expression``.

L'application garde l'arbre des formules du mapping, pas leur texte. L'export des règles réécrit donc la formule
depuis l'arbre. Le texte produit, relu par ``parse_expression``, redonne le même arbre aux positions près
(``same_expression``) : c'est ce qui permet de réimporter un fichier exporté sans changer une seule règle.

Le texte suit l'écriture habituelle du mapping : chaînes entre apostrophes, colonnes entre crochets, un espace
autour des opérateurs, des parenthèses seulement là où la lecture en a besoin.
"""

from __future__ import annotations

import math
from typing import Any

__all__ = ["FormulaWriteError", "same_expression", "without_positions", "write_expression"]

#: Priorités de ``easymorph_expression._PRECEDENCE`` (le lecteur associe à gauche).
_PRECEDENCE = {
    "or": 10,
    "and": 20,
    "=": 40,
    "<>": 40,
    "!=": 40,
    ">": 40,
    ">=": 40,
    "<": 40,
    "<=": 40,
    "&": 50,
    "+": 60,
    "-": 60,
    "*": 70,
    "/": 70,
}
_MEMBERSHIP = 40
_NOT = 30
#: Mots que le lecteur ne lit jamais comme un nom de fonction.
_RESERVED = ("not", "true", "false")


class FormulaWriteError(ValueError):
    """L'arbre n'est pas de ceux que le lecteur de formules produit : aucune formule ne le redonnerait."""


def without_positions(node: Any) -> Any:
    """Le même arbre sans les positions dans le texte d'origine, qui changent dès qu'un espace change."""
    if isinstance(node, dict):
        return {key: without_positions(value) for key, value in node.items() if key != "position"}
    if isinstance(node, list):
        return [without_positions(item) for item in node]
    return node


def same_expression(left: Any, right: Any) -> bool:
    """Deux arbres qui ne diffèrent que par les positions sont la même formule."""
    return without_positions(left) == without_positions(right)


def _literal(value: Any) -> str:
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is str:
        return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"
    if type(value) is int and value >= 0:
        return str(value)
    if type(value) is float and math.isfinite(value) and value >= 0:
        return repr(value)
    # Un nombre négatif se lit « moins » puis le nombre : ce n'est pas une valeur littérale du lecteur.
    raise FormulaWriteError(f"valeur littérale non prise en charge : {value!r}")


def _is_not(node: dict[str, Any]) -> bool:
    return node.get("type") == "unary" and node.get("op") == "not"


def _precedence(node: dict[str, Any]) -> int | None:
    """Priorité d'un nœud qui peut avoir besoin de parenthèses ; ``None`` pour les autres."""
    kind = node.get("type")
    if kind == "binary":
        return _PRECEDENCE.get(node.get("op"))  # type: ignore[arg-type]
    if kind == "membership":
        return _MEMBERSHIP
    return None


def _operand(node: Any, minimum: int, *, allow_equal: bool) -> str:
    """Un opérande d'un opérateur de priorité ``minimum``, entre parenthèses si le lecteur le lirait autrement."""
    text = _write(node)
    precedence = _precedence(node)
    if precedence is not None and (precedence < minimum or (precedence == minimum and not allow_equal)):
        return f"({text})"
    # « not » absorbe ce qui le suit jusqu'au prochain and / or : hors de ceux-ci, on le ferme.
    if _is_not(node) and minimum > _NOT:
        return f"({text})"
    return text


def _write(node: Any) -> str:
    if not isinstance(node, dict):
        raise FormulaWriteError("un nœud de formule doit être un dictionnaire")
    kind = node.get("type")
    if kind == "literal":
        return _literal(node.get("value"))
    if kind == "column":
        name = node.get("value")
        if type(name) is not str or not name.strip() or "]" in name:
            raise FormulaWriteError(f"nom de colonne non pris en charge : {name!r}")
        return f"[{name}]"
    if kind == "unary":
        op, operand = node.get("op"), node.get("operand")
        if op == "not":
            return "not " + _operand(operand, _NOT, allow_equal=True)
        if op in ("+", "-"):
            if not isinstance(operand, dict):
                raise FormulaWriteError("opérande manquant")
            # Le signe ne porte que sur ce qui le suit immédiatement.
            text = _write(operand)
            return op + (f"({text})" if _precedence(operand) is not None or _is_not(operand) else text)
        raise FormulaWriteError(f"opérateur unaire non pris en charge : {op!r}")
    if kind == "binary":
        op = node.get("op")
        if type(op) is not str or op not in _PRECEDENCE:
            raise FormulaWriteError(f"opérateur non pris en charge : {op!r}")
        precedence = _PRECEDENCE[op]
        left = _operand(node.get("left"), precedence, allow_equal=True)
        right = _operand(node.get("right"), precedence, allow_equal=False)
        return f"{left} {op} {right}"
    if kind == "membership":
        items = node.get("items")
        if type(items) is not list or not items:
            raise FormulaWriteError("liste IN vide")
        value = _operand(node.get("value"), _MEMBERSHIP, allow_equal=False)
        return f"{value} in ({', '.join(_write(item) for item in items)})"
    if kind == "call":
        name, args = node.get("name"), node.get("args")
        if type(name) is not str or not name.isidentifier() or not name.isascii() or name != name.lower() or name in _RESERVED:
            raise FormulaWriteError(f"nom de fonction non pris en charge : {name!r}")
        if type(args) is not list:
            raise FormulaWriteError("arguments de fonction manquants")
        return f"{name}({', '.join(_write(arg) for arg in args)})"
    raise FormulaWriteError(f"nœud de formule non pris en charge : {kind!r}")


def write_expression(ast: dict[str, Any]) -> str:
    """Texte de la formule dont ``ast`` est l'arbre.

    Lève ``FormulaWriteError`` pour un arbre que ``parse_expression`` ne produit pas (nom nu, valeur vide, nombre
    négatif littéral…) : aucun texte ne le redonnerait.
    """
    try:
        return _write(ast)
    except RecursionError as error:
        raise FormulaWriteError("formule trop profonde") from error
