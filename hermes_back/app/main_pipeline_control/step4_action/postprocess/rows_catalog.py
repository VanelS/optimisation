"""Catalogue des colonnes du tableau des lignes d'une exécution. Module PUR.

Le tableau des lignes montre TOUTES les colonnes du résultat d'un contrôle, mais pas dans l'ordre du parquet :
un contrôleur lit d'abord le verdict (statut, règle, détail, jugement), puis la catégorie et son origine, puis
l'écriture elle-même (clé, entité, montant, compte, event code, commentaire), puis son contexte métier, et enfin
le reste. Cet ordre et ces groupes sont décidés ICI, côté serveur et testés, et non par le front (même raison que
`rows_view` : une règle d'affichage portée par le front n'est testée par personne).

Trois groupes sont masqués par défaut parce qu'ils doublent l'information ou ne servent qu'à l'enquête : la
traçabilité étape par étape de la catégorisation, les variantes de département, et la localisation dans le
fichier source. Ils restent consultables et filtrables.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app import config_control as cc

GROUP_ORDER = ("control", "categorization", "entry", "context", "other", "pipeline", "departments", "source")
HIDDEN_BY_DEFAULT = frozenset({"pipeline", "departments", "source"})

# Colonne virtuelle : le jugement COURANT de la ligne (pas celui figé dans le parquet au moment du run).
DISPOSITION = "disposition"
DISPOSITION_VALUES = ("accepted", "rejected", "to_follow", "none")

_CONTROL = (cc.COL_CONTROL_STATUS, cc.COL_CONTROL_RULE, cc.COL_CONTROL_DETAIL, DISPOSITION)
_CATEGORIZATION = (
    "macro_category",
    "submacro_category",
    "categorization_source",
    "macro_resolved_by",
    "submacro_resolved_by",
    "categorization_confidence",
    "categorization_rationale",
    "rule_id",
    "categorization_review_required",
    "categorization_confidence_detail",
)
# Noms tels que les écrivent l'extraction et l'enrichissement OD ; comparés sans casse ni séparateur.
_ENTRY = (
    "Key",
    "Document_Nb",
    "Writing_Ledger_Row_Nb",
    "AlternativeKey",
    "Entity",
    "Entity_ShortName",
    "Amount BaseCcy M€",
    "Net_Amount_Base_Ccy",
    "Base_Ccy",
    "Net_Amount_Transaction_Ccy",
    "Transaction_Ccy",
    "Ccy",
    "FX_Rate",
    "PCI",
    "PCI_Description",
    "Accounting_Event_Code",
    "Accounting_Entry_Comment",
    "Accounting_Date",
    "Posting_Date",
    "Value_Date",
)
_CONTEXT = (
    "Accounting_Application",
    "Management_Application",
    "Desk",
    "Section",
    "Section_Service",
    "Section_T_NT",
    "Department",
    "Activity",
    "BU3_BU5_ShortName",
    "Ledger_Group",
    "Account_Typology",
    "PCI_Classification",
    "eMatch_Product",
    "Perimeter",
    "Location",
    "Is_PCI_Excluded",
    "Exception_Root_Cause",
)
_PIPELINE_PREFIXES = ("rule_", "q1_", "ai_", "preexisting_", "workflow_", "computed_")
_PIPELINE = ("key", "rule_conflict", "macro_conflict", "submacro_conflict", "Macro_Category", "Submacro_Category")
_DEPARTMENT = re.compile(r"^(department|dept)[^a-z0-9]?.+", re.IGNORECASE)
# Le jugement figé au moment du run est remplacé par la colonne virtuelle `disposition`, qui est à jour.
_REPLACED = frozenset({cc.COL_DISPOSITION_JUDGMENT, cc.COL_DISPOSITION_AUTHOR, cc.COL_DISPOSITION_DATE})

# Une colonne dont le nom parle de date et qui ne contient que des entiers dans cette plage est une date Excel
# (nombre de jours depuis le 30/12/1899) : 20000 = 1954, 80000 = 2119.
_EXCEL_DATE_NAME = re.compile(r"(date|_dt$|maturity|echeance|échéance)", re.IGNORECASE)
EXCEL_DATE_MIN = 20000
EXCEL_DATE_MAX = 80000


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    group: str
    kind: str  # text | number | date | bool | status | disposition
    default_visible: bool
    excel_date: bool = False


def _folded(name: str) -> str:
    return re.sub(r"[^a-z0-9€]", "", name.casefold())


_ENTRY_ORDER = {_folded(name): position for position, name in enumerate(_ENTRY)}
_CONTEXT_ORDER = {_folded(name): position for position, name in enumerate(_CONTEXT)}


def kind_of(type_name: str) -> str:
    """Nature d'affichage et de filtre d'une colonne, d'après son type DuckDB."""
    upper = type_name.upper()
    if upper == "BOOLEAN":
        return "bool"
    if upper.startswith(("DATE", "TIMESTAMP")):
        return "date"
    numeric = (
        "TINYINT",
        "SMALLINT",
        "INTEGER",
        "BIGINT",
        "HUGEINT",
        "UTINYINT",
        "USMALLINT",
        "UINTEGER",
        "UBIGINT",
        "FLOAT",
        "DOUBLE",
        "REAL",
    )
    if upper.startswith(numeric) or upper.startswith("DECIMAL"):
        return "number"
    return "text"


def may_be_excel_date(name: str, kind: str) -> bool:
    """Colonne à examiner : un nom de date et un contenu numérique (ou du texte qui en contient)."""
    return kind in ("number", "text") and bool(_EXCEL_DATE_NAME.search(name))


def is_excel_date(minimum: float | None, maximum: float | None, non_null: int, numeric: int, integral: int) -> bool:
    """Toutes les valeurs renseignées sont des entiers dans la plage des dates Excel plausibles."""
    if non_null == 0 or numeric != non_null or integral != non_null or minimum is None or maximum is None:
        return False
    return EXCEL_DATE_MIN <= minimum and maximum <= EXCEL_DATE_MAX


def _group(name: str) -> tuple[str, int]:
    """Groupe d'une colonne et sa position dans le groupe (l'ordre du parquet départage les autres)."""
    folded = _folded(name)
    if name in _CONTROL:
        return "control", _CONTROL.index(name)
    if name in _CATEGORIZATION:
        return "categorization", _CATEGORIZATION.index(name)
    if name.startswith("_") or name == cc.COL_IDENTITY_KEY:
        return "source", 0
    if folded in _ENTRY_ORDER:
        return "entry", _ENTRY_ORDER[folded]
    if folded in _CONTEXT_ORDER:
        return "context", _CONTEXT_ORDER[folded]
    if _DEPARTMENT.match(name):
        return "departments", 0
    if name in _PIPELINE or name.startswith(_PIPELINE_PREFIXES) or name.endswith(("_resolved_by", "_Q1")):
        return "pipeline", 0
    return "other", 0


def build_catalog(schema: Sequence[tuple[str, str]], excel_dates: Iterable[str] = ()) -> list[ColumnInfo]:
    """Colonnes du parquet (nom, type DuckDB) dans l'ordre de lecture, plus la colonne virtuelle du jugement."""
    dates = set(excel_dates)
    entries: list[tuple[int, int, int, ColumnInfo]] = []
    present = [(name, type_name) for name, type_name in schema if name not in _REPLACED]
    if cc.COL_CONTROL_STATUS in {name for name, _ in present}:
        present.append((DISPOSITION, "VARCHAR"))
    for position, (name, type_name) in enumerate(present):
        group, rank = _group(name)
        if name == cc.COL_CONTROL_STATUS:
            kind = "status"
        elif name == DISPOSITION:
            kind = "disposition"
        elif name in dates:
            kind = "date"
        else:
            kind = kind_of(type_name)
        info = ColumnInfo(name, group, kind, group not in HIDDEN_BY_DEFAULT, name in dates)
        entries.append((GROUP_ORDER.index(group), rank, position, info))
    return [info for *_, info in sorted(entries, key=lambda item: item[:3])]
