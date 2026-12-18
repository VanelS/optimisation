"""Écriture rapide des lignes de données d'une feuille xlsxwriter en mode ``constant_memory``.

xlsxwriter écrit chaque cellule par plusieurs appels Python (contrôles, file d'attente de ligne,
génération XML) : environ 3 µs par cellule, soit 15 à 25 s pour 100 000 lignes × 44 colonnes.
Ce module produit le même XML de ligne (``<row>`` / ``<c>``) colonne par colonne — une valeur
distincte n'est encodée qu'une fois — et l'écrit dans le fichier temporaire de la feuille.

Le résultat est le même fichier, octet pour octet, que l'écriture cellule par cellule : les tests
comparent les deux classeurs membre par membre. Le module s'appuie sur l'état interne de xlsxwriter
en mode ``constant_memory`` (fichier de lignes, dernière ligne, dimensions) : au moindre écart
(option de feuille, type de valeur, formule, version de xlsxwriter qui n'a plus ces attributs),
``write_data_rows`` n'écrit rien et rend ``False`` ; l'appelant écrit alors cellule par cellule,
comme avant.
"""

import math
import re
from collections.abc import Callable, Sequence
from numbers import Number
from typing import Any, Final, Literal

import numpy as np
import pandas as pd
from xlsxwriter.utility import xl_col_to_name
from xlsxwriter.workbook import Format
from xlsxwriter.worksheet import Worksheet

#: ``typed`` : sémantique de ``perimeter_outputs._write_cell`` (write_string / write_number / write_boolean).
#: ``generic`` : sémantique de ``Worksheet.write`` avec un format de corps par colonne (feuille Donnees).
Semantics = Literal["typed", "generic"]
_CHUNK_ROWS: Final = 2000
_ESCAPED_ESCAPE: Final = re.compile("(_x[0-9a-fA-F]{4}_)")
_CONTROL_CHARS: Final = re.compile(r"([\x00-\x08\x0b-\x1f])")
_LEADING_SPACE: Final = re.compile(r"^\s")
_TRAILING_SPACE: Final = re.compile(r"\s$")
#: Une chaîne sans aucun de ces motifs s'écrit telle quelle : un seul test au lieu de cinq transformations.
_NEEDS_ESCAPING: Final = re.compile(r"[\x00-\x08\x0b-\x1f&<>]|_x[0-9a-fA-F]{4}_|^\s|\s$")
_STATE_ATTRIBUTES: Final = (
    "constant_memory",
    "fh",
    "row_data_fh",
    "row_data_fh_closed",
    "previous_row",
    "table",
    "row_info",
    "comments",
    "col_info",
    "xls_rowmax",
    "xls_colmax",
    "xls_strmax",
    "default_row_height",
    "original_row_height",
    "excel_version",
    "write_handlers",
    "strings_to_formulas",
    "strings_to_numbers",
    "strings_to_urls",
    "nan_inf_to_errors",
    "_write_single_row",
    "_check_dimensions",
)


class _Unsupported(Exception):
    """Valeur ou état que seul le chemin cellule par cellule sait écrire à l'identique."""


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _utf16_truncate(text: str, limit: int) -> str:
    length = 0
    for index, char in enumerate(text):
        length += 2 if ord(char) > 0xFFFF else 1
        if length > limit:
            return text[:index]
    return text


class _Encoder:
    """Fin de l'élément ``<c>`` (après ``r="A12``) d'une valeur, ou None si la cellule n'est pas écrite."""

    def __init__(self, sheet: Worksheet, semantics: Semantics, attrs: str | None) -> None:
        self.strmax = sheet.xls_strmax
        self.semantics = semantics
        self.attrs = attrs or ""
        self.formatted = attrs is not None
        self.formulas = bool(sheet.strings_to_formulas)
        self.strings: dict[str, str] = {}

    def string(self, text: str) -> str:
        cached = self.strings.get(text)
        if cached is None:
            cached = self.strings[text] = self._string(text)
        return cached

    def _string(self, text: str) -> str:
        if len(text) > self.strmax // 2 and _utf16_len(text) > self.strmax:
            text = _utf16_truncate(text, self.strmax)
        if not _NEEDS_ESCAPING.search(text):
            return f'"{self.attrs} t="inlineStr"><is><t>{text}</t></is></c>'
        text = _ESCAPED_ESCAPE.sub(r"_x005F\1", text)
        text = _CONTROL_CHARS.sub(lambda match: f"_x{ord(match.group(1)):04X}_", text)
        preserve = ' xml:space="preserve"' if _LEADING_SPACE.search(text) or _TRAILING_SPACE.search(text) else ""
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return f'"{self.attrs} t="inlineStr"><is><t{preserve}>{text}</t></is></c>'

    def number(self, value: Any) -> str:
        if math.isnan(value) or math.isinf(value):
            raise _Unsupported("nombre non fini")
        return f'"{self.attrs}><v>{value:.16G}</v></c>'

    def boolean(self, value: Any) -> str:
        return f'"{self.attrs} t="b"><v>{1 if value else 0}</v></c>'

    def blank(self) -> str | None:
        return f'"{self.attrs}/>' if self.formatted else None

    def generic_string(self, text: str) -> str | None:
        if text == "":
            return self.blank()
        if self.formulas and (text.startswith("=") or (text.startswith("{=") and text.endswith("}"))):
            raise _Unsupported("chaîne écrite comme formule")
        return self._string(text)

    def value(self, value: Any) -> str | None:
        """Même aiguillage que le chemin cellule par cellule, pour une valeur quelconque."""
        if self.semantics == "typed":
            if value is None or (not isinstance(value, str) and pd.isna(value)):
                return None
            if isinstance(value, str):
                return self.string(value)
            if isinstance(value, bool | np.bool_):
                return self.boolean(bool(value))
            if isinstance(value, Number):
                return self.number(float(value))  # type: ignore[arg-type]
            return self.string(str(value))
        if value is None or pd.isna(value):
            return self.blank()
        kind = type(value)
        if kind is str:
            cached = self.strings.get(value)
            if cached is None:
                cached = self.strings[value] = self.generic_string(value)  # type: ignore[assignment]
            return cached
        if kind is bool:
            return self.boolean(value)
        if kind is int or kind is float:
            return self.number(value)
        raise _Unsupported(f"type {kind.__name__}")


def _encode_column(series: pd.Series, encoder: _Encoder) -> list[str | None]:
    """Fins de cellules d'une colonne : une chaîne distincte n'est encodée qu'une fois."""
    if series.dtype == object or isinstance(series.dtype, pd.StringDtype):
        codes, uniques = pd.factorize(series, use_na_sentinel=True)
        values = list(uniques)
        if all(type(value) is str for value in values):
            # Valeurs distinctes : encodage direct, sans le cache du chemin valeur par valeur.
            encode: Callable[[str], str | None] = encoder._string if encoder.semantics == "typed" else encoder.generic_string
            table = np.empty(len(values) + 1, dtype=object)
            table[: len(values)] = [encode(value) for value in values]
            table[len(values)] = None if encoder.semantics == "typed" else encoder.blank()
            return list(table[codes])
    if series.dtype == np.float64:
        # Montants : une valeur distincte n'est encodée qu'une fois. La clé est le motif binaire du nombre, qui garde
        # -0.0 et 0.0 distincts ; chaque valeur distincte passe par le même aiguillage que valeur par valeur.
        positions, patterns = pd.factorize(series.to_numpy().view(np.int64), use_na_sentinel=False)
        encoded = np.empty(len(patterns), dtype=object)
        encoded[:] = [encoder.value(value) for value in patterns.view(np.float64).tolist()]
        return list(encoded[positions])
    # Itération du Series, comme itertuples : mêmes objets Python que le chemin cellule par cellule.
    return [encoder.value(value) for value in series]


def _last_cell(column: list[str | None]) -> int:
    """Position de la dernière cellule écrite de la colonne, -1 s'il n'y en a aucune."""
    for position in range(len(column) - 1, -1, -1):
        if column[position] is not None:
            return position
    return -1


def _engine_ready(sheet: Worksheet, data: pd.DataFrame, first_row: int) -> bool:
    if not all(hasattr(sheet, name) for name in _STATE_ATTRIBUTES):
        return False
    return bool(
        sheet.constant_memory
        and sheet.fh is sheet.row_data_fh
        and sheet.row_data_fh_closed is False
        and sheet.excel_version == 2007
        and sheet.default_row_height == sheet.original_row_height
        and not sheet.write_handlers
        and not sheet.strings_to_numbers
        and not sheet.strings_to_urls
        and sheet.previous_row < first_row
        and all(row < first_row for row in sheet.table)
        and all(row < first_row for row in sheet.row_info)
        and all(row < first_row for row in sheet.comments)
        and not any(getattr(info, "column_format", None) for info in sheet.col_info.values())
        and 0 < first_row
        and first_row + len(data) <= sheet.xls_rowmax
        and len(data.columns) <= sheet.xls_colmax
    )


def write_data_rows(
    sheet: Worksheet,
    data: pd.DataFrame,
    *,
    semantics: Semantics,
    formats: Sequence[Format | None] | None = None,
    first_row: int = 1,
) -> bool:
    """Écrit ``data`` à partir de la ligne ``first_row`` (base 0) ; False : rien n'a été écrit.

    À appeler juste après l'en-tête (ligne ``first_row - 1``, écrite par l'API publique) et avant
    toute autre écriture de cellule dans la feuille. ``formats`` : un format de corps par colonne
    (sémantique ``generic`` seulement), au plus un format distinct.
    """
    if not _engine_ready(sheet, data, first_row):
        return False
    column_formats = list(formats) if formats is not None else [None] * len(data.columns)
    distinct = {id(fmt): fmt for fmt in column_formats if fmt is not None}
    if len(column_formats) != len(data.columns) or len(distinct) > 1 or (distinct and semantics != "generic"):
        return False
    body_format = next(iter(distinct.values()), None)
    try:
        plain = _Encoder(sheet, semantics, None)
        columns: list[list[str | None]] = [
            [] if column_formats[index] is not None else _encode_column(data.iloc[:, index], plain) for index in range(len(data.columns))
        ]
        if body_format is not None:
            # Valide les colonnes formatées avant de toucher à la feuille ; l'index du format n'est
            # attribué qu'après l'en-tête, comme dans le chemin cellule par cellule.
            probe = _Encoder(sheet, semantics, "")
            for index, fmt in enumerate(column_formats):
                if fmt is not None:
                    columns[index] = _encode_column(data.iloc[:, index], probe)
    except _Unsupported:
        return False
    except (TypeError, ValueError, ArithmeticError):
        return False
    last_rows = [_last_cell(column) for column in columns]
    last = max(last_rows, default=-1)
    if last < 0:
        return False  # aucune cellule : l'en-tête reste en attente, comme dans le chemin d'origine
    # Écrit la ligne d'en-tête en attente (et attribue l'index de son format), comme le ferait la première cellule.
    sheet._write_single_row(first_row)
    if body_format is not None:
        formatted = _Encoder(sheet, semantics, f' s="{body_format._get_xf_index()}"')
        for index, fmt in enumerate(column_formats):
            if fmt is not None:
                columns[index] = _encode_column(data.iloc[:, index], formatted)
    letters = [xl_col_to_name(index) for index in range(len(data.columns))]
    handle = sheet.fh
    for start in range(0, last + 1, _CHUNK_ROWS):
        stop = min(start + _CHUNK_ROWS, last + 1)
        parts = []
        for number, tails in enumerate(zip(*(column[start:stop] for column in columns), strict=True), start=first_row + start + 1):
            cells = "".join([f'<c r="{letter}{number}{tail}' for letter, tail in zip(letters, tails, strict=True) if tail is not None])
            if cells:
                parts.append(f'<row r="{number}">{cells}</row>')
        handle.write("".join(parts))
    last_row = first_row + last
    used = [index for index, column_last in enumerate(last_rows) if column_last >= 0]
    sheet._check_dimensions(last_row, used[0])
    sheet._check_dimensions(last_row, used[-1])
    sheet.previous_row = last_row
    return True
