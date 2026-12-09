"""Les outils que l'agent de résolution utilise pour explorer un classeur.

Lecture SEULE, aucun accès réseau, aucune écriture. Écrits comme
des fonctions ordinaires plutôt que directement comme des outils LangChain : ce sont
elles qui portent la logique, et une fonction se teste hors ligne alors qu'un outil
lié à un agent ne se teste qu'en faisant tourner l'agent — donc en payant.

Toutes les sorties sont TRONQUÉES et le disent. Un aperçu non borné envoie une
feuille de 40 000 lignes dans le contexte du modèle : c'est la facture qui explose,
et la réponse ne s'améliore pas.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pandas as pd
from openpyxl.utils import get_column_letter

MAX_PEEK_ROWS: Final = 30
MAX_PEEK_COLS: Final = 15
MAX_MATCHES: Final = 40
CELL_TEXT_LIMIT: Final = 40


@dataclass(frozen=True)
class SheetInfo:
    """Une feuille et ses dimensions."""

    name: str
    n_rows: int
    n_cols: int


def _load(path: Path) -> dict[str, pd.DataFrame]:
    """Lit TOUTES les feuilles sans en-tête : à ce stade on ne sait pas où il est.

    `header=None` est essentiel — laisser pandas deviner l'en-tête ferait disparaître
    la première ligne du classeur, c'est-à-dire précisément celle que l'agent doit
    examiner pour trouver l'ancre.
    """
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object)
    return {str(name): frame for name, frame in sheets.items()}


def list_sheets(path: Path) -> list[SheetInfo]:
    """Noms et dimensions de chaque feuille."""
    return [SheetInfo(name=name, n_rows=len(frame), n_cols=frame.shape[1]) for name, frame in _load(path).items()]


def _cell(value: Any) -> str:
    """Une cellule en texte court. `NaN` devient vide, pas « nan »."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = str(value).strip()
    return text[:CELL_TEXT_LIMIT]


def peek_range(path: Path, sheet: str, first_row: int = 1, first_col: int = 1) -> str:
    """Aperçu TEXTUEL d'une plage, borné à 30×15 cellules.

    Rendu en texte avec les références Excel (« B4 ») et non en DataFrame : l'agent
    doit proposer une plage en notation Excel, et lui montrer des index pandas
    l'obligerait à faire une conversion d'offset — exactement le calcul que personne
    ne refait correctement.
    """
    frames = _load(path)
    if sheet not in frames:
        return f"feuille inconnue : {sheet!r}. Disponibles : {sorted(frames)}"
    frame = frames[sheet]

    rows = frame.iloc[first_row - 1 : first_row - 1 + MAX_PEEK_ROWS, first_col - 1 : first_col - 1 + MAX_PEEK_COLS]
    header = "     " + " | ".join(f"{get_column_letter(first_col + offset):>12}" for offset in range(rows.shape[1]))
    lines = [header]
    for offset, (_, row) in enumerate(rows.iterrows()):
        excel_row = first_row + offset
        cells = " | ".join(f"{_cell(v):>12}" for v in row)
        lines.append(f"{excel_row:>4} {cells}")
    truncated = len(frame) > first_row - 1 + MAX_PEEK_ROWS
    if truncated:
        lines.append(f"… (tronqué à {MAX_PEEK_ROWS} lignes ; la feuille en compte {len(frame)})")
    return "\n".join(lines)


def find_cells(path: Path, sheet: str, pattern: str) -> list[str]:
    """Les cellules dont le TEXTE correspond au motif, en références Excel.

    Recherche insensible à la casse et non ancrée : l'agent cherche « total » sans
    savoir si le classeur écrit « TOTAL », « Total général » ou « sous-total ».
    """
    frames = _load(path)
    if sheet not in frames:
        return [f"feuille inconnue : {sheet!r}"]
    frame = frames[sheet]

    found: list[str] = []
    for row_index, row in enumerate(frame.itertuples(index=False), start=1):
        for col_index, value in enumerate(row, start=1):
            text = _cell(value)
            if text and pattern.lower() in text.lower():
                found.append(f"{get_column_letter(col_index)}{row_index}={text}")
                if len(found) >= MAX_MATCHES:
                    found.append(f"… (tronqué à {MAX_MATCHES} correspondances)")
                    return found
    return found


def describe_types(path: Path, sheet: str, first_row: int, last_row: int) -> dict[str, str]:
    """Typage inféré colonne par colonne sur une plage de lignes.

    Sert à l'agent pour distinguer une ligne d'en-tête (tout en texte) d'une ligne de
    données (des nombres) — c'est le signal le plus fiable pour trouver `first_data_row`.
    """
    frames = _load(path)
    if sheet not in frames:
        return {"erreur": f"feuille inconnue : {sheet!r}"}
    block = frames[sheet].iloc[first_row - 1 : last_row]

    described: dict[str, str] = {}
    for position in range(block.shape[1]):
        column = block.iloc[:, position].dropna()
        letter = get_column_letter(position + 1)
        if column.empty:
            described[letter] = "vide"
        elif all(isinstance(v, int | float) and not isinstance(v, bool) for v in column):
            described[letter] = "numerique"
        else:
            described[letter] = "texte"
    return described


def workbook_summary(path: Path) -> str:
    """Le résumé injecté d'office dans le prompt : feuilles + aperçu de la première.

    Posé d'office plutôt que laissé à l'initiative de l'agent : sans lui, le premier
    tour est TOUJOURS un `list_sheets` suivi d'un `peek_range`. Deux allers-retours
    payés pour une information qu'on pouvait donner gratuitement.
    """
    sheets = list_sheets(path)
    lines = ["Feuilles du classeur :"]
    lines += [f"  - {s.name} ({s.n_rows} lignes × {s.n_cols} colonnes)" for s in sheets]
    if sheets:
        lines.append("")
        lines.append(f"Aperçu de « {sheets[0].name} » :")
        lines.append(peek_range(path, sheets[0].name))
    return "\n".join(lines)
