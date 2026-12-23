"""Contrôles de cohérence de l'enrichissement OD, déclarés un par un.

Seule responsabilité : la liste des contrôles et leur statut. Ajouter ou retirer un contrôle, c'est une entrée de
`CHECKS`. La règle de classement (décision du 2026-12-23) : un contrôle est bloquant (`ko`) quand la donnée manquante
peut changer le périmètre ou le résultat de la catégorisation ; sinon il est « à vérifier » (`pending`, non bloquant).

Le statut d'une écriture est donné par les règles de la définition du contrôle d'enrichissement, une donnée
versionnée propre à chaque environnement. `recommended_rules` rend le jeu de règles qui applique cette liste : les
bloquantes d'abord, puisque la première règle qui matche gagne.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pandas as pd

MISSING = "Missing"
KO = "ko"
PENDING = "pending"


def _text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


@dataclass(frozen=True)
class Check:
    """Un contrôle : les colonnes qu'il lit, les écritures qu'il retient, son statut et ses conditions de règle."""

    key: str
    columns: tuple[str, ...]
    status: str
    select: Callable[[pd.DataFrame], pd.Series]
    #: Conditions de la règle équivalente dans une définition de contrôle : (mode de composition, conditions).
    rule: tuple[str, tuple[dict[str, Any], ...]]


def _missing(key: str, column: str, status: str) -> Check:
    """Contrôle « colonne à Missing »."""
    return Check(
        key,
        (column,),
        status,
        lambda rows: _text(rows[column]).eq(MISSING),
        ("any_of", ({"column": column, "op": "eq", "value": MISSING},)),
    )


def _four_eyes(rows: pd.DataFrame) -> pd.Series:
    """Écriture validée par personne ou par son opérateur ; les traitements sans opérateur humain sont hors contrôle."""
    operator, validator = rows["Operator_ID"].fillna("").astype(str), rows["Validator_ID"].fillna("").astype(str)
    return ~operator.isin(["", " ", "batch"]) & (validator.isin(["", " "]) | operator.eq(validator))


#: Les contrôles, bloquants d'abord. L'ordre est celui des règles recommandées.
CHECKS: tuple[Check, ...] = (
    _missing("pci_missing", "PCI_Classification", KO),
    _missing("typology_missing", "Account_Typology", KO),
    _missing("department_missing", "Department", KO),
    _missing("bu_missing", "BU3_BU5_ShortName", KO),
    Check(
        "section_not_t",
        ("Section_T_NT",),
        KO,
        lambda rows: _text(rows["Section_T_NT"]).ne("T"),
        ("any_of", ({"column": "Section_T_NT", "op": "ne", "value": "T"},)),
    ),
    _missing("entry_type_missing", "Entry_Type", KO),
    _missing("pci_exclusion_missing", "Is_PCI_Excluded", KO),
    Check(
        "typology_not_standard",
        ("Account_Typology",),
        PENDING,
        # Typologie connue : rien ne manque. Le filtre de périmètre garde volontairement ces comptes classés PnL.
        lambda rows: ~_text(rows["Account_Typology"]).str.upper().isin(["STANDARD", MISSING.upper(), ""]),
        ("none_of", ({"column": "Account_Typology", "op": "in", "value": ["STANDARD", MISSING, ""]},)),
    ),
    _missing("operator_name_missing", "Operator_Name", PENDING),
    _missing("validator_name_missing", "Validator_Name", PENDING),
    Check(
        "four_eyes",
        ("Operator_ID", "Validator_ID"),
        PENDING,
        _four_eyes,
        (
            "any_of",
            (
                {"column": "Validator_ID", "op": "is_null"},
                {"column": "Validator_ID", "op": "eq", "value": ""},
                {"column": "Validator_ID", "op": "col_eq", "other_column": "Operator_ID"},
            ),
        ),
    ),
    _missing("app_description_missing", "Management_Application_Description", PENDING),
)


def mask(check: Check, rows: pd.DataFrame) -> pd.Series | None:
    """Écritures retenues par le contrôle, ou `None` quand une colonne qu'il lit manque (contrôle sauté)."""
    if any(column not in rows.columns for column in check.columns):
        return None
    return check.select(rows)


def summary(rows: pd.DataFrame) -> list[dict[str, Any]]:
    """Par contrôle évaluable : sa clé, ses colonnes, son statut et son nombre d'écritures. Borné : douze lignes."""
    found = []
    for check in CHECKS:
        selected = mask(check, rows)
        if selected is not None:
            found.append({"key": check.key, "columns": list(check.columns), "status": check.status, "n_rows": int(selected.sum())})
    return found


def recommended_rules() -> list[dict[str, Any]]:
    """Règles de la définition du contrôle d'enrichissement qui appliquent `CHECKS`, bloquantes d'abord."""
    return [
        {"name": check.key, "status": check.status, check.rule[0]: [dict(condition) for condition in check.rule[1]]} for check in CHECKS
    ]
