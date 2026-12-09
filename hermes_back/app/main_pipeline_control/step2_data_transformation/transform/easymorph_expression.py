"""A bounded, explicit interpreter for a subset of EasyMorph expressions.

AST nodes are JSON dictionaries with ``type`` and zero-based ``position``.
Parsing is syntactic; validation separately rejects unknown names and arities.
Column names require brackets and are case-sensitive. Bare names are not variables.
Strings preserve literal whitespace. Escapes support doubled matching quotes,
backslash plus matching quote, and doubled backslashes only; other escapes fail.
Cells follow the categorization runtime's empty/trim convention, but numbers and
booleans retain their types. No numeric or boolean conversion of strings occurs.
CONTAINS is case-insensitive; equality, IN and FIND are case-sensitive. IN's
delimited entries are trimmed, as in the existing transpiler.

FIND(text, needle) uses a deliberately explicit convention: one-based first
occurrence, zero if absent. The legacy runtime special-cases a FIND formula to
extract a prefix; that shortcut does not establish general EasyMorph semantics.
This interpreter does not reproduce that shortcut or the bare ``len-N`` dialect.
Limits bound source, tokens, AST depth/nodes, scalar sizes and evaluation steps;
they are safety guards, not performance guarantees for a whole data pipeline.
"""
from __future__ import annotations
import math
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
import pandas as pd
__all__ = ["ExpressionError", "evaluate_expression", "parse_expression", "validate_expression"]
_MAX_SOURCE = 65_536
_MAX_TOKENS = 4096
_MAX_DEPTH = 64
_MAX_NODES = 4096
_MAX_STEPS = 4096
_MAX_STRING = 1_000_000
_MAX_INTEGER_BITS = 4096
_NUMBER = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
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
    "in": 40,
    "&": 50,
    "+": 60,
    "-": 60,
    "*": 70,
    "/": 70,
}
_ARITIES = {"if": 3, "contains": 2, "in": 3, "isempty": 1, "left": 2, "right": 2, "len": 1, "find": 2}
_COMPARISONS = {
    "=": operator.eq,
    "<>": operator.ne,
    "!=": operator.ne,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}
_ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}
class ExpressionError(ValueError):
    """Diagnostic with ``kind`` (syntax/unsupported/evaluation) and position."""
    def __init__(self, message: str, position: int, kind: str = "syntax") -> None:
        self.message = message
        self.position = position
        self.kind = kind
        super().__init__(f"{kind} at position {position}: {message}")
@dataclass(frozen=True)
class _Token:
    kind: str
    value: Any
    position: int
def _read_string(text: str, start: int) -> tuple[str, int]:
    quote = text[start]
    chars: list[str] = []
    cursor = start + 1
    while cursor < len(text):
        char = text[cursor]
        if char == quote:
            if cursor + 1 < len(text) and text[cursor + 1] == quote:
                chars.append(quote)
                cursor += 2
                continue
            return "".join(chars), cursor + 1
        if char == "\\":
            if cursor + 1 >= len(text):
                raise ExpressionError("Unterminated string", start)
            escaped = text[cursor + 1]
            if escaped not in (quote, "\\"):
                raise ExpressionError("Unsupported string escape", cursor, "unsupported")
            chars.append(escaped)
            cursor += 2
            continue
        chars.append(char)
        cursor += 1
    raise ExpressionError("Unterminated string", start)
def _lex(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    cursor = 0
    while cursor < len(text):
        if text[cursor].isspace():
            cursor += 1
            continue
        if len(tokens) >= _MAX_TOKENS:
            raise ExpressionError("Token limit exceeded", cursor, "unsupported")
        start = cursor
        char = text[cursor]
        if char in "'\"":
            value, cursor = _read_string(text, cursor)
            tokens.append(_Token("literal", value, start))
        elif char == "[":
            end = text.find("]", cursor + 1)
            if end < 0 or not text[cursor + 1 : end].strip():
                raise ExpressionError("Unterminated or empty column reference", cursor)
            tokens.append(_Token("column", text[cursor + 1 : end], start))
            cursor = end + 1
        elif match := _NUMBER.match(text, cursor):
            spelling = match.group()
            try:
                number = float(spelling) if any(c in spelling for c in ".eE") else int(spelling)
            except ValueError as error:
                raise ExpressionError("Number size limit exceeded", cursor, "unsupported") from error
            _check_scalar(number, cursor, "unsupported")
            tokens.append(_Token("literal", number, start))
            cursor = match.end()
        elif match := _IDENTIFIER.match(text, cursor):
            name = match.group().lower()
            if name in ("true", "false"):
                tokens.append(_Token("literal", name == "true", start))
            else:
                tokens.append(_Token("name", name, start))
            cursor = match.end()
        else:
            symbol = text[cursor : cursor + 2]
            if symbol not in ("<>", "!=", ">=", "<="):
                symbol = char
            if symbol not in (*_PRECEDENCE, "(", ")", ","):
                raise ExpressionError("Unsupported character or operator", cursor, "unsupported")
            tokens.append(_Token("symbol", symbol, start))
            cursor += len(symbol)
    tokens.append(_Token("end", "", len(text)))
    return tokens
class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens = tokens
        self.cursor = 0
    @property
    def current(self) -> _Token:
        return self.tokens[self.cursor]
    def take(self) -> _Token:
        token = self.current
        self.cursor += 1
        return token
    def expect(self, symbol: str) -> None:
        if not self.at_symbol(symbol):
            raise ExpressionError(f"Expected {symbol!r}", self.current.position)
        self.take()
    def at_symbol(self, symbol: str) -> bool:
        return self.current.kind == "symbol" and self.current.value == symbol
    def arguments(self, depth: int) -> list[dict[str, Any]]:
        self.expect("(")
        args = []
        if not self.at_symbol(")"):
            args.append(self.expression(0, depth))
            while self.at_symbol(","):
                self.take()
                args.append(self.expression(0, depth))
        self.expect(")")
        return args
    def prefix(self, depth: int) -> dict[str, Any]:
        token = self.take()
        base = {"position": token.position}
        if token.kind in ("literal", "column"):
            return {**base, "type": token.kind, "value": token.value}
        if (token.kind == "name" and token.value == "not") or (token.kind == "symbol" and token.value in ("+", "-")):
            precedence = 30 if token.value == "not" else 80
            return {**base, "type": "unary", "op": token.value, "operand": self.expression(precedence, depth + 1)}
        if token.kind == "symbol" and token.value == "(":
            node = self.expression(0, depth + 1)
            self.expect(")")
            return node
        if token.kind == "name":
            if self.at_symbol("("):
                return {**base, "type": "call", "name": token.value, "args": self.arguments(depth + 1)}
            return {**base, "type": "identifier", "name": token.value}
        raise ExpressionError("Expected expression", token.position)
    def expression(self, minimum: int, depth: int) -> dict[str, Any]:
        if depth > _MAX_DEPTH:
            raise ExpressionError("Expression depth limit exceeded", self.current.position, "unsupported")
        left = self.prefix(depth)
        while self.current.kind in ("symbol", "name") and self.current.value in _PRECEDENCE:
            precedence = _PRECEDENCE[self.current.value]
            if precedence < minimum:
                break
            token = self.take()
            if token.value == "in":
                values = self.arguments(depth + 1)
                if not values:
                    raise ExpressionError("IN requires a nonempty list", token.position)
                left = {"type": "membership", "position": token.position, "value": left, "items": values}
            else:
                right = self.expression(precedence + 1, depth + 1)
                left = {"type": "binary", "position": token.position, "op": token.value, "left": left, "right": right}
        return left
def parse_expression(text: str) -> dict[str, Any]:
    """Parse supported syntax into JSON AST; call validate_expression for support."""
    if not isinstance(text, str):
        raise ExpressionError("Expression must be text", 0)
    if len(text) > _MAX_SOURCE:
        raise ExpressionError("Source size limit exceeded", 0, "unsupported")
    parser = _Parser(_lex(text))
    ast = parser.expression(0, 0)
    if parser.current.kind != "end":
        raise ExpressionError("Unexpected trailing token", parser.current.position)
    _walk_ast(ast, check_support=False)
    return ast
def _check_scalar(value: Any, position: int, kind: str) -> None:
    if value is None or type(value) is bool:
        return
    if type(value) is str:
        if len(value) <= _MAX_STRING:
            return
        message = "String size limit exceeded"
    elif type(value) is int:
        if value.bit_length() <= _MAX_INTEGER_BITS:
            return
        message = "Integer size limit exceeded"
    elif type(value) is float:
        if math.isfinite(value):
            return
        message = "Non-finite numbers are unsupported"
    else:
        message = "Unsupported scalar type"
    raise ExpressionError(message, position, kind)
def _node_children(node: dict[str, Any], check_support: bool) -> list[Any]:
    position = node["position"]
    kind = node.get("type")
    fields = {"type", "position"}
    children: list[Any] = []
    if kind in ("literal", "column"):
        fields.add("value")
        _check_scalar(node.get("value"), position, "unsupported")
        if kind == "column" and (type(node.get("value")) is not str or not node["value"].strip()):
            raise ExpressionError("Invalid column reference", position, "unsupported")
    elif kind == "identifier":
        fields.add("name")
        if check_support:
            raise ExpressionError(f"Unknown identifier {node.get('name')!r}", position, "unsupported")
    elif kind == "unary":
        fields.update(("op", "operand"))
        if node.get("op") not in ("+", "-", "not"):
            raise ExpressionError("Unsupported unary operator", position, "unsupported")
        children = [node.get("operand")]
    elif kind == "binary":
        fields.update(("op", "left", "right"))
        if type(node.get("op")) is not str or node["op"] not in _PRECEDENCE or node["op"] == "in":
            raise ExpressionError("Unsupported binary operator", position, "unsupported")
        children = [node.get("left"), node.get("right")]
    elif kind == "membership":
        fields.update(("value", "items"))
        items = node.get("items")
        if type(items) is not list or not items or len(items) > _MAX_NODES:
            raise ExpressionError("Invalid IN list", position, "unsupported")
        children = [node.get("value"), *items]
    elif kind == "call":
        fields.update(("name", "args"))
        name, args = node.get("name"), node.get("args")
        if type(name) is not str or type(args) is not list or len(args) > _MAX_NODES:
            raise ExpressionError("Invalid function call", position, "unsupported")
        if check_support and (name not in _ARITIES or len(args) != _ARITIES[name]):
            raise ExpressionError(f"Unknown function or invalid arity: {name}", position, "unsupported")
        children = args
    else:
        raise ExpressionError("Unsupported AST node", position, "unsupported")
    if set(node) != fields:
        raise ExpressionError("Invalid AST fields", position, "unsupported")
    return children
def _walk_ast(ast: dict[str, Any], *, check_support: bool) -> None:
    pending = [(ast, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        if type(node) is not dict:
            raise ExpressionError("AST node must be a dictionary", 0, "unsupported")
        position = node.get("position", 0)
        if type(position) is not int or position < 0:
            raise ExpressionError("Invalid AST position", 0, "unsupported")
        if depth > _MAX_DEPTH:
            raise ExpressionError("AST depth limit exceeded", position, "unsupported")
        count += 1
        if count > _MAX_NODES:
            raise ExpressionError("AST node limit exceeded", position, "unsupported")
        if "position" not in node:
            raise ExpressionError("Missing AST position", position, "unsupported")
        pending.extend((child, depth + 1) for child in _node_children(node, check_support))
def validate_expression(ast: dict[str, Any]) -> None:
    """Reject malformed AST, unsupported functions/arity and bare identifiers.

    Column existence is checked during evaluation because no row/schema is given.
    Validation traverses all branches, including lazy IF/AND/OR branches.
    """
    _walk_ast(ast, check_support=True)
def _cell_value(value: Any) -> Any:
    if value is None or value is pd.NA or value is pd.NaT or (isinstance(value, float) and math.isnan(value)):
        return ""
    return value.strip() if isinstance(value, str) else value
def _require_bool(value: Any, position: int) -> bool:
    if type(value) is not bool:
        raise ExpressionError("Boolean required; no implicit conversion", position, "evaluation")
    return value
def _require_number(value: Any, position: int) -> int | float:
    if type(value) not in (int, float):
        raise ExpressionError("Number required; no implicit conversion", position, "evaluation")
    return value
def _require_string(value: Any, position: int) -> str:
    if type(value) is not str:
        raise ExpressionError("String required; no implicit conversion", position, "evaluation")
    return value
def _equal(left: Any, right: Any) -> bool:
    same_type = type(left) is type(right) or (type(left) in (int, float) and type(right) in (int, float))
    return same_type and left == right
def _binary_value(op: str, values: tuple[Any, Any], position: int) -> Any:
    left, right = values
    if op == "&":
        left, right = _require_string(left, position), _require_string(right, position)
        if len(left) + len(right) > _MAX_STRING:
            raise ExpressionError("String size limit exceeded", position, "evaluation")
        return left + right
    if op in ("=", "<>", "!="):
        equal = _equal(left, right)
        return equal if op == "=" else not equal
    if op in _COMPARISONS:
        compatible = type(left) is type(right) and type(left) is str
        compatible = compatible or (type(left) in (int, float) and type(right) in (int, float))
        if not compatible:
            raise ExpressionError("Ordered comparison requires strings or numbers of compatible types", position, "evaluation")
        return _COMPARISONS[op](left, right)
    return _ARITHMETIC[op](_require_number(left, position), _require_number(right, position))
def _call_value(name: str, args: list[Any], position: int) -> Any:
    if name == "isempty":
        return args[0] is None or (type(args[0]) is str and args[0] == "")
    text = _require_string(args[0], position)
    if name == "len":
        return len(text)
    if name in ("left", "right"):
        length = args[1]
        if type(length) is not int or length < 0:
            raise ExpressionError("Substring length must be a nonnegative integer", position, "evaluation")
        return text[:length] if name == "left" else (text[-length:] if length else "")
    needle = _require_string(args[1], position)
    if name == "contains":
        return needle.upper() in text.upper()
    if name == "find":
        return text.find(needle) + 1
    delimiter = _require_string(args[2], position)
    if not delimiter:
        raise ExpressionError("IN delimiter must not be empty", position, "evaluation")
    return text in [entry.strip() for entry in needle.split(delimiter)]
class _ObserverFailure(BaseException):
    def __init__(self, error: BaseException) -> None:
        self.error = error
class _Evaluator:
    def __init__(self, row: Any, observer: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.row = row
        self.steps = 0
        self.observer = observer
    def evaluate(self, node: dict[str, Any], path: str = "$") -> Any:
        self.steps += 1
        position = node["position"]
        if self.steps > _MAX_STEPS:
            raise ExpressionError("Evaluation step limit exceeded", position, "evaluation")
        skipped: list[str] = []
        try:
            value = self.node_value(node, path, skipped)
            _check_scalar(value, position, "evaluation")
        except (ArithmeticError, TypeError, ValueError) as error:
            self.emit(node, path, skipped, error=True)
            if isinstance(error, ExpressionError):
                raise
            raise ExpressionError("Expression operation failed", position, "evaluation") from error
        self.emit(node, path, skipped, value=value)
        return value
    def emit(self, node: dict[str, Any], path: str, skipped: list[str], *, value: Any = None, error: bool = False) -> None:
        if self.observer is None:
            return
        event = {
            "path": path,
            "position": node["position"],
            "node_type": node["type"],
            "operator": node.get("op", node.get("name")),
            "status": "error" if error else "executed",
            "boolean_result": value if type(value) is bool and not error else None,
            "skipped_paths": skipped,
        }
        # Bypass the interpreter's business-error translation at every ancestor.
        try:
            self.observer(event)
        except BaseException as failure:
            raise _ObserverFailure(failure) from failure
    def node_value(self, node: dict[str, Any], path: str, skipped: list[str]) -> Any:
        kind, position = node["type"], node["position"]
        if kind == "literal":
            return node["value"]
        if kind == "column":
            name = node["value"]
            if name not in self.row:
                raise ExpressionError(f"Unknown column {name!r}", position, "evaluation")
            return _cell_value(self.row[name])
        if kind == "unary":
            value = self.evaluate(node["operand"], path + ".operand")
            if node["op"] == "not":
                return not _require_bool(value, position)
            number = _require_number(value, position)
            return -number if node["op"] == "-" else number
        if kind == "binary":
            return self.binary(node, path, skipped)
        if kind == "membership":
            value = self.evaluate(node["value"], path + ".value")
            for index, item in enumerate(node["items"]):
                if _equal(value, self.evaluate(item, f"{path}.items[{index}]")):
                    skipped.extend(f"{path}.items[{remaining}]" for remaining in range(index + 1, len(node["items"])))
                    return True
            return False
        if node["name"] == "if":
            condition, yes, no = node["args"]
            chosen = _require_bool(self.evaluate(condition, path + ".args[0]"), position)
            skipped.append(f"{path}.args[{2 if chosen else 1}]")
            return self.evaluate(yes if chosen else no, f"{path}.args[{1 if chosen else 2}]")
        return _call_value(node["name"], [self.evaluate(arg, f"{path}.args[{index}]") for index, arg in enumerate(node["args"])], position)
    def binary(self, node: dict[str, Any], path: str, skipped: list[str]) -> Any:
        op, position = node["op"], node["position"]
        left = self.evaluate(node["left"], path + ".left")
        if op in ("and", "or"):
            left_bool = _require_bool(left, position)
            if (op == "and" and not left_bool) or (op == "or" and left_bool):
                skipped.append(path + ".right")
                return left_bool
            return _require_bool(self.evaluate(node["right"], path + ".right"), position)
        return _binary_value(op, (left, self.evaluate(node["right"], path + ".right")), position)
def evaluate_expression(
    ast: dict[str, Any],
    row: Any,
    *,
    observer: Callable[[dict[str, Any]], None] | None = None,
    validate: bool = True,
) -> Any:
    """Observe actual nodes postorder, with skipped subtree paths, never raw cells.

    Validation still traverses every branch; observation only covers execution.
    Observer failures propagate unchanged, outside business-error translation.
    ``validate=False`` is reserved for callers that already called ``validate_expression``
    on this exact AST (e.g. a hot loop evaluating one AST over many rows).
    """
    if validate:
        validate_expression(ast)
    try:
        return _Evaluator(row, observer).evaluate(ast)
    except _ObserverFailure as failure:
        raise failure.error
