"""Tables de paramétrage d'un contrôle, stockées avec sa version (Ticket-3129 / Ticket-3140).

Module PUR : lecture d'un classeur Setting, application d'opérations ligne à ligne,
validation et comparaison. Aucune écriture : la sauvegarde passe par `control_store`,
donc chaque changement est une nouvelle version immuable du contrôle.

Les mêmes fonctions valident un classeur importé et une proposition de l'assistant :
il n'existe qu'un seul chemin vers une table enregistrée.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, BinaryIO

import pandas as pd

from app.main_pipeline_control.multisheet import SHEET_FALLBACKS

ACTIVE = "Active"
_FALSE = {"false", "0", "non", "no", "faux"}
_MODES = {"", "FORCE", "CMF/CMFR", "NR/R"}

_BU2 = "eMatch - Business unit 2 - Full name"
_BU3 = "eMatch - Business unit 3 - Full name"
_BU5 = "eMatch - Business unit 5 - Domain name"


@dataclass(frozen=True)
class SheetSpec:
    """Colonnes lues par le contrôle, cellules obligatoires et clé d'unicité d'une ligne."""

    columns: tuple[str, ...]
    required: tuple[str, ...]
    key: tuple[str, ...]
    mode_column: str | None = None


SHEETS: dict[str, SheetSpec] = {
    "DefaultService_BU_Section": SheetSpec(
        columns=(_BU2, _BU3, _BU5, "Section", "Section label", "Service", "Comment", "Financing Tick", "Mode"),
        required=("Service",),
        key=(_BU2, _BU3, _BU5, "Section", "Section label"),
        mode_column="Mode",
    ),
    "Default_EntityService": SheetSpec(
        columns=("Entity", "Followed", "Default Comment", "Default Service", "Mode"),
        required=("Entity", "Default Service"),
        key=("Entity",),
        mode_column="Mode",
    ),
    "Section_Type_NotEligible": SheetSpec(
        columns=("Section type", "Reference source", "Eligible"),
        required=("Eligible",),
        key=("Section type", "Reference source"),
    ),
    "Manager_List_PortoSide": SheetSpec(
        columns=("Manager", "Code_UO", "Label UO", "Long Label"),
        required=("Manager", "Code_UO"),
        key=("Code_UO",),
    ),
}

Tables = dict[str, list[dict[str, str]]]


def _cell(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).strip()


def is_active(row: dict[str, Any]) -> bool:
    return _cell(row.get(ACTIVE, "True")).lower() not in _FALSE


def _normalize_row(spec: SheetSpec, row: dict[str, Any]) -> dict[str, str]:
    """Ne garde que les colonnes lues par le contrôle, en texte, plus l'indicateur Active."""
    clean = {column: _cell(row.get(column)) for column in spec.columns}
    clean[ACTIVE] = "True" if is_active(row) else "False"
    return clean


def normalize(tables: dict[str, Any]) -> Tables:
    """Forme canonique : feuilles connues uniquement, lignes vides retirées."""
    result: Tables = {}
    for sheet, spec in SHEETS.items():
        rows = tables.get(sheet) or []
        clean = [_normalize_row(spec, row) for row in rows if isinstance(row, dict)]
        result[sheet] = [row for row in clean if any(row[column] for column in spec.columns)]
    return result


def read_workbook(file: BinaryIO | str) -> tuple[Tables, list[str]]:
    """Lit les feuilles de paramétrage d'un classeur Setting. Retourne (tables, erreurs)."""
    errors: list[str] = []
    raw: dict[str, Any] = {}
    try:
        book = pd.ExcelFile(file)
    except Exception as error:  # noqa: BLE001 - tout fichier illisible est une erreur de l'appelant
        return normalize({}), [f"Classeur illisible : {error}"]
    for sheet in SHEETS:
        actual = sheet if sheet in book.sheet_names else SHEET_FALLBACKS.get(sheet, sheet)
        if actual not in book.sheet_names:
            errors.append(f"Onglet manquant : {sheet}")
            continue
        frame = book.parse(actual, header=0, dtype=str, keep_default_na=False)
        raw[sheet] = frame.to_dict(orient="records")
    return normalize(raw), errors


def _key(spec: SheetSpec, row: dict[str, str]) -> tuple[str, ...]:
    return tuple(row.get(column, "").upper() for column in spec.key)


def _key_label(spec: SheetSpec, row: dict[str, str]) -> str:
    return " · ".join(f"{column} = {row[column]}" for column in spec.key if row.get(column)) or "(ligne sans critère)"


def validate(tables: Tables) -> list[str]:
    """Erreurs bloquantes : cellule obligatoire vide, ligne sans critère, mode inconnu, doublon contradictoire."""
    errors: list[str] = []
    for sheet, spec in SHEETS.items():
        seen: dict[tuple[str, ...], tuple[str, ...]] = {}
        for number, row in enumerate(tables.get(sheet, []), start=1):
            where = f"{sheet}, ligne {number}"
            for column in spec.required:
                if not row.get(column):
                    errors.append(f"{where} : « {column} » est obligatoire.")
            if not any(row.get(column) for column in spec.key):
                errors.append(f"{where} : aucun critère renseigné ({', '.join(spec.key)}).")
            if spec.mode_column and row.get(spec.mode_column, "").upper() not in _MODES:
                errors.append(f"{where} : mode inconnu « {row[spec.mode_column]} » (attendu : Force, CMF/CMFR ou NR/R).")
            if not is_active(row):
                continue
            # Deux lignes identiques sont sans effet (le classeur métier en contient) ; seules
            # deux lignes de même critère qui se contredisent rendent le résultat ambigu.
            key = _key(spec, row)
            content = tuple(row.get(column, "") for column in spec.columns if column not in spec.key)
            if seen.setdefault(key, content) != content:
                errors.append(f"{where} : {_key_label(spec, row)} est défini deux fois avec des valeurs différentes.")
    return errors


def _matches(row: dict[str, str], match: dict[str, Any]) -> bool:
    return all(row.get(column, "").upper() == _cell(value).upper() for column, value in match.items())


def apply_operations(tables: Tables, operations: list[Any]) -> tuple[Tables, list[str]]:
    """Applique des opérations add / update / deactivate / activate sur une copie des tables.

    Chaque opération vise une feuille ; update, deactivate et activate désignent UNE ligne par
    `match` (colonne → valeur). Zéro ou plusieurs lignes trouvées est une erreur : une
    proposition ambiguë n'est jamais appliquée à moitié.
    """
    result: Tables = {sheet: [dict(row) for row in rows] for sheet, rows in normalize(tables).items()}
    errors: list[str] = []
    for number, operation in enumerate(operations, start=1):
        where = f"Opération {number}"
        if not isinstance(operation, dict):
            errors.append(f"{where} : objet attendu.")
            continue
        sheet, kind = operation.get("sheet"), operation.get("op")
        spec = SHEETS.get(str(sheet))
        if spec is None:
            errors.append(f"{where} : feuille inconnue « {sheet} » (attendu : {', '.join(SHEETS)}).")
            continue
        row = operation.get("row") if isinstance(operation.get("row"), dict) else {}
        match = operation.get("match") if isinstance(operation.get("match"), dict) else {}
        unknown = [column for column in (*row, *match) if column not in spec.columns]
        if unknown:
            errors.append(f"{where} : colonne inconnue dans {sheet} : {', '.join(unknown)}.")
            continue
        if kind == "add":
            result[str(sheet)].append(_normalize_row(spec, row))
            continue
        if kind not in ("update", "deactivate", "activate"):
            errors.append(f"{where} : opération inconnue « {kind} » (attendu : add, update, deactivate, activate).")
            continue
        found = [target for target in result[str(sheet)] if match and _matches(target, match)]
        if len(found) != 1:
            criteria = ", ".join(f"{column} = {value}" for column, value in match.items()) or "un critère vide"
            errors.append(f"{where} : {len(found)} ligne(s) correspondent à « {criteria} » dans {sheet} ; une seule attendue.")
            continue
        if kind == "update":
            found[0].update({column: _cell(value) for column, value in row.items()})
        else:
            found[0][ACTIVE] = "True" if kind == "activate" else "False"
    return result, errors


def diff(before: Tables, after: Tables) -> list[dict[str, Any]]:
    """Écart ligne à ligne, par clé : added, removed ou changed (avec les colonnes modifiées)."""
    changes: list[dict[str, Any]] = []
    old, new = normalize(before), normalize(after)
    for sheet, spec in SHEETS.items():
        old_rows = {_key(spec, row): row for row in old[sheet]}
        new_rows = {_key(spec, row): row for row in new[sheet]}
        for key, row in new_rows.items():
            previous = old_rows.get(key)
            if previous is None:
                changes.append({"sheet": sheet, "change": "added", "key": _key_label(spec, row), "before": None, "after": row})
            elif previous != row:
                columns = [column for column in (*spec.columns, ACTIVE) if previous.get(column) != row.get(column)]
                changes.append(
                    {
                        "sheet": sheet,
                        "change": "changed",
                        "key": _key_label(spec, row),
                        "before": previous,
                        "after": row,
                        "columns": columns,
                    }
                )
        for key, row in old_rows.items():
            if key not in new_rows:
                changes.append({"sheet": sheet, "change": "removed", "key": _key_label(spec, row), "before": row, "after": None})
    return changes


def to_frames(tables: dict[str, Any]) -> dict[str, pd.DataFrame]:
    """Les lignes ACTIVES de chaque feuille, en texte : même forme qu'une lecture du classeur."""
    return {
        sheet: pd.DataFrame(
            [{c: row[c] for c in SHEETS[sheet].columns} for row in rows if is_active(row)], columns=list(SHEETS[sheet].columns)
        )
        for sheet, rows in normalize(tables).items()
    }
