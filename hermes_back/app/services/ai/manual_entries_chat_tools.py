"""Outils de requête du chatbot contextuel pour les écritures manuelles.

Couvre les deux contrôles de la chaîne OD : ``od_data_generation`` (enrichissement du
fichier OD) et ``manual_entries_categorization`` (catégorisation macro / sous-macro).

Même protocole que ``chat_tool_service`` (section_setting) : le LLM émet un bloc
``<<<TOOL_CALL>>>``, le service exécute l'outil sur le parquet jugé du run et
réinjecte un résultat textuel. Module pur : aucun accès disque, base ou réseau.
Les données qui ne sont pas dans le parquet (suivi de validation, run d'un autre
trimestre) arrivent par des fournisseurs injectés dans ``EntriesToolContext`` ;
l'appelant y porte l'autorisation.

Règles de sûreté :
  - lecture seule ; aucune valeur n'est inventée : une colonne absente est dite absente ;
  - une recherche sans résultat dit toujours où elle a cherché et sur combien de lignes ;
  - l'identité des opérateurs (``Operator_ID``, ``Operator_Name``, ``Validator_ID``) n'est
    jamais exposée : le reste du code la traite comme une projection sensible.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, NamedTuple

import pandas as pd

logger = logging.getLogger(__name__)

CATEGORIZATION_CONTROL_ID = "manual_entries_categorization"
OD_CONTROL_ID = "od_data_generation"
ENTRY_CONTROL_IDS = frozenset({CATEGORIZATION_CONTROL_ID, OD_CONTROL_ID})

MISSING = "Missing"
_NO_RULES = (
    "Cette exécution n'a pas conservé les règles qu'elle a appliquées (pas de capture d'exécution) : "
    "seul le numéro de règle est disponible, pas ses conditions."
)
_MISSING_TOKENS = frozenset({"", "missing", "nan", "none", "<na>", "0x17"})
_MAX_RESULT_ROWS = 100
_MAX_RESULT_CHARS = 12_000
_MAX_DESCRIBED_COLUMNS = 150

# Colonnes source et colonnes calculées (voir manual_entries_categorization.py).
COL_KEY = "Key"
COL_DOCUMENT = "Document_Nb"
COL_ROW = "Writing_Ledger_Row_Nb"
COL_MACRO = "macro_category"
COL_SUBMACRO = "submacro_category"
COL_SOURCE = "categorization_source"
COL_RULE_ID = "rule_id"
COL_ALTERNATIVE_KEY = "AlternativeKey"
COL_DEPARTMENT = "Department"
# Montant converti en millions d'euros par l'enrichissement OD ; à défaut, montant en devise de base.
AMOUNT_EUR_COL = "Amount BaseCcy M€"
AMOUNT_BASE_COL = "Net_Amount_Base_Ccy"

# Identité des opérateurs : jamais projetée vers le modèle (comparaison sans casse ni séparateur).
_SENSITIVE_NORMALIZED = frozenset(
    {
        "operatorid",
        "operatorname",
        "validatorid",
        "validatorname",
        "displayname",
        "displaynameiup",
        "operatornameletter",
        "operatornamenumber",
        "dispositionauthor",
    }
)

_IDENTIFICATION_COLUMNS = (
    COL_KEY,
    "Entity",
    "Entity_ShortName",
    COL_DOCUMENT,
    COL_ROW,
    "Accounting_Application",
    "Management_Application",
    "PCI",
    "Section",
    "Activity",
    "Normative_Code",
    "Entry_Type",
    "Accounting_Ccy",
    "Base_Ccy",
    COL_DEPARTMENT,
)
_AMOUNT_COLUMNS = (AMOUNT_BASE_COL, "Net_Amount_Accounting_Ccy", "FX_Rate", AMOUNT_EUR_COL)
_CATEGORIZATION_COLUMNS = (
    COL_MACRO,
    COL_SUBMACRO,
    COL_SOURCE,
    "rule_id",
    "macro_resolved_by",
    "submacro_resolved_by",
    "categorization_confidence",
    "categorization_confidence_detail",
    "categorization_rationale",
    "rule_conflict",
    "macro_conflict",
    "submacro_conflict",
    "computed_macro_category",
    "computed_submacro_category",
    "preexisting_status",
    "workflow_source",
    "Macro_Category",
    "Submacro_Category",
    "Macro_Category_Q1",
    "Submacro_Category_Q1",
    COL_ALTERNATIVE_KEY,
)
_CONTROL_COLUMNS = ("control_status", "control_rule", "control_detail", "disposition_judgment", "disposition_date")

# Provenance de chaque colonne enrichie, relevée dans od_data_generation.py. L'enrichissement ne
# stocke pas la provenance ligne à ligne : cette table décrit la règle, pas une trace d'exécution.
_ENRICHMENT_STEPS: tuple[dict[str, Any], ...] = (
    {
        "referentiel": "calcul (aucun référentiel)",
        "cle": "Activity",
        "colonnes": ("Section",),
        "regle": "Activity entière si elle commence par « AA », sinon ses caractères 3 à 5.",
    },
    {
        "referentiel": "mapping_app_passage",
        "cle": "Accounting_Application",
        "colonnes": ("Writing_Output_Typology", "Entry_Type"),
        "regle": "Recherche exacte ; Entry_Type vaut « Missing » sans correspondance.",
    },
    {
        "referentiel": "accounts",
        "cle": "PCI",
        "colonnes": (
            "Accouting_PnL_Type",
            "Accounting_Type",
            "Accounting_Result",
            "Accounting_Result_df",
            "eMatch_Product",
            "Account_Typology",
            "Perimeter",
        ),
        "regle": "Recherche exacte sur le code de compte ; Account_Typology vaut « Missing » sans correspondance.",
    },
    {
        "referentiel": "mapping_pci_exception",
        "cle": "PCI",
        "colonnes": ("Exception_root_cause", "Is_PCI_Excluded", "PCI_Classification"),
        "regle": (
            "Exception par compte ; à défaut, PCI_Classification se déduit du premier chiffre du compte "
            "(6 ou 7 : PnL, 9 : Hors bilan, autre chiffre : Bilan, 566 ou non numérique : Missing) et Is_PCI_Excluded vaut False."
        ),
    },
    {
        "referentiel": "fx_rates",
        "cle": "Base_Ccy",
        "colonnes": ("FX_Rate", AMOUNT_EUR_COL),
        "regle": "Taux de la devise de base ; Amount BaseCcy M€ = Net_Amount_Base_Ccy × FX_Rate / 1 000 000.",
    },
    {
        "referentiel": "mapping_user_department",
        "cle": "Operator_ID (non affiché)",
        "colonnes": (COL_DEPARTMENT, "Department_FullName", "Department_SubService", "Department_SubService_FullName"),
        "regle": (
            "Rattachement de l'opérateur, en gardant la date d'ajout la plus récente. Pour une écriture non manuelle "
            "(Entry_Type différent de « Manu. »), Department reprend Management_Application."
        ),
    },
    {
        "referentiel": "mapping_app_description",
        "cle": "Management_Application",
        "colonnes": ("Management_Application_Description",),
        "regle": "Recherche exacte ; « Missing » sans correspondance.",
    },
    {
        "referentiel": "accounting_entities (via perimeters)",
        "cle": "Entity",
        "colonnes": ("Entity_FullName", "Entity_ShortName", "Area"),
        "regle": "Recherche exacte sur l'entité ; « Missing » sans correspondance.",
    },
    {
        "referentiel": "perimeters, excluded_sections, mapping_section_exception",
        "cle": "Section",
        "colonnes": (
            "Section_Service",
            "Division_Manager",
            "Section_Manager",
            "BU3",
            "BU4",
            "BU5",
            "Ref_Ccy",
            "Localisation_Accounting_Closing",
            "Localisation",
            "Is_Section_Result_Excluded",
            "Excluded_Section_Commentary",
            "Section_T_NT",
            "BU3_BU5",
        ),
        "regle": (
            "Recherche exacte sur la section ; mapping_section_exception prime sur perimeters. Section_T_NT vaut T pour "
            "les services CMF / CMFR, NT sinon ou si la section est exclue, Missing si le service est vide."
        ),
    },
    {
        "referentiel": "mapping_bu_agr",
        "cle": "BU3_BU5",
        "colonnes": ("BU3_BU5_ShortName",),
        "regle": "Libellé court de la BU ; « Missing » sans correspondance.",
    },
    {
        "referentiel": "ematch_correction_details",
        "cle": COL_KEY,
        "colonnes": ("Correction_Status_Label", "Correction_Category", "Correction_Type_Detail"),
        "regle": "Recherche sur la clé OD ; « Missing » sans correspondance.",
    },
)

TOOL_CALL_FORMAT = """\
Pour utiliser un outil, insère un bloc au format exact ci-dessous (un seul appel par réponse) :

<<<TOOL_CALL>>>
{"tool": "<nom_outil>", "params": {<paramètres JSON>}}
<<<END_TOOL_CALL>>>
"""

TOOLS_DESCRIPTION = (
    """\
Tu disposes d'outils qui interrogent le jeu de données COMPLET de cette exécution \
(écritures manuelles : enrichissement OD et catégorisation). Le contexte ci-dessus n'est \
qu'un extrait : ne conclus jamais qu'une écriture n'existe pas, et ne donne jamais un \
décompte ou un montant, sans avoir appelé un outil.

"""
    + TOOL_CALL_FORMAT
    + """
Outils disponibles :

1. **trouver_ecriture** — Retrouve une écriture et renvoie son enrichissement, sa catégorisation et son statut de contrôle.
   Paramètres : "identifiant" (clé « document|ligne », ou numéro de document), "ligne" (optionnel, numéro de ligne).
   Les zéros de tête et un suffixe « .0 » sont tolérés. Sans résultat, l'outil dit où il a cherché.

2. **expliquer_enrichissement** — Avec "identifiant" (et "ligne") : pour une écriture, chaque colonne enrichie, le \
référentiel d'origine, la clé de recherche, la valeur obtenue, et les conditions du périmètre. \
Sans paramètre : nombre de valeurs « Missing » par colonne enrichie sur toute l'exécution.

3. **filtrer** — Liste des écritures.
   Paramètres : "filters", "columns" (optionnel), "limit" (défaut 20, max 100), "sort_by", "sort_desc". \
Un tri sur "montant" porte sur la valeur absolue.

4. **compter** — Nombre d'écritures. Paramètres : "filters" (optionnel), "group_by" (optionnel).

5. **agreger** — Par groupe : nombre d'écritures, montant net, montant absolu et part du montant absolu.
   Paramètres : "group_by" (obligatoire), "filters" (optionnel), "sort" ("montant" par défaut, ou "nombre"), "limit" (défaut 30).

6. **couverture** — Part catégorisée en nombre et en montant, par source de catégorisation, et nombre d'écritures \
non catégorisées à traiter pour couvrir une part du montant restant.
   Paramètres : "filters" (optionnel), "seuil_pct" (défaut 80).

7. **suivi_validation** — Avancement de la validation : écritures à traiter, proposées, validées, état de clôture de l'analyse.
   Paramètres : aucun.

8. **comparer_trimestres** — Compare cette exécution à celle d'une autre période : volumes, montants, répartition par \
macro, part de chaque source, clés stables (AlternativeKey) qui ont changé de catégorie.
   Paramètres : "periode" (optionnel, AAAA-MM ou AAAA-MM-JJ) ou "run_id" (optionnel). Sans paramètre : période précédente.

9. **expliquer_regle** — Règle de catégorisation appliquée : ses conditions, la macro et la sous-macro qu'elle attribue, \
et le nombre d'écritures qu'elle a classées. C'est l'outil à utiliser dès qu'on demande « quelle règle » ou « pourquoi cette catégorie ».
   Paramètres : "identifiant" (et "ligne") pour la règle d'une écriture, ou "regle" (numéro) pour une règle donnée. \
Sans paramètre : les règles qui ont classé des écritures dans cette exécution, par nombre décroissant.

10. **decrire** — Colonnes disponibles, type, nombre de valeurs distinctes et de valeurs manquantes. Paramètres : aucun.

Format de "filters" : objet {colonne: valeur}. Une valeur simple cherche le texte contenu, sans tenir compte de la casse. \
Pour un autre test, utilise {"op": ..., "value": ...} avec op parmi eq, ne (texte exact, sans casse), \
gt, gte, lt, lte (numérique), in (liste de valeurs), missing (valeur true ou false : colonne vide ou « Missing »).
Exemples :
{"tool": "trouver_ecriture", "params": {"identifiant": "0004512345", "ligne": "12"}}
{"tool": "expliquer_regle", "params": {"identifiant": "0004512345|12"}}
{"tool": "agreger", "params": {"group_by": "macro_category"}}
{"tool": "filtrer", "params": {"filters": {"macro_category": {"op": "missing", "value": true}}, "sort_by": "montant", "sort_desc": true}}

Règles :
- Les montants additionnent la colonne indiquée dans chaque résultat. Répète toujours l'unité et l'avertissement de devise donnés par l'outil.
- « Missing » signifie qu'aucune valeur n'a été trouvée ; ce n'est pas une catégorie.
- L'identité des opérateurs n'est pas disponible dans ces outils : dis-le si on te la demande.
- Cite le nombre de lignes interrogées quand tu réponds qu'une écriture est introuvable.
"""
)


class ToolInputError(ValueError):
    """Appel d'outil invalide ou sans objet : le message est renvoyé tel quel au modèle."""


@dataclass(frozen=True)
class EntriesToolContext:
    """Jeu de données d'un run et fournisseurs des données externes au parquet.

    ``validation`` : renvoie le suivi de validation du run (voir ``_exec_validation``).
    ``comparison`` : résout un autre run autorisé à partir de ``{"periode": ...}`` ou ``{"run_id": ...}`` et
    renvoie ``(métadonnées, DataFrame)`` ; lève ``ToolInputError`` avec un message affichable sinon.
    ``rules`` : règles de catégorisation réellement appliquées par le run (``effective_rules`` de sa capture),
    None si le run ne les a pas conservées ; ``rules_source`` : ``mapping`` (fichier Excel) ou ``inline``.
    """

    df: pd.DataFrame
    run_id: str
    control_id: str
    control_date: str | None = None
    validation: Callable[[], Mapping[str, Any]] | None = None
    comparison: Callable[[Mapping[str, Any]], tuple[Mapping[str, Any], pd.DataFrame]] | None = None
    rules: tuple[Mapping[str, Any], ...] | None = None
    rules_source: str | None = None


# ---------------------------------------------------------------------------
# Colonnes et valeurs
# ---------------------------------------------------------------------------
def _normalized_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def is_exposed_column(name: object) -> bool:
    """Une colonne est exposée si elle n'est ni technique (préfixe ``_``) ni une identité d'opérateur."""
    return isinstance(name, str) and bool(name) and not name.startswith("_") and _normalized_name(name) not in _SENSITIVE_NORMALIZED


def exposed_columns(df: pd.DataFrame) -> list[str]:
    return [name for name in df.columns if is_exposed_column(name)]


def _text(series: pd.Series) -> pd.Series:
    return series.astype("string").fillna("").str.strip()


def _is_missing(series: pd.Series) -> pd.Series:
    return _text(series).str.lower().isin(_MISSING_TOKENS)


def _cell(value: Any) -> str:
    if value is None or value is pd.NA or value is pd.NaT:
        return ""
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if math.isinf(value):
            return str(value)
        return f"{value:.6f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))
    return str(value).strip()


def _number(value: float, digits: int = 2) -> str:
    return f"{value:,.{digits}f}".replace(",", " ")


def _pct(part: float, total: float) -> str:
    return f"{100.0 * part / total:.1f} %" if total else "n/a"


def _amounts(df: pd.DataFrame) -> tuple[pd.Series, str, str] | None:
    """Série numérique du montant, son libellé d'unité et l'avertissement associé ; None si aucun montant."""
    if AMOUNT_EUR_COL in df.columns:
        values = pd.to_numeric(df[AMOUNT_EUR_COL], errors="coerce")
        if values.notna().any():
            return (
                values.fillna(0.0),
                "M€",
                f"Montants : colonne « {AMOUNT_EUR_COL} », en millions d'euros, convertis au taux du référentiel fx_rates.",
            )
    if AMOUNT_BASE_COL in df.columns:
        values = pd.to_numeric(_text(df[AMOUNT_BASE_COL]).str.replace(",", ".", regex=False), errors="coerce")
        if values.notna().any():
            return (
                values.fillna(0.0),
                "devise de base",
                (
                    f"Montants : colonne « {AMOUNT_BASE_COL} », dans la devise de base de chaque entité, NON convertie. "
                    "Les sommes mélangent des devises si les entités n'ont pas la même devise de base."
                ),
            )
    return None


def _column(df: pd.DataFrame, name: object) -> str:
    """Valide un nom de colonne demandé par le modèle ; « montant » désigne la colonne de montant du run."""
    if not isinstance(name, str) or not name.strip():
        raise ToolInputError("nom de colonne requis")
    name = name.strip()
    if name == "montant":
        return name
    if not is_exposed_column(name):
        raise ToolInputError(f"Colonne non autorisée : {name}")
    if name not in df.columns:
        close = [column for column in exposed_columns(df) if column.casefold() == name.casefold()]
        hint = f" (colonne proche : {close[0]})" if close else ""
        raise ToolInputError(f"Colonne absente du jeu de données : {name}{hint}")
    return name


def _aligned_amounts(base: pd.DataFrame, df: pd.DataFrame) -> tuple[pd.Series, str, str] | None:
    """Montants de ``df``, sous-ensemble de ``base`` : la colonne et l'unité sont choisies une fois, sur tout le run."""
    amounts = _amounts(base)
    if amounts is None:
        return None
    return amounts[0].loc[df.index], amounts[1], amounts[2]


def _series(base: pd.DataFrame, df: pd.DataFrame, name: str) -> pd.Series:
    if name == "montant":
        amounts = _aligned_amounts(base, df)
        if amounts is None:
            raise ToolInputError("Aucune colonne de montant exploitable dans ce jeu de données.")
        return amounts[0]
    return df[name]


_NUMERIC_OPS: dict[str, Callable[[pd.Series, float], pd.Series]] = {
    "gt": lambda series, value: series > value,
    "gte": lambda series, value: series >= value,
    "lt": lambda series, value: series < value,
    "lte": lambda series, value: series <= value,
}


def _apply_filters(df: pd.DataFrame, filters: object) -> pd.DataFrame:
    """Combine les filtres par ET. Une valeur absente ne satisfait jamais un filtre, sauf ``missing``."""
    if filters is None:
        return df
    if not isinstance(filters, dict):
        raise ToolInputError("filters doit être un objet")
    result = df
    for raw_name, spec in filters.items():
        name = _column(result, raw_name)
        series = _series(df, result, name)
        op, value = "contains", spec
        if isinstance(spec, dict):
            if set(spec) != {"op", "value"} or not isinstance(spec["op"], str):
                raise ToolInputError(f'Filtre invalide pour \'{name}\' : attendu {{"op": ..., "value": ...}}')
            op, value = spec["op"], spec["value"]
        if op == "missing":
            if not isinstance(value, bool):
                raise ToolInputError(f"Le filtre missing de '{name}' attend true ou false")
            mask = _is_missing(series) if value else ~_is_missing(series)
        elif op in _NUMERIC_OPS:
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise ToolInputError(f"Valeur numérique requise pour '{name}'")
            try:
                threshold = float(value)
            except ValueError as exc:
                raise ToolInputError(f"Valeur numérique requise pour '{name}'") from exc
            if not math.isfinite(threshold):
                raise ToolInputError(f"Valeur numérique finie requise pour '{name}'")
            numeric = pd.to_numeric(_text(series).str.replace(",", ".", regex=False), errors="coerce")
            mask = _NUMERIC_OPS[op](numeric, threshold) & numeric.notna()
        elif op == "in":
            if not isinstance(value, list) or not value or not all(isinstance(item, (str, int, float)) for item in value):
                raise ToolInputError(f"Le filtre in de '{name}' attend une liste non vide de valeurs")
            mask = _text(series).str.lower().isin({str(item).strip().lower() for item in value})
        elif op in {"eq", "ne", "contains"}:
            if value is None or isinstance(value, (dict, list)):
                raise ToolInputError(f"Valeur de filtre simple requise pour '{name}'")
            wanted = str(value).strip().lower()
            text = _text(series).str.lower()
            if op == "contains":
                mask = text.str.contains(wanted, regex=False)
            else:
                mask = text.eq(wanted) if op == "eq" else text.ne(wanted)
        else:
            raise ToolInputError(f"Opérateur inconnu pour '{name}' : {op}")
        result = result[mask.fillna(False).astype(bool)]
    return result


def _table(df: pd.DataFrame, total: int | None = None) -> str:
    """Tableau texte ; ``total`` est le nombre de lignes avant troncature."""
    if df.empty:
        return "(aucun résultat)"
    headers = [str(name) for name in df.columns]
    lines = [" | ".join(headers), " | ".join("---" for _ in headers)]
    lines.extend(" | ".join(_cell(value) for value in record) for record in df.itertuples(index=False, name=None))
    count = len(df) if total is None else total
    if count > len(df):
        lines.append(f"... (tronqué : {len(df)} lignes affichées sur {count})")
    else:
        lines.append(f"({count} ligne{'s' if count > 1 else ''})")
    return "\n".join(lines)


def _perimeter(context: EntriesToolContext, rows: int | None = None) -> str:
    """Rappel systématique de ce qui a été interrogé."""
    count = len(context.df) if rows is None else rows
    period = f", période {context.control_date}" if context.control_date else ""
    return f"Périmètre interrogé : exécution {context.run_id} du contrôle {context.control_id}{period}, {count} écritures."


# ---------------------------------------------------------------------------
# Recherche d'une écriture
# ---------------------------------------------------------------------------
def _loose(value: object) -> str:
    """Identifiant comparable : sans espaces, sans suffixe « .0 », sans zéros de tête sur les parties numériques."""
    parts = []
    for part in str(value).strip().split("|"):
        part = part.strip()
        if re.fullmatch(r"\d+\.0+", part):
            part = part.split(".")[0]
        if part.isdigit():
            part = part.lstrip("0") or "0"
        parts.append(part.casefold())
    return "|".join(parts)


def _match(df: pd.DataFrame, column: str, wanted: str) -> tuple[pd.Series, bool]:
    """Masque des lignes dont ``column`` vaut ``wanted`` ; le booléen dit si la correspondance est approchée."""
    text = _text(df[column])
    exact = text.eq(wanted)
    if exact.any():
        return exact, False
    return text.map(_loose).eq(_loose(wanted)), True


def find_entries(df: pd.DataFrame, identifier: object, row_number: object = None) -> tuple[pd.DataFrame, bool, list[str]]:
    """Écritures correspondant à un identifiant ; renvoie aussi le caractère approché et les colonnes fouillées."""
    if isinstance(identifier, bool) or not isinstance(identifier, (str, int, float)) or not str(identifier).strip():
        raise ToolInputError("identifiant requis (clé « document|ligne » ou numéro de document)")
    wanted = _cell(identifier) if isinstance(identifier, float) else str(identifier).strip()
    line = None
    if row_number is not None and str(row_number).strip():
        line = _cell(row_number) if isinstance(row_number, float) else str(row_number).strip()
    if "|" in wanted and line is None and COL_KEY not in df.columns:
        wanted, line = (part.strip() for part in wanted.split("|", 1))
    searched: list[str] = []
    candidates = [COL_KEY] if "|" in wanted else [COL_DOCUMENT, COL_KEY]
    if line is not None and "|" not in wanted and COL_KEY in df.columns:
        # Document et ligne fournis séparément : la clé OD les réunit.
        candidates = [COL_DOCUMENT]
    for column in candidates:
        if column not in df.columns:
            continue
        searched.append(column)
        mask, approximate = _match(df, column, wanted)
        if line is not None and column == COL_DOCUMENT and COL_ROW in df.columns:
            if COL_ROW not in searched:
                searched.append(COL_ROW)
            line_mask, line_approximate = _match(df[mask], COL_ROW, line)
            found = df[mask][line_mask]
            approximate = approximate or line_approximate
        else:
            found = df[mask]
        if not found.empty:
            return found, approximate, searched
    return df.iloc[0:0], False, searched


def _not_found(context: EntriesToolContext, identifier: object, row_number: object, searched: list[str]) -> str:
    label = str(identifier).strip() + (f", ligne {str(row_number).strip()}" if row_number is not None and str(row_number).strip() else "")
    where = " et ".join(searched) if searched else "aucune colonne d'identifiant (Key, Document_Nb) n'existe dans ce jeu de données"
    lines = [
        f"Aucune écriture trouvée pour « {label} ».",
        f"Colonnes fouillées : {where}. Comparaison exacte puis sans zéros de tête ni suffixe « .0 ».",
        _perimeter(context),
    ]
    if context.control_id == CATEGORIZATION_CONTROL_ID and COL_DEPARTMENT in context.df.columns:
        lines.append(
            "Ce jeu ne contient que les écritures du périmètre FDI (Department = FDI) : une écriture d'un autre département, "
            "ou d'une autre période, n'y figure pas."
        )
    return "\n".join(lines)


def _fields(row: pd.Series, columns: tuple[str, ...] | list[str]) -> list[str]:
    return [f"  {name} : {_cell(row[name]) or '(vide)'}" for name in columns if name in row.index and is_exposed_column(name)]


def _entry_block(row: pd.Series) -> str:
    sections = (
        ("Identification", _IDENTIFICATION_COLUMNS),
        ("Montants", _AMOUNT_COLUMNS),
        ("Catégorisation", _CATEGORIZATION_COLUMNS),
        ("Contrôle", _CONTROL_COLUMNS),
    )
    lines: list[str] = []
    for title, columns in sections:
        fields = _fields(row, columns)
        if fields:
            lines.append(f"{title} :")
            lines.extend(fields)
    return "\n".join(lines)


def _exec_find(context: EntriesToolContext, params: dict) -> str:
    found, approximate, searched = find_entries(context.df, params.get("identifiant"), params.get("ligne"))
    if found.empty:
        return _not_found(context, params.get("identifiant"), params.get("ligne"), searched)
    lines = [f"{len(found)} écriture{'s' if len(found) > 1 else ''} trouvée{'s' if len(found) > 1 else ''}."]
    if approximate:
        lines.append("Correspondance approchée : l'identifiant ne correspond qu'après retrait des zéros de tête ou d'un suffixe « .0 ».")
    if len(found) > 3:
        columns = [
            name for name in (COL_KEY, COL_DOCUMENT, COL_ROW, "Entity", COL_MACRO, COL_SUBMACRO, COL_SOURCE) if name in found.columns
        ]
        lines.append("Plusieurs lignes : précise le paramètre « ligne » pour obtenir le détail.")
        lines.append(_table(found[columns].head(20), total=len(found)))
    else:
        for _, row in found.iterrows():
            lines.append("")
            lines.append(_entry_block(row))
        if len(found) == 1 and context.control_id == CATEGORIZATION_CONTROL_ID and COL_RULE_ID in found.columns:
            lines.append("Règle de catégorisation :")
            lines.extend(_entry_rule_lines(context, found.iloc[0]))
    lines.append("")
    lines.append(_perimeter(context))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Enrichissement OD
# ---------------------------------------------------------------------------
def _scope_checks(row: pd.Series) -> list[str]:
    """Conditions du filtre de synthèse OD, évaluées sur les colonnes présentes."""

    def value(name: str) -> str | None:
        return _cell(row[name]) if name in row.index else None

    checks: list[str] = []

    def check(label: str, name: str, passed: Callable[[str], bool]) -> None:
        current = value(name)
        if current is None:
            checks.append(f"  {label} : colonne {name} absente, non vérifiable")
        else:
            checks.append(f"  {label} : {name} = {current or '(vide)'} → {'respectée' if passed(current) else 'NON respectée'}")

    check("Section de trading (différente de NT)", "Section_T_NT", lambda text: text != "NT")
    check("Compte non exclu", "Is_PCI_Excluded", lambda text: text != "True")
    check("Code normatif hors INT et LOC", "Normative_Code", lambda text: text not in {"INT", "LOC"})
    check("Écriture non automatique", "Entry_Type", lambda text: text != "Auto.")
    classification, typology = value("PCI_Classification"), value("Account_Typology")
    if classification is None or typology is None:
        checks.append("  Compte de résultat ou typologie standard : colonnes absentes, non vérifiable")
    else:
        passed = classification == "PnL" or typology in {"STANDARD", MISSING}
        checks.append(
            f"  Compte de résultat ou typologie standard : PCI_Classification = {classification}, Account_Typology = {typology} "
            f"→ {'respectée' if passed else 'NON respectée'}"
        )
    checks.append("  Entité dans la liste des entités de synthèse du contrôle : non vérifiable ici (liste portée par le paramétrage).")
    department = value(COL_DEPARTMENT)
    if department is not None:
        in_fdi = department.upper() == "FDI"
        checks.append(
            f"  Périmètre de catégorisation FDI : Department = {department or '(vide)'} → {'dans le périmètre' if in_fdi else 'hors périmètre'}"
        )
    return checks


def _exec_enrichment(context: EntriesToolContext, params: dict) -> str:
    df = context.df
    if params.get("identifiant") is None:
        lines = ["Valeurs « Missing » (aucune correspondance) et valeurs vides par colonne enrichie, sur toute l'exécution :"]
        total = len(df)
        for step in _ENRICHMENT_STEPS:
            for name in step["colonnes"]:
                if name in df.columns and is_exposed_column(name):
                    text = _text(df[name])
                    unmatched, empty = int(text.str.casefold().eq(MISSING.casefold()).sum()), int(text.eq("").sum())
                    lines.append(
                        f"  {name} (référentiel {step['referentiel']}, clé {step['cle']}) : "
                        f"{unmatched} Missing ({_pct(unmatched, total)}), {empty} vides, sur {total}"
                    )
        if len(lines) == 1:
            lines.append("  aucune colonne enrichie connue n'est présente dans ce jeu de données.")
        lines.append('Pour lister les écritures concernées : outil filtrer avec {"<colonne>": {"op": "missing", "value": true}}.')
        lines.append(_perimeter(context))
        return "\n".join(lines)
    found, approximate, searched = find_entries(df, params.get("identifiant"), params.get("ligne"))
    if found.empty:
        return _not_found(context, params.get("identifiant"), params.get("ligne"), searched)
    if len(found) > 1:
        columns = [name for name in (COL_KEY, COL_DOCUMENT, COL_ROW, "Entity") if name in found.columns]
        return (
            f"{len(found)} écritures correspondent : précise le paramètre « ligne ».\n"
            + _table(found[columns].head(20), total=len(found))
            + "\n"
            + _perimeter(context)
        )
    row = found.iloc[0]
    lines = [f"Enrichissement de l'écriture {_cell(row[COL_KEY]) if COL_KEY in row.index else str(params.get('identifiant')).strip()} :"]
    if approximate:
        lines.append("Correspondance approchée sur l'identifiant (zéros de tête ou suffixe « .0 »).")
    for step in _ENRICHMENT_STEPS:
        present = [name for name in step["colonnes"] if name in row.index and is_exposed_column(name)]
        if not present:
            continue
        key = step["cle"].split(" ")[0]
        key_value = f" = {_cell(row[key]) or '(vide)'}" if key in row.index and is_exposed_column(key) else ""
        lines.append(f"- Référentiel {step['referentiel']}, clé {step['cle']}{key_value}")
        for name in present:
            current = _cell(row[name])
            flag = "  ← aucune correspondance" if current.casefold() == MISSING.casefold() else ""
            lines.append(f"    {name} : {current or '(vide)'}{flag}")
        lines.append(f"    Règle : {step['regle']}")
    lines.append("Conditions du périmètre :")
    lines.extend(_scope_checks(row))
    lines.append(
        "Limite : la provenance décrit la règle d'enrichissement du code. L'exécution ne conserve pas la ligne du référentiel "
        "qui a servi, ni l'identité de l'opérateur."
    )
    lines.append(_perimeter(context))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Filtrer, compter, agréger, décrire
# ---------------------------------------------------------------------------
def _limit(params: dict, default: int) -> int:
    raw = params.get("limit", default)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ToolInputError("limit doit être un entier positif")
    return min(raw, _MAX_RESULT_ROWS)


def _exec_filter(context: EntriesToolContext, params: dict) -> str:
    result = _apply_filters(context.df, params.get("filters"))
    total = len(result)
    limit = _limit(params, 20)
    sort_by = params.get("sort_by")
    if sort_by is not None:
        name = _column(result, sort_by)
        order = _series(context.df, result, name)
        if name == "montant":
            order = order.abs()  # « les plus gros montants » : un débit et un crédit de même taille pèsent autant
        else:
            numeric = pd.to_numeric(_text(order).str.replace(",", ".", regex=False), errors="coerce")
            order = numeric if numeric.notna().any() else _text(order)
        result = result.loc[order.sort_values(ascending=not bool(params.get("sort_desc", False)), na_position="last", kind="stable").index]
    requested = params.get("columns")
    if requested is not None:
        if not isinstance(requested, list) or not requested:
            raise ToolInputError("columns doit être une liste non vide")
        columns = [_column(result, name) for name in requested]
    else:
        defaults = (COL_KEY, "Entity", "PCI", "Section", COL_DEPARTMENT, COL_MACRO, COL_SUBMACRO, COL_SOURCE, "control_status")
        columns = [name for name in defaults if name in result.columns] or exposed_columns(result)[:6]
        if _amounts(context.df) is not None:
            columns.append("montant")
    page = result.head(limit)
    shown = pd.DataFrame({name: _series(context.df, page, name) for name in dict.fromkeys(columns)})
    lines = [_table(shown, total=total)]
    amounts = _amounts(context.df)
    if "montant" in shown.columns and amounts is not None:
        lines.append(amounts[2])
    lines.append(_perimeter(context))
    return "\n".join(lines)


def _exec_count(context: EntriesToolContext, params: dict) -> str:
    result = _apply_filters(context.df, params.get("filters"))
    group_by = params.get("group_by")
    if group_by is None:
        return f"Nombre d'écritures : {len(result)}\n{_perimeter(context)}"
    name = _column(result, group_by)
    if name == "montant":
        raise ToolInputError("group_by ne peut pas être le montant")
    counts = _text(result[name]).replace("", "(vide)").value_counts()
    lines = [f"Comptage par {name} ({len(counts)} valeurs distinctes) :"]
    lines.extend(f"  {value} : {count}" for value, count in counts.head(_MAX_RESULT_ROWS).items())
    if len(counts) > _MAX_RESULT_ROWS:
        lines.append(f"  ... ({len(counts) - _MAX_RESULT_ROWS} autres valeurs)")
    lines.append(f"Total : {len(result)}")
    lines.append(_perimeter(context))
    return "\n".join(lines)


class _Group(NamedTuple):
    groupe: str
    nombre: int
    net: float
    absolu: float


def _grouped(df: pd.DataFrame, name: str, amounts: tuple[pd.Series, str, str] | None, *, by: str = "nombre") -> list[_Group]:
    """Nombre, montant net et montant absolu par valeur de ``name`` (montants nuls sans colonne de montant)."""
    values = amounts[0] if amounts is not None else pd.Series(0.0, index=df.index)
    frame = pd.DataFrame({"groupe": _text(df[name]).replace("", "(vide)"), "net": values, "absolu": values.abs()})
    table = frame.groupby("groupe", sort=False).agg(nombre=("net", "size"), net=("net", "sum"), absolu=("absolu", "sum"))
    groups = [
        _Group(str(label), int(count), float(net), float(absolute))
        for label, count, net, absolute in zip(table.index, table["nombre"], table["net"], table["absolu"], strict=True)
    ]
    # Tri décroissant sur le critère, puis alphabétique : l'ordre est déterministe.
    return sorted(groups, key=lambda group: (-(group.absolu if by == "absolu" else group.nombre), group.groupe))


def _exec_aggregate(context: EntriesToolContext, params: dict) -> str:
    result = _apply_filters(context.df, params.get("filters"))
    name = _column(result, params.get("group_by"))
    if name == "montant":
        raise ToolInputError("group_by ne peut pas être le montant")
    sort = params.get("sort", "montant")
    if sort not in {"montant", "nombre"}:
        raise ToolInputError("sort vaut « montant » ou « nombre »")
    limit = _limit(params, 30)
    amounts = _aligned_amounts(context.df, result)
    grouped = _grouped(result, name, amounts, by="absolu" if sort == "montant" and amounts is not None else "nombre")
    total_rows, total_abs, total_net = len(result), sum(group.absolu for group in grouped), sum(group.net for group in grouped)
    lines = [f"Répartition par {name} ({len(grouped)} groupes) :"]
    for record in grouped[:limit]:
        line = f"  {record.groupe} : {record.nombre} écritures ({_pct(record.nombre, total_rows)})"
        if amounts is not None:
            line += f", net {_number(record.net)} {amounts[1]}, absolu {_number(record.absolu)} {amounts[1]} ({_pct(record.absolu, total_abs)} du montant absolu)"
        lines.append(line)
    if len(grouped) > limit:
        lines.append(f"  ... ({len(grouped) - limit} autres groupes non affichés)")
    total = f"Total : {total_rows} écritures"
    if amounts is not None:
        total += f", net {_number(total_net)} {amounts[1]}, absolu {_number(total_abs)} {amounts[1]}"
        lines.extend([total, amounts[2]])
    else:
        lines.extend([total, "Aucune colonne de montant exploitable : répartition en nombre uniquement."])
    lines.append(_perimeter(context))
    return "\n".join(lines)


def _exec_describe(context: EntriesToolContext) -> str:
    df = context.df
    columns = exposed_columns(df)
    lines = [f"Jeu de données : {len(df)} écritures, {len(columns)} colonnes exposées.", "Colonnes :"]
    for name in columns[:_MAX_DESCRIBED_COLUMNS]:
        distinct = int(_text(df[name]).nunique())
        lines.append(f"  - {name} ({df[name].dtype}, {distinct} valeurs distinctes, {int(_is_missing(df[name]).sum())} vides ou Missing)")
    if len(columns) > _MAX_DESCRIBED_COLUMNS:
        lines.append(f"  ... ({len(columns) - _MAX_DESCRIBED_COLUMNS} autres colonnes)")
    amounts = _amounts(df)
    lines.append(amounts[2] if amounts is not None else "Aucune colonne de montant exploitable.")
    lines.append(_perimeter(context))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Couverture de la catégorisation
# ---------------------------------------------------------------------------
def _require_categorization(df: pd.DataFrame) -> None:
    if COL_MACRO not in df.columns or COL_SUBMACRO not in df.columns:
        raise ToolInputError(
            "Ce jeu de données ne porte pas de catégorisation (colonnes macro_category / submacro_category absentes) : "
            "l'outil ne s'applique qu'à une exécution de manual_entries_categorization."
        )


def _exec_coverage(context: EntriesToolContext, params: dict) -> str:
    result = _apply_filters(context.df, params.get("filters"))
    _require_categorization(result)
    threshold = params.get("seuil_pct", 80)
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 0 < threshold <= 100:
        raise ToolInputError("seuil_pct doit être un nombre entre 0 et 100")
    total = len(result)
    if total == 0:
        return f"Aucune écriture ne correspond aux filtres.\n{_perimeter(context)}"
    no_macro, no_submacro = _is_missing(result[COL_MACRO]), _is_missing(result[COL_SUBMACRO])
    states = {
        "Macro et sous-macro attribuées": ~no_macro & ~no_submacro,
        "Macro attribuée, sous-macro manquante": ~no_macro & no_submacro,
        "Non catégorisées (macro manquante)": no_macro,
    }
    amounts = _aligned_amounts(context.df, result)
    absolute = amounts[0].abs() if amounts is not None else None
    total_abs = float(absolute.sum()) if absolute is not None else 0.0
    lines = [f"Couverture de la catégorisation sur {total} écritures :"]
    for label, mask in states.items():
        line = f"  {label} : {int(mask.sum())} ({_pct(int(mask.sum()), total)} du nombre)"
        if absolute is not None and amounts is not None:
            part = float(absolute[mask].sum())
            line += f", {_number(part)} {amounts[1]} en montant absolu ({_pct(part, total_abs)} du montant)"
        lines.append(line)
    if COL_SOURCE in result.columns:
        lines.append("Par source de catégorisation :")
        for record in _grouped(result, COL_SOURCE, amounts):
            line = f"  {record.groupe} : {record.nombre} ({_pct(record.nombre, total)} du nombre)"
            if amounts is not None:
                line += f", {_number(record.absolu)} {amounts[1]} ({_pct(record.absolu, total_abs)} du montant)"
            lines.append(line)
    if absolute is not None and amounts is not None and no_macro.any():
        remaining = absolute[no_macro].sort_values(ascending=False, kind="stable")
        remaining_total = float(remaining.sum())
        if remaining_total > 0:
            needed = int((remaining.cumsum() < remaining_total * float(threshold) / 100.0).sum()) + 1
            needed = min(needed, len(remaining))
            lines.append(
                f"Reste à catégoriser : {len(remaining)} écritures pour {_number(remaining_total)} {amounts[1]}. "
                f"Par montant décroissant, traiter {needed} écriture{'s' if needed > 1 else ''} couvre "
                f"{_pct(float(remaining.head(needed).sum()), remaining_total)} de ce reste (seuil demandé : {threshold:g} %)."
            )
            top = result.loc[remaining.head(5).index]
            shown = pd.DataFrame({name: top[name] for name in (COL_KEY, "Entity", "PCI", "Section") if name in top.columns})
            shown["montant_absolu"] = remaining.head(5)
            lines.append("Plus gros montants non catégorisés :")
            lines.append(_table(shown, total=len(remaining)))
    if amounts is not None:
        lines.append(amounts[2])
        lines.append("Couvert ne veut pas dire juste : ces chiffres ne mesurent pas l'exactitude des catégories attribuées.")
    else:
        lines.append("Aucune colonne de montant exploitable : couverture en nombre uniquement.")
    lines.append(_perimeter(context))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Suivi de validation
# ---------------------------------------------------------------------------
_STATUS_LABELS = {"new": "À traiter", "to_follow": "Proposées (en attente de décision)", "accepted": "Validées", "rejected": "Rejetées"}


def _exec_validation(context: EntriesToolContext) -> str:
    if context.control_id != CATEGORIZATION_CONTROL_ID or context.validation is None:
        return "Le suivi de validation n'existe que pour une exécution de manual_entries_categorization."
    data = context.validation()
    if not data.get("available"):
        reason = data.get("reason") or "source d'évaluation absente"
        return f"Suivi de validation indisponible pour cette exécution : {reason}."
    total = int(data.get("total", 0))
    counts = data.get("counts") or {}
    lines = [f"Suivi de validation de l'exécution {context.run_id} : {total} écritures évaluables."]
    for status, label in _STATUS_LABELS.items():
        count = int(counts.get(status, 0))
        lines.append(f"  {label} : {count} ({_pct(count, total)})")
    rate = data.get("modified_rate")
    if rate is not None:
        lines.append(f"  Part des écritures évaluées dont la catégorie a été modifiée : {100.0 * float(rate):.1f} %")
    analysis = data.get("analysis") or {}
    if analysis:
        closed = analysis.get("status") == "cloturee"
        detail = f" le {analysis.get('closed_at')}" if closed and analysis.get("closed_at") else ""
        lines.append(f"Analyse : {'clôturée' + detail if closed else 'ouverte'}.")
    by_actor = data.get("by_actor")
    if by_actor is None:
        lines.append("Détail par valideur : réservé aux profils manager et administrateur.")
    elif by_actor:
        lines.append("Décisions enregistrées par valideur :")
        lines.extend(f"  {item['name']} : {int(item['count'])}" for item in by_actor[:_MAX_RESULT_ROWS])
    else:
        lines.append("Aucune décision de validation enregistrée.")
    lines.append("Limite : le montant par état de validation n'est pas calculé par cet outil.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Comparaison entre deux périodes
# ---------------------------------------------------------------------------
def _distribution(df: pd.DataFrame, name: str) -> dict[str, tuple[int, float]]:
    if name not in df.columns:
        return {}
    return {record.groupe: (record.nombre, record.absolu) for record in _grouped(df, name, _amounts(df))}


def _stable_pairs(df: pd.DataFrame) -> dict[str, frozenset[str]]:
    """Catégories attribuées par clé stable, hors valeurs manquantes."""
    if not {COL_ALTERNATIVE_KEY, COL_MACRO, COL_SUBMACRO}.issubset(df.columns):
        return {}
    keyed = df.loc[~_is_missing(df[COL_ALTERNATIVE_KEY]) & ~_is_missing(df[COL_MACRO])]
    pairs = _text(keyed[COL_MACRO]) + " / " + _text(keyed[COL_SUBMACRO])
    return {str(key): frozenset(values) for key, values in pairs.groupby(_text(keyed[COL_ALTERNATIVE_KEY])).unique().items()}


def _exec_compare(context: EntriesToolContext, params: dict) -> str:
    if context.comparison is None:
        return "La comparaison entre périodes n'est pas disponible pour cette exécution."
    reference = {key: params[key] for key in ("periode", "run_id") if params.get(key) is not None}
    if len(reference) > 1 or any(not isinstance(value, str) or not value.strip() for value in reference.values()):
        raise ToolInputError("indique soit « periode », soit « run_id », sous forme de texte")
    meta, other = context.comparison(reference)
    current = context.df
    here = f"{context.control_date or 'période inconnue'} (exécution {context.run_id})"
    there = f"{meta.get('control_date') or 'période inconnue'} (exécution {meta.get('run_id')})"
    lines = [f"Comparaison : A = {here} ; B = {there}."]
    if context.control_date and meta.get("control_date") == context.control_date:
        lines.append(
            "Attention : les deux exécutions portent la même période. Pour deux runs d'un même trimestre, le mode audit compare ligne à ligne."
        )
    amounts_a, amounts_b = _amounts(current), _amounts(other)
    comparable = amounts_a is not None and amounts_b is not None and amounts_a[1] == amounts_b[1]
    volume = f"Volume : A = {len(current)} écritures, B = {len(other)} écritures (écart {len(current) - len(other):+d})."
    lines.append(volume)
    if comparable and amounts_a is not None and amounts_b is not None:
        abs_a, abs_b = float(amounts_a[0].abs().sum()), float(amounts_b[0].abs().sum())
        lines.append(
            f"Montant absolu : A = {_number(abs_a)} {amounts_a[1]}, B = {_number(abs_b)} {amounts_a[1]} (écart {_number(abs_a - abs_b)})."
        )
    else:
        lines.append("Montants non comparés : la colonne de montant n'est pas la même dans les deux exécutions.")
    for name, title in ((COL_MACRO, "Répartition par macro"), (COL_SOURCE, "Répartition par source de catégorisation")):
        dist_a, dist_b = _distribution(current, name), _distribution(other, name)
        if not dist_a or not dist_b:
            lines.append(f"{title} : colonne {name} absente d'au moins une des deux exécutions.")
            continue
        lines.append(f"{title} (nombre et part du nombre) :")
        ordered = sorted(
            set(dist_a) | set(dist_b), key=lambda group: (-max(dist_a.get(group, (0, 0.0))[0], dist_b.get(group, (0, 0.0))[0]), group)
        )
        for group in ordered[:40]:
            count_a, count_b = dist_a.get(group, (0, 0.0))[0], dist_b.get(group, (0, 0.0))[0]
            lines.append(
                f"  {group} : A = {count_a} ({_pct(count_a, len(current))}), B = {count_b} ({_pct(count_b, len(other))}), écart {count_a - count_b:+d}"
            )
        if len(ordered) > 40:
            lines.append(f"  ... ({len(ordered) - 40} autres valeurs)")
    pairs_a, pairs_b = _stable_pairs(current), _stable_pairs(other)
    if pairs_a and pairs_b:
        shared = sorted(set(pairs_a) & set(pairs_b))
        changed = [key for key in shared if pairs_a[key] != pairs_b[key]]
        lines.append(
            f"Clés stables ({COL_ALTERNATIVE_KEY}) catégorisées : {len(pairs_a)} en A, {len(pairs_b)} en B, {len(shared)} communes, "
            f"dont {len(changed)} avec une catégorie différente."
        )
        for key in changed[:20]:
            lines.append(f"  {key} : A = {', '.join(sorted(pairs_a[key]))} ; B = {', '.join(sorted(pairs_b[key]))}")
        if len(changed) > 20:
            lines.append(f"  ... ({len(changed) - 20} autres clés)")
    else:
        lines.append(f"Clés stables : colonne {COL_ALTERNATIVE_KEY} ou catégories absentes d'au moins une des deux exécutions.")
    lines.append(
        "Les écritures changent d'une période à l'autre : la comparaison porte sur des agrégats et sur la clé stable, jamais ligne à ligne."
    )
    if comparable and amounts_a is not None:
        lines.append(amounts_a[2])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Règles de catégorisation
# ---------------------------------------------------------------------------
_LEGACY_OPERATORS = {"eq": "=", "neq": "<>", "in": "in", "not_in": "not in"}
_RULE_ASSIGNMENT_FIELDS = ("macro_assignment_expression", "submacro_assignment_expression")
_MAX_RULE_TEXT = 1_500
_MASKED_CONDITION = "(condition sur l'identité d'un opérateur : masquée)"


def _literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return "null" if value is None else str(value)


def _expression_columns(node: Any) -> set[str]:
    """Colonnes référencées par un AST d'expression (parcours itératif : l'AST vient d'un fichier de paramétrage)."""
    columns: set[str] = set()
    pending = [node]
    while pending:
        current = pending.pop()
        if isinstance(current, dict):
            if current.get("type") == "column" and isinstance(current.get("value"), str):
                columns.add(current["value"])
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)
    return columns


# Priorités de ``easymorph_expression`` : un opérande de priorité plus faible que son parent est mis entre parenthèses.
_OPERATOR_PRECEDENCE = {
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
_ATOM_PRECEDENCE = 100


def _expression_precedence(node: Any) -> int:
    if isinstance(node, dict) and node.get("type") == "binary":
        return _OPERATOR_PRECEDENCE.get(str(node.get("op")), 0)
    if isinstance(node, dict) and node.get("type") == "membership":
        return 40
    return _ATOM_PRECEDENCE


def _render_expression(node: Any, depth: int = 0) -> str:
    """Réécrit un AST ``easymorph_expression`` en formule lisible. Un nœud inconnu est signalé, jamais deviné."""
    if not isinstance(node, dict) or depth > 64:
        return "(expression non affichable)"
    kind = node.get("type")
    if kind == "literal":
        return _literal(node.get("value"))
    if kind == "column":
        return f"[{node.get('value')}]"
    if kind == "identifier":
        return str(node.get("name"))
    if kind == "unary":
        operand = _render_expression(node.get("operand"), depth + 1)
        return f"not ({operand})" if node.get("op") == "not" else f"{node.get('op')}{operand}"
    if kind == "binary":
        level = _OPERATOR_PRECEDENCE.get(str(node.get("op")), 0)
        parts = []
        for side, child in enumerate((node.get("left"), node.get("right"))):
            text = _render_expression(child, depth + 1)
            child_level = _expression_precedence(child)
            # Parenthèses seulement quand la priorité des opérateurs ne suffit pas à lire la formule sans ambiguïté.
            parts.append(f"({text})" if child_level < level or (side == 1 and child_level == level) else text)
        return f"{parts[0]} {node.get('op')} {parts[1]}"
    if kind == "membership":
        raw_items = node.get("items")
        items: list[Any] = raw_items if isinstance(raw_items, list) else []
        return f"{_render_expression(node.get('value'), depth + 1)} in ({', '.join(_render_expression(item, depth + 1) for item in items)})"
    if kind == "call":
        raw_args = node.get("args")
        args: list[Any] = raw_args if isinstance(raw_args, list) else []
        return f"{node.get('name')}({', '.join(_render_expression(arg, depth + 1) for arg in args)})"
    return "(expression non affichable)"


def _condition_columns(condition: Mapping[str, Any]) -> set[str]:
    if "expression" in condition:
        return _expression_columns(condition.get("expression"))
    return {condition["column"]} if isinstance(condition.get("column"), str) else set()


def _render_condition(condition: Any) -> str:
    """Une condition de règle : forme historique ``{column, op, value}`` ou expression ``expression_v1``."""
    if not isinstance(condition, dict):
        return "(condition non affichable)"
    if any(not is_exposed_column(name) for name in _condition_columns(condition)):
        return _MASKED_CONDITION
    if "expression" in condition:
        text = _render_expression(condition.get("expression"))
    else:
        column, op, value = f"[{condition.get('column')}]", condition.get("op"), condition.get("value")
        if op in ("in", "not_in") and isinstance(value, list):
            text = f"{column} {_LEGACY_OPERATORS[op]} ({', '.join(_literal(item) for item in value)})"
        elif op in ("eq", "neq"):
            text = (
                f"{column} {_LEGACY_OPERATORS[op]} {_literal(value)}"
                if value != ""
                else f"{column} est {'vide' if op == 'eq' else 'renseignée'}"
            )
        elif op == "contains":
            text = f"{column} contient {_literal(value)} (sans tenir compte de la casse)"
        elif op == "starts_with":
            text = f"{column} commence par {_literal(value)}"
        else:
            return "(condition non affichable)"
    return text if len(text) <= _MAX_RULE_TEXT else text[:_MAX_RULE_TEXT] + " ... (formule tronquée)"


def _render_assignment(value: Any) -> str:
    """Catégorie attribuée : valeur fixe, ou formule quand elle dépend des colonnes de l'écriture."""
    if not isinstance(value, str) or not value.strip():
        return "(aucune)"
    if value.startswith("{expression_v1:") and value.endswith("}"):
        try:
            ast = json.loads(value[len("{expression_v1:") : -1])
        except (ValueError, RecursionError):
            return "formule non affichable"
        if any(not is_exposed_column(name) for name in _expression_columns(ast)):
            return "formule masquée (identité d'un opérateur)"
        return "formule : " + _render_expression(ast)
    if value.startswith("{dynamic:") and value.endswith("}"):
        source = value[len("{dynamic:") : -1].strip()
        if any(not is_exposed_column(name) for name in re.findall(r"\[([^\]]+)\]", source)):
            return "formule masquée (identité d'un opérateur)"
        return "formule : " + source
    return value


def _rule_number(value: Any) -> int | None:
    """Numéro de règle lisible depuis une cellule (Int64, flottant d'Excel, texte) ; None si absent."""
    text = _cell(value)
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".")[0]
    return int(text) if text.isdigit() else None


def _rules_by_id(context: EntriesToolContext) -> dict[int, Mapping[str, Any]]:
    indexed: dict[int, Mapping[str, Any]] = {}
    for rule in context.rules or ():
        number = _rule_number(rule.get("rule_id")) if isinstance(rule, Mapping) else None
        if number is not None:
            indexed.setdefault(number, rule)
    return indexed


def _rule_origin(context: EntriesToolContext, number: int) -> str:
    if context.rules_source == "mapping":
        return f"ligne {number} de la feuille de mapping (colonnes Formula_Macro_Category / Formula_Submacro_Category)"
    if context.rules_source == "inline":
        return "règle du paramétrage du contrôle"
    return "origine non précisée par l'exécution"


def _rule_columns(rule: Mapping[str, Any]) -> list[str]:
    """Colonnes lues par une règle, dans l'ordre de première apparition."""
    columns: dict[str, None] = {}
    for field in ("conditions", "macro_conditions", "submacro_conditions"):
        for condition in rule.get(field) or ():
            if isinstance(condition, dict):
                columns.update(dict.fromkeys(sorted(_condition_columns(condition))))
    return list(columns)


def _describe_rule(context: EntriesToolContext, number: int, rule: Mapping[str, Any]) -> list[str]:
    if rule.get("macro_only"):
        kind = "passe 2 : attribue la macro seule"
    elif rule.get("submacro_only"):
        kind = "complète la sous-macro seule, pour une macro déjà attribuée"
    else:
        kind = "passe 1 : attribue la macro et la sous-macro"
    lines = [f"Règle {number} — {_rule_origin(context, number)} ; {kind}."]
    for field, title in (
        ("conditions", "Conditions (toutes requises)"),
        ("macro_conditions", "Conditions supplémentaires pour la macro"),
        ("submacro_conditions", "Conditions supplémentaires pour la sous-macro"),
    ):
        conditions = rule.get(field)
        if isinstance(conditions, list) and conditions:
            lines.append(f"  {title} :")
            lines.extend(f"    {position}. {_render_condition(condition)}" for position, condition in enumerate(conditions, start=1))
    if not any(
        isinstance(rule.get(field), list) and rule.get(field) for field in ("conditions", "macro_conditions", "submacro_conditions")
    ):
        lines.append("  Conditions : aucune (la règle s'applique à toute écriture).")
    if not rule.get("submacro_only"):
        lines.append(f"  Macro attribuée : {_render_assignment(rule.get('macro_category'))}")
    if not rule.get("macro_only"):
        lines.append(f"  Sous-macro attribuée : {_render_assignment(rule.get('submacro_category'))}")
    return lines


def _rule_usage(context: EntriesToolContext, number: int) -> str:
    """Nombre d'écritures du run dont ``rule_id`` désigne cette règle."""
    if COL_RULE_ID not in context.df.columns:
        return "Usage dans cette exécution : colonne rule_id absente du jeu de données."
    mask = context.df[COL_RULE_ID].map(_rule_number).eq(number)
    count = int(mask.sum())
    line = f"Usage dans cette exécution : {count} écriture{'s' if count > 1 else ''} sur {len(context.df)} porte{'nt' if count > 1 else ''} cette règle"
    amounts = _aligned_amounts(context.df, context.df[mask])
    if amounts is not None and count:
        line += f", pour {_number(float(amounts[0].abs().sum()))} {amounts[1]} en montant absolu"
    return line + "."


def _entry_rule_lines(context: EntriesToolContext, row: pd.Series) -> list[str]:
    """Explication de la règle d'une écriture : la règle elle-même, puis les valeurs de l'écriture qu'elle lit."""
    number = _rule_number(row[COL_RULE_ID]) if COL_RULE_ID in row.index else None
    if number is None:
        source = _cell(row[COL_SOURCE]) if COL_SOURCE in row.index else ""
        lines = [
            f"Aucune règle n'est enregistrée pour cette écriture (rule_id vide){' : source de catégorisation = ' + source if source else ''}."
        ]
        reasons = {
            "Q1": "La catégorie vient de l'historique du trimestre précédent (Q-1), pas d'une règle.",
            "AI_FALLBACK": "La catégorie vient de l'arbitrage par l'IA, pas d'une règle.",
            "AI_UNRESOLVED": "Ni les règles, ni l'historique, ni l'IA n'ont abouti.",
            "NONE": "Aucune étape n'a catégorisé cette écriture.",
            "UNMATCHED": "Aucune règle ne correspond à cette écriture, et aucune autre étape ne l'a catégorisée.",
        }
        if source in reasons:
            lines.append(reasons[source])
        return lines
    rule = _rules_by_id(context).get(number)
    if rule is None:
        return [
            f"Règle appliquée : n° {number}.",
            _NO_RULES if not context.rules else f"La règle {number} ne figure pas dans les règles conservées par l'exécution.",
        ]
    lines = _describe_rule(context, number, rule)
    values = [f"{name} = {_cell(row[name]) or '(vide)'}" for name in _rule_columns(rule) if name in row.index and is_exposed_column(name)]
    if values:
        lines.append("  Valeurs de l'écriture lues par la règle : " + " ; ".join(values))
    lines.append(
        "  Remarque : rule_id désigne la dernière règle qui a contribué. Quand une règle a complété la sous-macro, "
        "elle remplace dans rule_id la règle qui avait attribué la macro."
    )
    return lines


def _exec_rule(context: EntriesToolContext, params: dict) -> str:
    if context.control_id != CATEGORIZATION_CONTROL_ID:
        return "Les règles de catégorisation ne concernent qu'une exécution de manual_entries_categorization."
    rules = _rules_by_id(context)
    if params.get("identifiant") is not None:
        found, approximate, searched = find_entries(context.df, params.get("identifiant"), params.get("ligne"))
        if found.empty:
            return _not_found(context, params.get("identifiant"), params.get("ligne"), searched)
        if len(found) > 1:
            columns = [name for name in (COL_KEY, COL_DOCUMENT, COL_ROW, COL_RULE_ID, COL_MACRO, COL_SUBMACRO) if name in found.columns]
            return f"{len(found)} écritures correspondent : précise le paramètre « ligne ».\n" + _table(
                found[columns].head(20), total=len(found)
            )
        row = found.iloc[0]
        lines = [f"Écriture {_cell(row[COL_KEY]) if COL_KEY in row.index else str(params.get('identifiant')).strip()} :"]
        if approximate:
            lines.append("Correspondance approchée sur l'identifiant (zéros de tête ou suffixe « .0 »).")
        lines.extend(
            _fields(row, (COL_MACRO, COL_SUBMACRO, COL_SOURCE, "macro_resolved_by", "submacro_resolved_by", "categorization_rationale"))
        )
        lines.extend(_entry_rule_lines(context, row))
        lines.append(_perimeter(context))
        return "\n".join(lines)
    if params.get("regle") is not None:
        number = _rule_number(params.get("regle")) if not isinstance(params.get("regle"), bool) else None
        if number is None:
            raise ToolInputError("regle attend un numéro de règle entier")
        if not rules:
            return f"{_NO_RULES}\n{_rule_usage(context, number)}"
        rule = rules.get(number)
        if rule is None:
            return f"La règle {number} ne figure pas parmi les {len(rules)} règles appliquées par cette exécution.\n{_rule_usage(context, number)}"
        return "\n".join([*_describe_rule(context, number, rule), _rule_usage(context, number), _perimeter(context)])
    # Sans paramètre : quelles règles ont classé des écritures dans ce run.
    if COL_RULE_ID not in context.df.columns:
        return "Colonne rule_id absente du jeu de données : impossible de dire quelles règles ont été appliquées."
    counts = Counter(number for number in (_rule_number(value) for value in context.df[COL_RULE_ID]) if number is not None)
    summary = f"{sum(counts.values())} écritures sur {len(context.df)} portent une règle"
    lines = [f"{summary} ; {len(counts)} règles différentes ont classé au moins une écriture."]
    if rules:
        lines.append(f"L'exécution a appliqué {len(rules)} règles ; {len(set(rules) - set(counts))} n'ont classé aucune écriture.")
    else:
        lines.append(_NO_RULES)
    limit = _limit(params, 30)
    for fired, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]:
        rule = rules.get(fired)
        detail = ""
        if rule is not None:
            assigned = []
            if not rule.get("submacro_only"):
                assigned.append(f"macro {_render_assignment(rule.get('macro_category'))}")
            if not rule.get("macro_only"):
                assigned.append(f"sous-macro {_render_assignment(rule.get('submacro_category'))}")
            detail = " → " + ", ".join(assigned)
        lines.append(f"  Règle {fired} : {count} écriture{'s' if count > 1 else ''}{detail}")
    if len(counts) > limit:
        lines.append(f"  ... ({len(counts) - limit} autres règles)")
    lines.append("Pour le détail d'une règle : expliquer_regle avec « regle » ; pour celle d'une écriture : « identifiant ».")
    lines.append(_perimeter(context))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------
def tools_description(context: EntriesToolContext) -> str:
    """Description des outils complétée par les colonnes réellement présentes dans le run."""
    columns = exposed_columns(context.df)
    listed = ", ".join(columns[:_MAX_DESCRIBED_COLUMNS]) + (" ..." if len(columns) > _MAX_DESCRIBED_COLUMNS else "")
    return (
        TOOLS_DESCRIPTION
        + f"\nExécution interrogée : {context.run_id} ({context.control_id}"
        + (f", période {context.control_date}" if context.control_date else "")
        + f"), {len(context.df)} écritures.\nColonnes disponibles (noms exacts, sensibles à la casse) : {listed}\n"
        + "Le nom « montant » désigne la colonne de montant de l'exécution dans filters, sort_by et columns.\n"
    )


def execute_tool(context: EntriesToolContext, tool_call: Mapping[str, Any]) -> str:
    """Exécute un appel d'outil et renvoie un texte prêt à injecter dans ``<<<TOOL_RESULT>>>``."""
    name = tool_call.get("tool", "")
    params = tool_call.get("params", {})
    try:
        if not isinstance(params, dict):
            raise ToolInputError("params doit être un objet")
        if name == "trouver_ecriture":
            text = _exec_find(context, params)
        elif name == "expliquer_enrichissement":
            text = _exec_enrichment(context, params)
        elif name == "filtrer":
            text = _exec_filter(context, params)
        elif name == "compter":
            text = _exec_count(context, params)
        elif name == "agreger":
            text = _exec_aggregate(context, params)
        elif name == "couverture":
            text = _exec_coverage(context, params)
        elif name == "suivi_validation":
            text = _exec_validation(context)
        elif name == "comparer_trimestres":
            text = _exec_compare(context, params)
        elif name == "expliquer_regle":
            text = _exec_rule(context, params)
        elif name == "decrire":
            text = _exec_describe(context)
        else:
            return (
                f"Outil inconnu : {name}. Outils disponibles : trouver_ecriture, expliquer_enrichissement, filtrer, compter, "
                "agreger, couverture, suivi_validation, comparer_trimestres, expliquer_regle, decrire."
            )
    except ToolInputError as exc:
        return f"Erreur lors de l'exécution de l'outil '{name}' : {exc}"
    except Exception as exc:  # un outil ne doit jamais interrompre le tour de conversation
        logger.warning("Erreur exécution outil %s : %s", name, type(exc).__name__, exc_info=True)
        return f"Erreur lors de l'exécution de l'outil '{name}' : traitement impossible sur ce jeu de données."
    if len(text) > _MAX_RESULT_CHARS:
        text = text[:_MAX_RESULT_CHARS] + "\n... (résultat tronqué : affine les filtres ou réduis limit)"
    return text
