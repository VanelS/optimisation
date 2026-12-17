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
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

import pandas as pd
from rapidfuzz import fuzz, process
from rapidfuzz.distance import OSA

if TYPE_CHECKING:
    from app.services.ai.manual_entries_knowledge import KnowledgeBase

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
# Colonnes de traçabilité écrites par la catégorisation (étape par étape), en plus de _CATEGORIZATION_COLUMNS.
_PIPELINE_COLUMNS = (
    "preexisting_macro_category",
    "preexisting_submacro_category",
    "rule_macro",
    "rule_sub_macro",
    "q1_macro",
    "q1_sub_macro",
    "ai_solicited",
    "ai_macro",
    "ai_sub_macro",
    "ai_outcome",
    "workflow_macro_category",
    "workflow_submacro_category",
    "categorization_review_required",
    "key",
)

# Résolution des noms de colonnes : un nom approché n'est retenu que s'il désigne une colonne sans ambiguïté,
# c'est-à-dire avec au moins deux fautes de moins que toute autre colonne.
_AUTO_RESOLVE_MIN_GAP = 2
_LISTING_MIN_SCORE = 80.0
_SUGGESTION_MIN_SCORE = 70.0
_SENSITIVE_NEAR_SCORE = 85.0
_MAX_SUGGESTIONS = 5
# Mots du métier (sans accent, casse ni séparateur) → colonne désignée, si elle existe dans l'exécution.
_COLUMN_SYNONYMS = {
    "entite": "Entity",
    "compte": "PCI",
    "comptecomptable": "PCI",
    "macro": COL_MACRO,
    "macrocategorie": COL_MACRO,
    "categorie": COL_MACRO,
    "sousmacro": COL_SUBMACRO,
    "souscategorie": COL_SUBMACRO,
    "submacro": COL_SUBMACRO,
    "sourcedecategorisation": COL_SOURCE,
    "origine": COL_SOURCE,
    "regle": COL_RULE_ID,
    "numeroderegle": COL_RULE_ID,
    "departement": COL_DEPARTMENT,
    "document": COL_DOCUMENT,
    "numerodedocument": COL_DOCUMENT,
    "cle": COL_KEY,
    "commentaire": "Accounting_Entry_Comment",
    "eventcode": "Accounting_Event_Code",
    "codeevenement": "Accounting_Event_Code",
    "codeevenementcomptable": "Accounting_Event_Code",
    "devise": "Base_Ccy",
    "devisedebase": "Base_Ccy",
    "typologie": "Account_Typology",
    "typologiedecompte": "Account_Typology",
    "confiance": "categorization_confidence",
    "statut": "control_status",
    "statutdecontrole": "control_status",
    "produit": "eMatch_Product",
    "clestable": COL_ALTERNATIVE_KEY,
}
_MONTANT_WORDS = frozenset({"montant", "montants", "amount"})
# Colonnes homonymes à la casse près : rappelées quand l'une est retenue pour l'autre.
_COLUMN_HINTS = {
    "macro_category": "catégorie retenue par le pipeline",
    "Macro_Category": "catégorie du fichier source",
    "submacro_category": "sous-macro retenue par le pipeline",
    "Submacro_Category": "sous-macro du fichier source",
}
_COLUMN_NOTES: ContextVar[list[str] | None] = ContextVar("manual_entries_column_notes", default=None)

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
(écritures manuelles : enrichissement OD et catégorisation), sa base de connaissances et le suivi \
des utilisateurs. Le contexte ci-dessus n'est qu'un extrait : ne conclus jamais qu'une écriture n'existe \
pas, et ne donne jamais un décompte, un montant, une définition ou une catégorie, sans avoir appelé un outil.

"""
    + TOOL_CALL_FORMAT
    + """
Outils disponibles :

Une écriture
1. **trouver_ecriture** — Retrouve une écriture et renvoie toutes ses colonnes consultables (identification, montants, \
enrichissement, catégorisation, contrôle, autres colonnes du fichier source) et le libellé de son event code.
   Paramètres : "identifiant" (clé « document|ligne », ou numéro de document), "ligne" (optionnel, numéro de ligne).
   Les zéros de tête et un suffixe « .0 » sont tolérés. Sans résultat, l'outil dit où il a cherché.
2. **historique_ecriture** — Histoire complète de la catégorisation d'une écriture : valeur du fichier source, résultat de \
chaque étape du pipeline (règles, historique Q-1, modèle ML, arbitrage IA, conflits), étape qui a fixé la macro et la \
sous-macro, puis actions des utilisateurs (proposition CC&C, proposition et validation DATR, valeur finale, chronologie) \
et catégorie en vigueur. À utiliser pour « d'où vient cette catégorie », « qui l'a modifiée », « pourquoi a-t-elle changé ».
   Paramètres : "identifiant" (et "ligne").
3. **expliquer_regle** — Règle de catégorisation appliquée : ses conditions, la macro et la sous-macro qu'elle attribue, \
et le nombre d'écritures qu'elle a classées. C'est l'outil à utiliser dès qu'on demande « quelle règle ».
   Paramètres : "identifiant" (et "ligne") pour la règle d'une écriture, ou "regle" (numéro) pour une règle donnée. \
Sans paramètre : les règles qui ont classé des écritures dans cette exécution, par nombre décroissant.
4. **expliquer_prediction_ml** — Pour une écriture, ce que propose le modèle ML et ce qui a pesé dans sa décision, \
colonne par colonne (valeurs SHAP), y compris l'écart avec sa deuxième proposition.
   Paramètres : "identifiant" (et "ligne").
5. **expliquer_enrichissement** — Avec "identifiant" (et "ligne") : pour une écriture, chaque colonne enrichie, le \
référentiel d'origine, la clé de recherche, la valeur obtenue, et les conditions du périmètre. \
Sans paramètre : nombre de valeurs « Missing » par colonne enrichie sur toute l'exécution.
6. **proposer_categorie** — Propose une macro et une sous-macro pour une ou plusieurs écritures, avec le service \
d'arbitrage IA du pipeline (même base de connaissances), et renvoie pour chacune la proposition, la confiance, le \
rationnel et les éléments vérifiables (event code, règle, historique, commentaire) ; au plus __MAX_PROPOSALS__ écritures par appel.
   Paramètres : "identifiant" (et "ligne"), ou "identifiants" (liste de clés « document|ligne ») ; "mode" : « complet » \
(défaut) ou « sous_macro » (la macro actuelle est conservée, seule la sous-macro est proposée).

Plusieurs écritures
7. **filtrer** — Liste des écritures.
   Paramètres : "filters", "columns" (optionnel), "limit" (défaut 20, max 100), "sort_by", "sort_desc". \
Un tri sur "montant" porte sur la valeur absolue.
8. **compter** — Nombre d'écritures. Paramètres : "filters" (optionnel), "group_by" (optionnel).
9. **agreger** — Par groupe : nombre d'écritures, montant net, montant absolu et part du montant absolu.
   Paramètres : "group_by" (obligatoire), "filters" (optionnel), "sort" ("montant" par défaut, ou "nombre"), "limit" (défaut 30).
10. **couverture** — Part catégorisée en nombre et en montant, par source de catégorisation, et nombre d'écritures \
non catégorisées à traiter pour couvrir une part du montant restant.
   Paramètres : "filters" (optionnel), "seuil_pct" (défaut 80).
11. **suivi_validation** — Avancement de la validation : écritures à traiter, proposées, validées, état de clôture de l'analyse.
   Paramètres : aucun.
12. **comparer_trimestres** — Compare cette exécution à celle d'une autre période : volumes, montants, répartition par \
macro, part de chaque source, clés stables (AlternativeKey) qui ont changé de catégorie.
   Paramètres : "periode" (optionnel, AAAA-MM ou AAAA-MM-JJ) ou "run_id" (optionnel). Sans paramètre : période précédente.

Connaissances et colonnes
13. **consulter_connaissances** — Base de connaissances de la catégorisation : définitions des macros et sous-macros \
(taxonomie), libellé et scénarios de chaque event code, liste des acronymes. Recherche tolérante aux fautes.
   Paramètres : "theme" (« taxonomie », « event_codes » ou « acronymes », optionnel), "recherche" (texte, optionnel).
14. **lister_colonnes** — Toutes les colonnes consultables, groupées par origine, avec leur taux de remplissage.
   Paramètres : "recherche" (optionnel, mot contenu dans le nom).
15. **trouver_colonne** — Retrouve la colonne que désigne un mot, même mal orthographié, avec ses valeurs fréquentes.
   Paramètres : "nom".
16. **decrire** — Colonnes disponibles, type, nombre de valeurs distinctes et de valeurs manquantes. Paramètres : aucun.

Format de "filters" : objet {colonne: valeur}. Une valeur simple cherche le texte contenu, sans tenir compte de la casse. \
Pour un autre test, utilise {"op": ..., "value": ...} avec op parmi eq, ne (texte exact, sans casse), \
gt, gte, lt, lte (numérique), in (liste de valeurs), missing (valeur true ou false : colonne vide ou « Missing »).
Noms de colonnes : les noms approchés (faute de frappe, casse, accents, mot du métier comme « entité » ou « compte ») \
sont acceptés dans filters, group_by, sort_by et columns. L'outil dit quelle colonne il a retenue : répète-le à \
l'utilisateur. S'il en propose plusieurs, demande laquelle avant de conclure.
Exemples :
{"tool": "trouver_ecriture", "params": {"identifiant": "0004512345", "ligne": "12"}}
{"tool": "historique_ecriture", "params": {"identifiant": "0004512345|12"}}
{"tool": "proposer_categorie", "params": {"identifiants": ["0004512345|12", "0004512346|1"]}}
{"tool": "consulter_connaissances", "params": {"theme": "event_codes", "recherche": "RPRISA"}}
{"tool": "agreger", "params": {"group_by": "macro_category"}}
{"tool": "filtrer", "params": {"filters": {"macro_category": {"op": "missing", "value": true}}, "sort_by": "montant", "sort_desc": true}}

Questions fréquentes et outil à utiliser :
- Contrôleur : « pourquoi cette catégorie ? » → historique_ecriture, puis expliquer_regle ou expliquer_prediction_ml \
selon l'étape qui l'a fixée ; « que veut dire ce code / cet acronyme ? » → consulter_connaissances ; « propose une \
catégorie » → proposer_categorie ; « d'où vient cette valeur enrichie ? » → expliquer_enrichissement.
- Manager : volumes, montants, part catégorisée, part revue ou modifiée, avancement → couverture, agreger, \
suivi_validation ; évolution entre trimestres → comparer_trimestres.

Règles :
- Cite la clé de l'écriture et l'exécution interrogée dans ta réponse. Distingue toujours ce que les données disent \
(fait calculé ou enregistré) de ce qui est une proposition (proposer_categorie) ou une explication du modèle.
- Les montants additionnent la colonne indiquée dans chaque résultat. Répète toujours l'unité et l'avertissement de devise donnés par l'outil.
- « Missing » signifie qu'aucune valeur n'a été trouvée ; ce n'est pas une catégorie.
- Une définition, un event code ou un acronyme absent de la base de connaissances n'est jamais donné de mémoire : dis qu'il n'y figure pas.
- proposer_categorie ne fait que proposer : rien n'est enregistré. Pour appliquer une proposition, l'utilisateur passe \
par l'écran d'évaluation (proposition CC&C, puis validation DATR). Donne toujours le rationnel avec la proposition.
- expliquer_prediction_ml donne des valeurs SHAP : elles disent ce qui a pesé dans le calcul du modèle, pas la cause \
comptable. Les scores du modèle ne sont pas des probabilités.
- L'identité des opérateurs n'est pas disponible dans ces outils : dis-le si on te la demande. Les noms des personnes \
qui ont agi (CC&C, DATR) ne sont donnés qu'aux profils manager et administrateur.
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
    ``knowledge`` : base de connaissances (taxonomie, event codes, acronymes), None si elle n'a pas pu être lue.
    ``actions`` : renvoie, pour une écriture, son évaluation (CC&C, DATR, valeur finale) et l'historique de ses actions
    (voir ``_exec_history``).
    ``categorize`` : propose une catégorie pour des écritures, avec le service d'arbitrage du pipeline ; reçoit les
    lignes et le mode (``full`` ou ``submacro_only``) et renvoie une proposition par ligne, dans l'ordre.
    ``explain_ml`` : explique la prédiction du modèle ML pour une écriture (contributions SHAP), voir
    ``app.domain.categorization_ml_explain``.
    """

    df: pd.DataFrame
    run_id: str
    control_id: str
    control_date: str | None = None
    validation: Callable[[], Mapping[str, Any]] | None = None
    comparison: Callable[[Mapping[str, Any]], tuple[Mapping[str, Any], pd.DataFrame]] | None = None
    rules: tuple[Mapping[str, Any], ...] | None = None
    rules_source: str | None = None
    knowledge: KnowledgeBase | None = None
    actions: Callable[[pd.Series], Mapping[str, Any]] | None = None
    categorize: Callable[[pd.DataFrame, str], list[Mapping[str, Any]]] | None = None
    explain_ml: Callable[[pd.Series], Mapping[str, Any]] | None = None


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


def _folded(name: object) -> str:
    """Nom comparable : sans accent, casse, espace ni séparateur."""
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.casefold())


class _Candidate(NamedTuple):
    column: str
    distance: int  # nombre de fautes entre noms repliés (insertion, suppression, substitution, inversion)
    score: float  # similarité des noms repliés (0-100)
    spelling: float  # similarité des noms tels qu'écrits, pour départager deux homonymes à la casse près


def _ranked_columns(name: str, columns: list[str]) -> list[_Candidate]:
    folded = _folded(name)
    ranked = [
        _Candidate(
            column, OSA.distance(folded, _folded(column)), float(fuzz.ratio(folded, _folded(column))), float(fuzz.ratio(name, column))
        )
        for column in columns
    ]
    return sorted(ranked, key=lambda item: (item.distance, -item.spelling, item.column))


def _suggestions(name: str, columns: list[str]) -> list[str]:
    """Colonnes proches (nom approché ou contenant le mot demandé), les plus proches d'abord.

    Un nom de colonne de moins de quatre caractères n'est proposé que si le mot demandé est aussi court : sinon il
    ressemble à presque tout.
    """
    short_query = len(_folded(name)) < 4
    choices = {column: _folded(column) for column in columns if short_query or len(_folded(column)) >= 4}
    found = process.extract(_folded(name), choices, scorer=fuzz.WRatio, limit=_MAX_SUGGESTIONS, score_cutoff=_SUGGESTION_MIN_SCORE)
    return [str(key) for _, _, key in sorted(found, key=lambda item: (-item[1], str(item[2])))]


def _near_sensitive(name: str) -> bool:
    folded = _folded(name)
    return bool(folded) and (
        folded in _SENSITIVE_NORMALIZED
        or any(fuzz.ratio(folded, sensitive) >= _SENSITIVE_NEAR_SCORE for sensitive in _SENSITIVE_NORMALIZED)
    )


def _note_column(requested: str, resolved: str, columns: list[str]) -> None:
    namesakes = [column for column in columns if column != resolved and _folded(column) == _folded(resolved)]
    note = f"Colonne « {requested} » interprétée comme « {resolved} »"
    if resolved in _COLUMN_HINTS:
        note += f" ({_COLUMN_HINTS[resolved]})"
    if namesakes:
        note += " ; à ne pas confondre avec " + ", ".join(
            f"« {column} »" + (f" ({_COLUMN_HINTS[column]})" if column in _COLUMN_HINTS else "") for column in namesakes
        )
    notes = _COLUMN_NOTES.get()
    if notes is not None and note + "." not in notes:
        notes.append(note + ".")


def resolve_column(df: pd.DataFrame, raw: object) -> tuple[str, bool]:
    """Colonne désignée par ``raw`` et si elle a été interprétée (nom approché, mot du métier).

    Ordre : nom exact, nom sans accent ni casse ni séparateur, mot du métier, puis nom approché. Un nom approché
    n'est retenu que s'il désigne une seule colonne nettement plus proche que les autres ; sinon l'appel est refusé
    avec les colonnes proches. L'identité des opérateurs et les colonnes techniques ne sont jamais proposées.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ToolInputError("nom de colonne requis")
    name = raw.strip()
    if name == "montant":
        return name, False
    if name in df.columns:
        if not is_exposed_column(name):
            raise ToolInputError(f"Colonne non autorisée : {name}")
        return name, False
    if name.startswith("_") or _near_sensitive(name):
        raise ToolInputError(f"Colonne non autorisée : {name} (identité des opérateurs ou colonne technique, non consultable)")
    folded = _folded(name)
    if not folded:
        raise ToolInputError("nom de colonne requis")
    if folded in _MONTANT_WORDS:
        return "montant", True
    columns = exposed_columns(df)
    ranked = _ranked_columns(name, columns)
    exact = [candidate for candidate in ranked if candidate.distance == 0]
    synonym = _COLUMN_SYNONYMS.get(folded)
    if not exact and synonym in columns and synonym is not None:
        return synonym, True
    if ranked:
        best, others = ranked[0], ranked[1:]
        # Au plus une faute par tranche de cinq caractères, et aucune faute sur un nom très court.
        allowed = 0 if len(folded) < 4 else max(1, len(folded) // 5)
        same_distance = [candidate for candidate in others if candidate.distance == best.distance]
        farther = [candidate for candidate in others if candidate.distance > best.distance]
        unique_at_top = all(candidate.spelling < best.spelling for candidate in same_distance)
        clear_gap = not farther or farther[0].distance - best.distance >= _AUTO_RESOLVE_MIN_GAP
        if best.distance <= allowed and unique_at_top and clear_gap:
            return best.column, True
    close = _suggestions(name, columns)
    hint = f" Colonnes proches : {', '.join(close)}." if close else ""
    raise ToolInputError(f"Colonne absente ou ambiguë : {name}.{hint} Précise le nom exact (outil trouver_colonne).")


def _column(df: pd.DataFrame, name: object) -> str:
    """Valide un nom de colonne demandé par le modèle ; « montant » désigne la colonne de montant du run.

    Un nom approché résolu est signalé dans le résultat de l'outil (voir ``execute_tool``).
    """
    resolved, interpreted = resolve_column(df, name)
    if interpreted:
        _note_column(str(name).strip(), resolved, exposed_columns(df))
    return resolved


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


_ENRICHMENT_COLUMNS = tuple(dict.fromkeys(name for step in _ENRICHMENT_STEPS for name in step["colonnes"]))
_MAX_EMPTY_NAMES = 30


def column_groups(df: pd.DataFrame) -> list[tuple[str, list[str]]]:
    """Colonnes exposées par origine ; chaque colonne n'apparaît qu'une fois, dans le premier groupe qui la cite."""
    exposed = exposed_columns(df)
    placed: set[str] = set()
    groups: list[tuple[str, list[str]]] = []
    for title, members in (
        ("Identification et montants", (*_IDENTIFICATION_COLUMNS, *_AMOUNT_COLUMNS)),
        ("Enrichissement OD", _ENRICHMENT_COLUMNS),
        ("Catégorisation", (*_CATEGORIZATION_COLUMNS, *_PIPELINE_COLUMNS)),
        ("Contrôle", _CONTROL_COLUMNS),
    ):
        wanted = set(members)
        columns = [name for name in exposed if name in wanted and name not in placed]
        placed.update(columns)
        groups.append((title, columns))
    groups.append(("Autres colonnes du fichier source", [name for name in exposed if name not in placed]))
    return [(title, columns) for title, columns in groups if columns]


def _group_of(df: pd.DataFrame, column: str) -> str:
    return next((title for title, columns in column_groups(df) if column in columns), "autre")


def _entry_block(row: pd.Series, *, full: bool = False) -> str:
    """Bloc d'une écriture ; ``full`` ajoute toutes les autres colonnes exposées qui ont une valeur."""
    sections = (
        ("Identification", _IDENTIFICATION_COLUMNS),
        ("Montants", _AMOUNT_COLUMNS),
        ("Catégorisation", _CATEGORIZATION_COLUMNS),
        ("Contrôle", _CONTROL_COLUMNS),
    )
    lines: list[str] = []
    shown: set[str] = set()
    for title, columns in sections:
        fields = _fields(row, columns)
        shown.update(columns)
        if fields:
            lines.append(f"{title} :")
            lines.extend(fields)
    if not full:
        return "\n".join(lines)
    empty: list[str] = []
    extra: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("Enrichissement OD", _ENRICHMENT_COLUMNS),
        ("Traçabilité de la catégorisation", _PIPELINE_COLUMNS),
        ("Autres colonnes du fichier source", tuple(name for name in row.index if isinstance(name, str))),
    )
    for title, members in extra:
        present = [name for name in members if name in row.index and name not in shown and is_exposed_column(name)]
        shown.update(present)
        filled = [name for name in present if _cell(row[name])]
        empty.extend(name for name in present if not _cell(row[name]))
        if filled:
            lines.append(f"{title} :")
            lines.extend(f"  {name} : {_cell(row[name])}" for name in filled)
    if empty:
        listed = ", ".join(empty[:_MAX_EMPTY_NAMES]) + (" ..." if len(empty) > _MAX_EMPTY_NAMES else "")
        lines.append(f"Colonnes sans valeur ({len(empty)}) : {listed}")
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
            lines.append(_entry_block(row, full=len(found) == 1))
        if len(found) > 1:
            lines.append("Pour toutes les colonnes d'une écriture, précise le paramètre « ligne ».")
        if len(found) == 1:
            lines.extend(_event_code_lines(context, found.iloc[0]))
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
# Colonnes : liste par origine et recherche tolérante aux fautes
# ---------------------------------------------------------------------------
_MAX_EXAMPLES = 3
_MAX_EXAMPLE_CHARS = 40


def _fill_rate(df: pd.DataFrame, column: str) -> str:
    return _pct(int((~_is_missing(df[column])).sum()), len(df))


def _examples(df: pd.DataFrame, column: str) -> str:
    values = _text(df[column])
    frequent = values[~_is_missing(df[column])].value_counts().head(_MAX_EXAMPLES)
    shown = [value if len(value) <= _MAX_EXAMPLE_CHARS else value[:_MAX_EXAMPLE_CHARS] + "…" for value in frequent.index]
    return ", ".join(shown) if shown else "aucune valeur renseignée"


def _masked_count(df: pd.DataFrame) -> int:
    return sum(1 for name in df.columns if not is_exposed_column(name))


def _exec_list_columns(context: EntriesToolContext, params: dict) -> str:
    df = context.df
    search = params.get("recherche")
    if search is not None and (not isinstance(search, str) or not search.strip()):
        raise ToolInputError("recherche attend un texte")
    wanted = _folded(search) if search else ""

    def kept(column: str) -> bool:
        return not wanted or wanted in _folded(column) or fuzz.ratio(wanted, _folded(column)) >= _LISTING_MIN_SCORE

    groups = [(title, [name for name in columns if kept(name)]) for title, columns in column_groups(df)]
    groups = [(title, columns) for title, columns in groups if columns]
    total = sum(len(columns) for _, columns in groups)
    lines = [
        f"{total} colonne{'s' if total > 1 else ''} consultable{'s' if total > 1 else ''}"
        + (f" pour « {search} »" if search else "")
        + " :"
    ]
    for title, columns in groups:
        lines.append(f"{title} :")
        lines.extend(f"  - {name} (renseignée à {_fill_rate(df, name)})" for name in columns)
    if not groups:
        close = _suggestions(str(search), exposed_columns(df))
        lines.append("  aucune colonne ne correspond." + (f" Colonnes proches : {', '.join(close)}." if close else ""))
    masked = _masked_count(df)
    if masked:
        lines.append(f"{masked} colonnes masquées : identité des opérateurs et colonnes techniques, non consultables par l'assistant.")
    lines.append(_perimeter(context))
    return "\n".join(lines)


def _exec_find_column(context: EntriesToolContext, params: dict) -> str:
    df = context.df
    name = params.get("nom")
    if not isinstance(name, str) or not name.strip():
        raise ToolInputError("nom requis (nom ou mot désignant la colonne recherchée)")
    name = name.strip()
    if name.startswith("_") or _near_sensitive(name):
        return (
            f"« {name} » désigne l'identité d'un opérateur ou une colonne technique : la colonne peut exister, "
            "mais elle n'est pas consultable par l'assistant."
        )
    columns = exposed_columns(df)
    ordered: list[str] = []
    try:
        resolved, _ = resolve_column(df, name)
        if resolved != "montant":
            ordered.append(resolved)
    except ToolInputError:
        pass
    ordered.extend(_suggestions(name, columns))
    found = list(dict.fromkeys(ordered))[:_MAX_SUGGESTIONS]
    if not found:
        return (
            f"Aucune colonne proche de « {name} » parmi les {len(columns)} colonnes consultables. Liste complète : outil lister_colonnes."
        )
    lines = [f"Colonnes proches de « {name} », la plus probable d'abord :"]
    for column in found:
        lines.append(
            f"- {column} ({_group_of(df, column)}, renseignée à {_fill_rate(df, column)}) ; valeurs fréquentes : {_examples(df, column)}"
        )
    if len(found) > 1:
        lines.append("Si plusieurs colonnes conviennent, demande à l'utilisateur laquelle il vise avant de conclure.")
    return "\n".join(lines)


def _event_code_lines(context: EntriesToolContext, row: pd.Series) -> list[str]:
    """Libellé de l'event code de l'écriture, depuis la base de connaissances (vide sans base ni code)."""
    if context.knowledge is None or "Accounting_Event_Code" not in row.index:
        return []
    code = _cell(row["Accounting_Event_Code"])
    if not code:
        return []
    event = context.knowledge.event(code)
    if event is None:
        return [f"Event code {code} : absent du glossaire des event codes."]
    return [f"Event code {code} : {event.label} (glossaire {event.source})."]


# ---------------------------------------------------------------------------
# Base de connaissances : taxonomie, event codes, acronymes
# ---------------------------------------------------------------------------
_KNOWLEDGE_THEMES = {
    "taxonomie": "taxonomie",
    "categories": "taxonomie",
    "categorie": "taxonomie",
    "macro": "taxonomie",
    "macros": "taxonomie",
    "eventcodes": "event_codes",
    "eventcode": "event_codes",
    "evenements": "event_codes",
    "codes": "event_codes",
    "acronymes": "acronymes",
    "acronyme": "acronymes",
    "sigles": "acronymes",
    "glossaire": "acronymes",
}
_MAX_LISTED_ITEMS = 40
_UNKNOWN_KNOWLEDGE = "Rien de trouvé : ne donne pas de définition de mémoire, dis que l'information n'est pas dans la base."


def _taxonomy_lines(knowledge: KnowledgeBase, search: str | None) -> list[str]:
    if not knowledge.macros:
        return ["Taxonomie : non disponible (fichier categorization_knowledge.json absent ou vide)."]
    if not search:
        lines = [f"Taxonomie : {len(knowledge.macros)} macros (détail d'une macro ou d'une sous-macro : paramètre « recherche »)."]
        for macro in knowledge.macros[:_MAX_LISTED_ITEMS]:
            lines.append(
                f"  - {macro.name} ({len(macro.submacros)} sous-macros)" + (f" : {macro.description}" if macro.description else "")
            )
        return lines
    matches = knowledge.search_taxonomy(search)
    if not matches:
        return [f"Taxonomie : aucune macro ni sous-macro proche de « {search} ». {_UNKNOWN_KNOWLEDGE}"]
    lines = [f"Taxonomie, résultats pour « {search} » :"]
    for macro, submacro in matches:
        if submacro is None:
            lines.append(f"- Macro {macro.name}" + (f" : {macro.description}" if macro.description else " : pas de description"))
            if macro.notes:
                lines.append(f"    Notes : {macro.notes}")
            names = ", ".join(item.name for item in macro.submacros) or "aucune sous-macro fermée"
            lines.append(f"    Sous-macros : {names}")
        else:
            lines.append(f"- Sous-macro {submacro.name} (macro {macro.name}) : {submacro.definition or 'pas de définition'}")
            if submacro.scope_pnl_bs:
                lines.append(f"    Périmètre PnL / bilan : {submacro.scope_pnl_bs}")
            if submacro.desk_contexts:
                lines.append(f"    Contextes par desk : {submacro.desk_contexts}")
    return lines


def _event_lines(knowledge: KnowledgeBase, search: str | None) -> list[str]:
    if not knowledge.events:
        return ["Event codes : glossaire non disponible (fichier accounting_event_glossary.json absent ou vide)."]
    if not search:
        codes = sorted(knowledge.events)
        listed = ", ".join(codes[:_MAX_LISTED_ITEMS]) + (" ..." if len(codes) > _MAX_LISTED_ITEMS else "")
        return [f"Event codes : {len(codes)} codes définis ({listed}). Détail d'un code : paramètre « recherche »."]
    found = knowledge.search_events(search)
    if not found:
        return [f"Event codes : aucun code ni libellé proche de « {search} ». {_UNKNOWN_KNOWLEDGE}"]
    exact = knowledge.event(search) is not None
    lines = [f"Event codes, résultats pour « {search} »" + ("" if exact else " (correspondances approchées, à confirmer)") + " :"]
    for event in found:
        lines.append(f"- {event.code} : {event.label} (source : {event.source})")
        lines.extend(f"    Scénario de référence : {context}" for context in event.contexts[:5])
    lines.append("Un scénario de référence est un exemple documenté, pas le cycle observé de l'écriture.")
    return lines


def _acronym_lines(knowledge: KnowledgeBase, search: str | None) -> list[str]:
    if not knowledge.acronyms:
        return [
            "Acronymes : aucune liste n'est configurée (fichier acronyms.json absent du dossier de connaissance de la catégorisation). "
            + _UNKNOWN_KNOWLEDGE
        ]
    if not search:
        names = sorted(knowledge.acronyms)
        lines = [f"Acronymes : {len(names)} définis."]
        lines.extend(f"  - {name} : {knowledge.acronyms[name].definition}" for name in names[:_MAX_LISTED_ITEMS])
        if len(names) > _MAX_LISTED_ITEMS:
            lines.append(f"  ... ({len(names) - _MAX_LISTED_ITEMS} autres : précise « recherche »)")
        return lines
    found = knowledge.search_acronyms(search)
    if not found:
        return [f"Acronymes : « {search} » n'est pas dans la liste. {_UNKNOWN_KNOWLEDGE}"]
    return [
        f"Acronymes, résultats pour « {search} » :",
        *(f"- {item.acronym} : {item.definition} (source : {item.source})" for item in found),
    ]


def _exec_knowledge(context: EntriesToolContext, params: dict) -> str:
    knowledge = context.knowledge
    if knowledge is None:
        return "Base de connaissances indisponible pour cette exécution : les fichiers de connaissance n'ont pas pu être lus."
    raw_theme, search = params.get("theme"), params.get("recherche")
    if search is not None and (not isinstance(search, str) or not search.strip()):
        raise ToolInputError("recherche attend un texte")
    search = search.strip() if isinstance(search, str) else None
    theme = None
    if raw_theme is not None:
        if not isinstance(raw_theme, str) or _folded(raw_theme) not in _KNOWLEDGE_THEMES:
            raise ToolInputError("theme vaut « taxonomie », « event_codes » ou « acronymes »")
        theme = _KNOWLEDGE_THEMES[_folded(raw_theme)]
    builders = {"taxonomie": _taxonomy_lines, "event_codes": _event_lines, "acronymes": _acronym_lines}
    if theme is None and not search:
        raise ToolInputError("indique « theme » (taxonomie, event_codes, acronymes) ou « recherche »")
    lines: list[str] = []
    for name, builder in builders.items():
        if theme in (None, name):
            section = builder(knowledge, search)
            # Sans thème, une recherche ne montre que les sources où elle trouve quelque chose.
            if theme is None and any("Rien de trouvé" in line or "non disponible" in line for line in section):
                continue
            lines.extend(section)
    if not lines:
        lines.append(f"Aucun résultat pour « {search} » dans la taxonomie, les event codes ni les acronymes. {_UNKNOWN_KNOWLEDGE}")
    if knowledge.missing:
        lines.append(f"Sources absentes ou illisibles : {', '.join(knowledge.missing)}.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------
def tools_description(context: EntriesToolContext) -> str:
    """Description des outils complétée par les colonnes réellement présentes dans le run."""
    columns = exposed_columns(context.df)
    listed = ", ".join(columns[:_MAX_DESCRIBED_COLUMNS]) + (" ..." if len(columns) > _MAX_DESCRIBED_COLUMNS else "")
    return (
        TOOLS_DESCRIPTION.replace("__MAX_PROPOSALS__", str(_MAX_PROPOSALS))
        + f"\nExécution interrogée : {context.run_id} ({context.control_id}"
        + (f", période {context.control_date}" if context.control_date else "")
        + f"), {len(context.df)} écritures.\nColonnes disponibles (noms exacts ; les noms approchés sont résolus par les outils) : {listed}\n"
        + "Le nom « montant » désigne la colonne de montant de l'exécution dans filters, sort_by et columns.\n"
    )


def execute_tool(context: EntriesToolContext, tool_call: Mapping[str, Any]) -> str:
    """Exécute un appel d'outil et renvoie un texte prêt à injecter dans ``<<<TOOL_RESULT>>>``."""
    name = tool_call.get("tool", "")
    params = tool_call.get("params", {})
    notes: list[str] = []
    token = _COLUMN_NOTES.set(notes)
    try:
        text = _dispatch(context, name, params)
    finally:
        _COLUMN_NOTES.reset(token)
    if notes and not text.startswith("Erreur"):
        text = "\n".join(f"Note : {note}" for note in notes) + "\n" + text
    if len(text) > _MAX_RESULT_CHARS:
        text = text[:_MAX_RESULT_CHARS] + "\n... (résultat tronqué : affine les filtres ou réduis limit)"
    return text


_TOOL_NAMES = (
    "trouver_ecriture",
    "historique_ecriture",
    "expliquer_enrichissement",
    "filtrer",
    "compter",
    "agreger",
    "couverture",
    "suivi_validation",
    "comparer_trimestres",
    "expliquer_regle",
    "proposer_categorie",
    "expliquer_prediction_ml",
    "consulter_connaissances",
    "lister_colonnes",
    "trouver_colonne",
    "decrire",
)


def _dispatch(context: EntriesToolContext, name: object, params: object) -> str:
    # Les fonctions sont lues à l'appel (et non figées dans une table au chargement) : un test peut en remplacer une.
    handlers: dict[str, Callable[[dict], str]] = {
        "trouver_ecriture": lambda p: _exec_find(context, p),
        "historique_ecriture": lambda p: _exec_history(context, p),
        "expliquer_enrichissement": lambda p: _exec_enrichment(context, p),
        "filtrer": lambda p: _exec_filter(context, p),
        "compter": lambda p: _exec_count(context, p),
        "agreger": lambda p: _exec_aggregate(context, p),
        "couverture": lambda p: _exec_coverage(context, p),
        "suivi_validation": lambda p: _exec_validation(context),
        "comparer_trimestres": lambda p: _exec_compare(context, p),
        "expliquer_regle": lambda p: _exec_rule(context, p),
        "proposer_categorie": lambda p: _exec_propose(context, p),
        "expliquer_prediction_ml": lambda p: _exec_ml_explanation(context, p),
        "consulter_connaissances": lambda p: _exec_knowledge(context, p),
        "lister_colonnes": lambda p: _exec_list_columns(context, p),
        "trouver_colonne": lambda p: _exec_find_column(context, p),
        "decrire": lambda p: _exec_describe(context),
    }
    handler = handlers.get(name) if isinstance(name, str) else None
    if handler is None:
        return f"Outil inconnu : {name}. Outils disponibles : {', '.join(_TOOL_NAMES)}."
    try:
        if not isinstance(params, dict):
            raise ToolInputError("params doit être un objet")
        return handler(params)
    except ToolInputError as exc:
        return f"Erreur lors de l'exécution de l'outil '{name}' : {exc}"
    except Exception as exc:  # un outil ne doit jamais interrompre le tour de conversation
        logger.warning("Erreur exécution outil %s : %s", name, type(exc).__name__, exc_info=True)
        return f"Erreur lors de l'exécution de l'outil '{name}' : traitement impossible sur ce jeu de données."


# ---------------------------------------------------------------------------
# Histoire d'une écriture : source, calcul du pipeline, actions des utilisateurs
# ---------------------------------------------------------------------------
_RESOLVED_BY_LABELS = {
    "RULES_1": "règle (passe 1)",
    "RULES_2": "règle (passe 2, macro seule)",
    "Q1": "historique du trimestre précédent (Q-1)",
    "ML": "modèle ML",
    "AI": "arbitrage IA",
    "PREEXISTING": "valeur du fichier source conservée",
    "DISCARDED": "valeur écartée par une étape suivante",
    "NONE": "aucune étape",
}
_SOURCE_LABELS = {
    "RULE": "règle",
    "Q1": "historique Q-1",
    "ML": "modèle ML",
    "AI_FALLBACK": "arbitrage IA",
    "AI_UNRESOLVED": "IA sollicitée sans résultat retenu",
    "PREEXISTING": "valeur du fichier source conservée",
    "UNMATCHED": "aucune règle ne correspond",
    "NONE": "aucune étape",
}
_AI_OUTCOME_LABELS = {
    "accepted": "proposition retenue",
    "rejected_incomplete": "proposition incomplète, non retenue",
    "rejected_below_threshold": "confiance sous le seuil, non retenue",
    "technical_failure": "échec technique de l'appel, rien de retenu",
}
_EVALUATION_STATUS = {"new": "à traiter", "to_follow": "proposée, en attente de décision", "accepted": "validée", "rejected": "rejetée"}
_WORKFLOW_LABELS = {"a_traiter": "à traiter", "proposee_ccc": "proposée par le CC&C, en attente du DATR", "validee": "validée"}
_EVENT_LABELS = {
    "proposition_ccc": "proposition CC&C",
    "decision_datr": "validation DATR (par le statut)",
    "decision_ccc": "décision DATR : proposition CC&C validée",
    "decision_app": "décision DATR : proposition de l'application conservée",
    "decision_return": "décision DATR : renvoyée au CC&C",
}
_NAME_FIELDS = ("author", "datr_author", "validated_by", "actor", "actor_name", "decided_by", "decided_by_name")


def _value(row: pd.Series, name: str) -> str:
    return _cell(row[name]) if name in row.index and is_exposed_column(name) else ""


def _pair(macro: object, submacro: object) -> str:
    return f"{_cell(macro) or MISSING} / {_cell(submacro) or MISSING}"


def _truthy(text: str) -> bool:
    return text.strip().casefold() in {"true", "1", "oui", "yes"}


def _pipeline_lines(context: EntriesToolContext, row: pd.Series) -> list[str]:
    lines = ["2. Calcul du pipeline, étape par étape :"]
    if _value(row, "rule_macro") or _value(row, COL_RULE_ID):
        number = _rule_number(row[COL_RULE_ID]) if COL_RULE_ID in row.index else None
        detail = f" (règle {number})" if number is not None else " (aucune règle)"
        lines.append(f"  Règles : {_pair(_value(row, 'rule_macro'), _value(row, 'rule_sub_macro'))}{detail}")
    if _value(row, "q1_macro") or _value(row, "q1_sub_macro"):
        lines.append(f"  Historique Q-1 : {_pair(_value(row, 'q1_macro'), _value(row, 'q1_sub_macro'))}")
    if _value(row, COL_SOURCE) == "ML" or "ML" in (_value(row, "macro_resolved_by"), _value(row, "submacro_resolved_by")):
        lines.append("  Modèle ML : a fixé la catégorie (détail des facteurs : outil expliquer_prediction_ml).")
    solicited = _value(row, "ai_solicited")
    if solicited:
        if _truthy(solicited):
            outcome = _value(row, "ai_outcome")
            proposal = _pair(_value(row, "ai_macro"), _value(row, "ai_sub_macro"))
            lines.append(
                f"  Arbitrage IA : sollicitée, proposition {proposal}, {_AI_OUTCOME_LABELS.get(outcome, outcome or 'issue non précisée')}"
            )
        else:
            lines.append("  Arbitrage IA : non sollicitée")
    conflicts = [name for name in ("rule_conflict", "macro_conflict", "submacro_conflict") if _truthy(_value(row, name))]
    if conflicts:
        lines.append(f"  Conflits entre règles : {', '.join(conflicts)}")
    if _value(row, "workflow_macro_category"):
        lines.append(
            f"  Réévaluation : le calcul a donné {_pair(_value(row, 'workflow_macro_category'), _value(row, 'workflow_submacro_category'))}"
            + (f" ({_value(row, 'preexisting_status')})" if _value(row, "preexisting_status") else "")
        )
    if len(lines) == 1:
        lines.append("  aucune colonne de traçabilité par étape dans ce jeu de données.")
    return lines


def _result_lines(row: pd.Series) -> list[str]:
    lines = [f"3. Résultat du pipeline : {_pair(_value(row, COL_MACRO), _value(row, COL_SUBMACRO))}"]
    origins = [
        f"{label} : {_RESOLVED_BY_LABELS.get(_value(row, column), _value(row, column))}"
        for column, label in (("macro_resolved_by", "macro"), ("submacro_resolved_by", "sous-macro"))
        if _value(row, column)
    ]
    if origins:
        lines.append("  Étape qui a fixé chaque dimension : " + " ; ".join(origins))
    source = _value(row, COL_SOURCE)
    if source:
        lines.append(f"  Source de catégorisation : {_SOURCE_LABELS.get(source, source)} ({source})")
    if _value(row, "categorization_confidence"):
        lines.append(f"  Niveau de confiance : {_value(row, 'categorization_confidence')}")
    if _value(row, "categorization_confidence_detail"):
        lines.append(f"  Détail : {_value(row, 'categorization_confidence_detail')}")
    rationale = _value(row, "categorization_rationale")
    if rationale and source in ("AI_FALLBACK", "AI_UNRESOLVED"):
        lines.append(f"  Rationnel de l'IA : {rationale}")
    if _truthy(_value(row, "categorization_review_required")):
        lines.append("  Le pipeline a marqué cette écriture : revue humaine requise.")
    return lines


def _event_detail(detail: object, names_visible: bool) -> str:
    if not isinstance(detail, Mapping):
        return ""
    parts = [
        f"{key} : {_cell(value)}"
        for key, value in detail.items()
        if _cell(value) and not isinstance(value, (dict, list)) and (names_visible or key not in _NAME_FIELDS)
    ]
    return f" ({'; '.join(parts)})" if parts else ""


def _actions_lines(data: Mapping[str, Any]) -> list[str]:
    evaluation = data.get("evaluation") or {}
    visible = bool(data.get("names_visible"))

    def by(name: str) -> str:
        return f", par {evaluation[name]}" if visible and evaluation.get(name) else ""

    lines = ["4. Actions des utilisateurs :"]
    status = evaluation.get("status")
    lines.append(f"  Statut de l'évaluation : {_EVALUATION_STATUS.get(str(status), status or 'à traiter')}")
    if data.get("workflow_state"):
        lines.append(f"  Circuit de validation : {_WORKFLOW_LABELS.get(str(data['workflow_state']), data['workflow_state'])}")
    if evaluation.get("business_macro") or evaluation.get("business_submacro"):
        lines.append(f"  Proposition CC&C : {_pair(evaluation.get('business_macro'), evaluation.get('business_submacro'))}{by('author')}")
        for key, label in (("comment_label", "commentaire type"), ("reason", "motif"), ("ticket_link", "ticket")):
            if evaluation.get(key):
                lines.append(f"    {label} : {evaluation[key]}")
    if evaluation.get("datr_macro") or evaluation.get("datr_submacro"):
        lines.append(f"  Proposition DATR : {_pair(evaluation.get('datr_macro'), evaluation.get('datr_submacro'))}{by('datr_author')}")
        for key, label in (("datr_reason", "motif"), ("datr_ticket_link", "ticket")):
            if evaluation.get(key):
                lines.append(f"    {label} : {evaluation[key]}")
    if evaluation.get("final_macro"):
        when = f", le {evaluation['validated_at']}" if evaluation.get("validated_at") else ""
        lines.append(
            f"  Valeur finale validée : {_pair(evaluation.get('final_macro'), evaluation.get('final_submacro'))}{by('validated_by')}{when}"
        )
        if evaluation.get("final_comment"):
            lines.append(f"    commentaire : {evaluation['final_comment']}")
    events = [event for event in data.get("events") or [] if isinstance(event, Mapping)]
    if events:
        lines.append("  Chronologie :")
        for event in events[:_MAX_RESULT_ROWS]:
            actor = (
                f", par {event.get('actor_name') or event.get('actor')}"
                if visible and (event.get("actor_name") or event.get("actor"))
                else ""
            )
            kind = str(event.get("kind"))
            lines.append(
                f"    {event.get('created_at') or 'date inconnue'} : {_EVENT_LABELS.get(kind, kind)}{actor}"
                + _event_detail(event.get("detail"), visible)
            )
    elif len(lines) == 2:
        lines.append("  Aucune action enregistrée sur cette écriture.")
    if not visible:
        lines.append("  Les noms des personnes ne sont visibles que pour les profils manager et administrateur.")
    return lines


def _exec_history(context: EntriesToolContext, params: dict) -> str:
    if context.control_id != CATEGORIZATION_CONTROL_ID:
        return "L'histoire de la catégorisation ne concerne qu'une exécution de manual_entries_categorization."
    found, approximate, searched = find_entries(context.df, params.get("identifiant"), params.get("ligne"))
    if found.empty:
        return _not_found(context, params.get("identifiant"), params.get("ligne"), searched)
    if len(found) > 1:
        columns = [name for name in (COL_KEY, COL_DOCUMENT, COL_ROW, COL_MACRO, COL_SUBMACRO) if name in found.columns]
        return f"{len(found)} écritures correspondent : précise le paramètre « ligne ».\n" + _table(
            found[columns].head(20), total=len(found)
        )
    row = found.iloc[0]
    lines = [f"Histoire de la catégorisation de l'écriture {_value(row, COL_KEY) or str(params.get('identifiant')).strip()} :"]
    if approximate:
        lines.append("Correspondance approchée sur l'identifiant (zéros de tête ou suffixe « .0 »).")
    source_pair = (
        _pair(_value(row, "Macro_Category"), _value(row, "Submacro_Category"))
        if "Macro_Category" in row.index
        else _pair(_value(row, "preexisting_macro_category"), _value(row, "preexisting_submacro_category"))
    )
    lines.append(f"1. Fichier source : {source_pair}")
    lines.extend(_pipeline_lines(context, row))
    lines.extend(_result_lines(row))
    current = _pair(_value(row, COL_MACRO), _value(row, COL_SUBMACRO))
    if context.actions is None:
        lines.append("4. Actions des utilisateurs : non disponibles pour cette exécution.")
        lines.append(f"Catégorie en vigueur : {current} (résultat du pipeline)")
    else:
        data = context.actions(row)
        if not data.get("available"):
            reason = data.get("reason") or "source d'évaluation absente"
            lines.append(f"4. Actions des utilisateurs : indisponibles ({reason}).")
            lines.append(f"Catégorie en vigueur : {current} (résultat du pipeline)")
        else:
            lines.extend(_actions_lines(data))
            evaluation = data.get("evaluation") or {}
            effective = _pair(evaluation.get("effective_macro"), evaluation.get("effective_submacro"))
            modified = "modifiée par les utilisateurs" if evaluation.get("categories_modified") else "inchangée par les utilisateurs"
            lines.append(f"Catégorie en vigueur : {effective} ({modified})")
    lines.append(_perimeter(context))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Classification à la demande, avec le service d'arbitrage du pipeline
# ---------------------------------------------------------------------------
# Un lot d'arbitrage : la réponse reste lisible et arrive en quelques secondes. Au-delà, un traitement de fond
# est plus adapté que la conversation.
_MAX_PROPOSALS = 30
_PROPOSAL_MODES = {
    "complet": "full",
    "sous_macro": "submacro_only",
    "sousmacro": "submacro_only",
    "full": "full",
    "submacroonly": "submacro_only",
}
_MAX_COMMENT_CHARS = 200


def _requested_identifiers(params: dict) -> list[tuple[object, object]]:
    many, one = params.get("identifiants"), params.get("identifiant")
    if many is not None:
        if one is not None:
            raise ToolInputError("indique soit « identifiants » (liste), soit « identifiant »")
        if not isinstance(many, list) or not many:
            raise ToolInputError("identifiants attend une liste non vide de clés « document|ligne »")
        return [(item, None) for item in dict.fromkeys(str(item).strip() for item in many)]
    if one is None:
        raise ToolInputError("identifiant ou identifiants requis")
    return [(one, params.get("ligne"))]


def _facts_lines(context: EntriesToolContext, row: pd.Series) -> list[str]:
    """Faits vérifiables qui accompagnent une proposition : ils viennent des données, pas du modèle."""
    facts: list[str] = []
    facts.extend(_event_code_lines(context, row))
    number = _rule_number(row[COL_RULE_ID]) if COL_RULE_ID in row.index else None
    if number is not None:
        facts.append(f"Règle {number} : {_pair(_value(row, 'rule_macro'), _value(row, 'rule_sub_macro'))}")
    if _value(row, "q1_macro") and _value(row, "q1_macro") != MISSING:
        facts.append(f"Historique Q-1 : {_pair(_value(row, 'q1_macro'), _value(row, 'q1_sub_macro'))}")
    if _value(row, COL_SOURCE) == "ML":
        facts.append("Catégorie actuelle fixée par le modèle ML (facteurs : outil expliquer_prediction_ml)")
    comment = _value(row, "Accounting_Entry_Comment")
    if comment:
        facts.append(f"Commentaire comptable : {comment[:_MAX_COMMENT_CHARS]}{'…' if len(comment) > _MAX_COMMENT_CHARS else ''}")
    return facts


def _proposal_lines(context: EntriesToolContext, row: pd.Series, proposal: Mapping[str, Any]) -> list[str]:
    current = _pair(_value(row, COL_MACRO), _value(row, COL_SUBMACRO))
    source = _value(row, COL_SOURCE)
    lines = [f"Écriture {_value(row, COL_KEY)} :", f"  Catégorie actuelle : {current}" + (f" (source {source})" if source else "")]
    rationale = _cell(proposal.get("rationale"))
    macro, submacro = _cell(proposal.get("macro")) or MISSING, _cell(proposal.get("submacro")) or MISSING
    if proposal.get("technical_failure"):
        lines.append("  Aucune proposition : échec technique de l'appel au modèle. Réessaie plus tard ou catégorise à la main.")
    elif MISSING in (macro, submacro):
        lines.append(f"  Le modèle n'a pas trouvé de couple complet (proposition incomplète : {macro} / {submacro}).")
        if rationale:
            lines.append(f"  Rationnel : {rationale}")
    else:
        confidence = proposal.get("confidence")
        level = (
            f" (confiance {round(100 * float(confidence))} %)" if isinstance(confidence, (int, float)) and math.isfinite(confidence) else ""
        )
        lines.append(f"  Proposition : {macro} / {submacro}{level}")
        lines.append(f"  Rationnel : {rationale or 'non fourni par le modèle'}")
        if f"{macro} / {submacro}" != current:
            lines.append("  Différente de la catégorie actuelle.")
        else:
            lines.append("  Identique à la catégorie actuelle.")
    facts = _facts_lines(context, row)
    if facts:
        lines.append("  Éléments vérifiables dans les données :")
        lines.extend(f"    - {fact}" for fact in facts)
    return lines


def _exec_propose(context: EntriesToolContext, params: dict) -> str:
    if context.control_id != CATEGORIZATION_CONTROL_ID:
        return "La classification macro / sous-macro ne concerne qu'une exécution de manual_entries_categorization."
    if context.categorize is None:
        return "Classification à la demande indisponible pour cette exécution (service d'arbitrage non configuré)."
    raw_mode = params.get("mode", "complet")
    mode = _PROPOSAL_MODES.get(_folded(raw_mode)) if isinstance(raw_mode, str) else None
    if mode is None:
        raise ToolInputError("mode vaut « complet » (macro et sous-macro) ou « sous_macro » (macro actuelle conservée)")
    requested = _requested_identifiers(params)
    if len(requested) > _MAX_PROPOSALS:
        raise ToolInputError(
            f"{len(requested)} écritures demandées : la classification dans la conversation porte sur au plus {_MAX_PROPOSALS} "
            "écritures à la fois. Pour un volume plus large, il faut un traitement de fond."
        )
    rows: list[pd.Series] = []
    skipped: list[str] = []
    for identifier, line in requested:
        found, _, _ = find_entries(context.df, identifier, line)
        label = str(identifier).strip() + (f", ligne {line}" if line is not None and str(line).strip() else "")
        if found.empty:
            skipped.append(f"{label} : introuvable dans cette exécution")
        elif len(found) > 1:
            skipped.append(f"{label} : {len(found)} écritures correspondent, précise la ligne")
        elif mode == "submacro_only" and _value(found.iloc[0], COL_MACRO) in ("", MISSING):
            skipped.append(f"{label} : pas de macro à conserver, utilise le mode « complet »")
        else:
            rows.append(found.iloc[0])
    lines: list[str] = []
    if rows:
        selection = pd.DataFrame(rows)
        proposals = context.categorize(selection, mode)
        if len(proposals) != len(rows):
            raise ToolInputError("réponse de classification incomplète")
        title = "macro et sous-macro" if mode == "full" else "sous-macro, macro actuelle conservée"
        lines.append(f"Propositions de classification ({title}), par le service d'arbitrage IA du pipeline :")
        for row, proposal in zip(rows, proposals, strict=True):
            lines.extend(_proposal_lines(context, row, proposal))
    if skipped:
        lines.append("Non classées :")
        lines.extend(f"  {item}" for item in skipped)
    lines.append(
        "Ce sont des propositions : rien n'est enregistré. Pour les appliquer, l'utilisateur passe par l'écran d'évaluation "
        "(proposition CC&C, puis validation DATR)."
    )
    lines.append(_perimeter(context))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Explication d'une prédiction ML (valeurs SHAP)
# ---------------------------------------------------------------------------
_MAX_FACTORS = 8
_NEGLIGIBLE_WEIGHT = 0.005  # sous l'arrondi affiché (deux décimales)


def _signed(value: float) -> str:
    return f"{value:+.2f}"


def _factor_line(contribution: Any) -> str:
    value = contribution.value if len(contribution.value) <= _MAX_EXAMPLE_CHARS else contribution.value[:_MAX_EXAMPLE_CHARS] + "…"
    line = f"    {contribution.column} = {value or '(vide)'} : {_signed(contribution.weight)}"
    if contribution.terms:
        terms = ", ".join(
            f"« {term} » {'présent' if present else 'absent'} ({_signed(weight)})" for term, weight, present in contribution.terms
        )
        line += f" ; termes les plus influents : {terms}"
    return line


def _section_lines(section: Any, first: bool) -> list[str]:
    if first:
        title = f"  Ce qui a pesé pour « {section.title} »"
    else:
        title = f"  Ce qui fait la différence ({section.title})"
    lines = [f"{title} ({section.unit} ; valeur de base {section.base:.2f}, total {section.output:.2f}) :"]
    contributions = [item for item in section.contributions if abs(item.weight) >= _NEGLIGIBLE_WEIGHT]
    for contribution in contributions[:_MAX_FACTORS]:
        lines.append(_factor_line(contribution))
    rest = contributions[_MAX_FACTORS:]
    if rest:
        lines.append(f"    ... {len(rest)} autres colonnes, poids cumulé {_signed(sum(item.weight for item in rest))}")
    silent = len(section.contributions) - len(contributions)
    if silent:
        lines.append(
            f"    {silent} autre{'s' if silent > 1 else ''} colonne{'s' if silent > 1 else ''} sans influence notable sur ce calcul."
        )
    return lines


def _exec_ml_explanation(context: EntriesToolContext, params: dict) -> str:
    if context.control_id != CATEGORIZATION_CONTROL_ID:
        return "Le modèle ML ne concerne qu'une exécution de manual_entries_categorization."
    found, approximate, searched = find_entries(context.df, params.get("identifiant"), params.get("ligne"))
    if found.empty:
        return _not_found(context, params.get("identifiant"), params.get("ligne"), searched)
    if len(found) > 1:
        columns = [name for name in (COL_KEY, COL_DOCUMENT, COL_ROW, COL_MACRO, COL_SUBMACRO, COL_SOURCE) if name in found.columns]
        return f"{len(found)} écritures correspondent : précise le paramètre « ligne ».\n" + _table(
            found[columns].head(20), total=len(found)
        )
    row = found.iloc[0]
    key = _value(row, COL_KEY) or str(params.get("identifiant")).strip()
    if context.explain_ml is None:
        return f"Explication ML indisponible pour l'écriture {key} : aucun modèle ML n'est déployé pour cette exécution."
    data = context.explain_ml(row)
    if not data.get("available"):
        return f"Explication ML indisponible pour l'écriture {key} : {data.get('reason') or 'modèle non chargé'}."
    explanation = data["explanation"]
    lines = [f"Explication de la prédiction ML pour l'écriture {key}, modèle {data.get('model_id')} ({explanation.model_kind}) :"]
    if approximate:
        lines.append("Correspondance approchée sur l'identifiant (zéros de tête ou suffixe « .0 »).")
    decided = _value(row, COL_SOURCE) == "ML" or "ML" in (_value(row, "macro_resolved_by"), _value(row, "submacro_resolved_by"))
    if decided:
        lines.append("Cette écriture a été catégorisée par le modèle ML dans cette exécution.")
    else:
        lines.append(
            "Cette écriture n'a pas été catégorisée par le modèle ML dans cette exécution (source "
            f"{_value(row, COL_SOURCE) or 'inconnue'}) : ce que dirait le modèle est donné à titre indicatif."
        )
    if data.get("imposed_macro"):
        lines.append(f"La macro {data['imposed_macro']} était déjà fixée : le modèle n'a choisi que la sous-macro.")
    if not explanation.candidates:
        lines.append("Le modèle ne propose aucune catégorie pour cette écriture.")
        return "\n".join(lines)
    lines.append("Propositions du modèle (scores non calibrés : ce ne sont pas des probabilités) :")
    lines.extend(
        f"  {rank}. {item['macro']} / {item['submacro']} : score {float(item['score']):.2f}"
        for rank, item in enumerate(explanation.candidates, 1)
    )
    method = (
        "valeurs SHAP exactes calculées par LightGBM"
        if explanation.model_kind == "LightGBM"
        else "contributions le long du chemin de l'arbre"
    )
    lines.append(f"Facteurs ({method}) ; un poids positif pousse vers la catégorie, un poids négatif l'en éloigne :")
    for position, section in enumerate(explanation.sections):
        lines.extend(_section_lines(section, first=position == 0 or explanation.model_kind != "LightGBM"))
    if explanation.unknown_features:
        lines.append(
            f"Valeurs inconnues du modèle : {', '.join(explanation.unknown_features)} (jamais vues à l'entraînement : elles pèsent peu ou pas)."
        )
    lines.append(
        "Lecture : une contribution dit ce qui a pesé dans le calcul du modèle, pas la cause comptable de la catégorie. "
        "Deux colonnes liées (par exemple compte et section) peuvent se partager le poids de façon arbitraire."
    )
    lines.append(_perimeter(context))
    return "\n".join(lines)
