"""Contrôles de cohérence de l'enrichissement OD, déclarés un par un.

Seule responsabilité : la liste des contrôles et leur statut. Ajouter ou retirer un contrôle, c'est une entrée de
`CHECKS`. La règle de classement (décision du 2026-12-23) : un contrôle est bloquant (`ko`) quand la donnée manquante
peut changer le périmètre ou le résultat de la catégorisation ; sinon il est « à vérifier » (`pending`, non bloquant).

Le statut d'une écriture est donné par les règles de la définition du contrôle d'enrichissement, une donnée
versionnée propre à chaque environnement. `recommended_rules` rend le jeu de règles qui applique cette liste : les
bloquantes d'abord, puisque la première règle qui matche gagne.

Un contrôle est déclaré par ses règles et rien d'autre : ce qu'il retient est ce que le juge trouve avec ces règles
(`rule_predicate`), à la casse et à l'espace près. Le décompte annoncé ne peut donc pas s'écarter du statut jugé.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from app.main_pipeline_control.models.control_params import Rule
from app.main_pipeline_control.step3_process_control.rules import rule_predicate

MISSING = "Missing"
KO = "ko"
PENDING = "pending"

#: Une règle d'un contrôle : (nom dans la définition, mode de composition, conditions).
RuleSpec = tuple[str, str, tuple[dict[str, Any], ...]]


@dataclass(frozen=True)
class Check:
    """Un contrôle : les colonnes qu'il lit, son statut et les règles qui retiennent ses écritures."""

    key: str
    columns: tuple[str, ...]
    status: str
    #: Une écriture est retenue quand l'une de ces règles la retient. Une règle n'a qu'un mode de composition : un
    #: contrôle qui combine « et » et « ou » s'écrit en plusieurs règles, dont le nom commence par sa clé.
    rules: tuple[RuleSpec, ...]


def _missing(key: str, column: str, status: str) -> Check:
    """Contrôle « colonne à Missing »."""
    return Check(key, (column,), status, ((key, "any_of", ({"column": column, "op": "eq", "value": MISSING},)),))


#: Opérateurs qui ne sont pas une personne : les traitements automatiques sont hors du contrôle des quatre yeux.
_NO_HUMAN_OPERATOR = ["", " ", "batch"]


def _four_eyes(suffix: str, validator: dict[str, Any]) -> RuleSpec:
    """Une forme du contrôle des quatre yeux : un opérateur humain, et le validateur dans l'état donné."""
    human = ({"column": "Operator_ID", "op": "not_null"}, {"column": "Operator_ID", "op": "not_in", "value": _NO_HUMAN_OPERATOR})
    return (f"four_eyes_{suffix}", "all_of", (*human, validator))


#: Les contrôles, bloquants d'abord. L'ordre est celui des règles recommandées.
CHECKS: tuple[Check, ...] = (
    _missing("pci_missing", "PCI_Classification", KO),
    _missing("typology_missing", "Account_Typology", KO),
    _missing("department_missing", "Department", KO),
    _missing("bu_missing", "BU3_BU5_ShortName", KO),
    Check("section_not_t", ("Section_T_NT",), KO, (("section_not_t", "any_of", ({"column": "Section_T_NT", "op": "ne", "value": "T"},)),)),
    _missing("entry_type_missing", "Entry_Type", KO),
    _missing("pci_exclusion_missing", "Is_PCI_Excluded", KO),
    Check(
        "typology_not_standard",
        ("Account_Typology",),
        PENDING,
        # Typologie connue : rien ne manque. Le filtre de périmètre garde volontairement ces comptes classés PnL.
        (("typology_not_standard", "none_of", ({"column": "Account_Typology", "op": "in", "value": ["STANDARD", MISSING, ""]},)),),
    ),
    _missing("operator_name_missing", "Operator_Name", PENDING),
    _missing("validator_name_missing", "Validator_Name", PENDING),
    Check(
        "four_eyes",
        ("Operator_ID", "Validator_ID"),
        PENDING,
        # Écriture validée par personne, ou par son opérateur.
        (
            _four_eyes("no_validator", {"column": "Validator_ID", "op": "is_null"}),
            _four_eyes("empty_validator", {"column": "Validator_ID", "op": "in", "value": ["", " "]}),
            _four_eyes("same_person", {"column": "Validator_ID", "op": "col_eq", "other_column": "Operator_ID"}),
        ),
    ),
    _missing("app_description_missing", "Management_Application_Description", PENDING),
)


def _rule(check: Check, spec: RuleSpec) -> dict[str, Any]:
    name, mode, conditions = spec
    return {"name": name, "status": check.status, mode: [dict(condition) for condition in conditions]}


def mask(check: Check, rows: pd.DataFrame) -> pd.Series | None:
    """Écritures retenues par le contrôle, ou `None` quand une colonne qu'il lit manque (contrôle sauté)."""
    if any(column not in rows.columns for column in check.columns):
        return None
    selected = pd.Series(False, index=rows.index)
    for spec in check.rules:
        selected |= rule_predicate(rows, Rule(**_rule(check, spec)))
    return selected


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
    return [_rule(check, spec) for check in CHECKS for spec in check.rules]
