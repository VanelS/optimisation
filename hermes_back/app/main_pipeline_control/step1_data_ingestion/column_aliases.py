"""Normalisation des noms de colonnes et de feuilles FR → EN.

Certains fichiers de données sont exportés en français (ex : List_of_perimeters
depuis eMatch en locale FR), d'autres en anglais. Ce module centralise la table
de correspondance et la logique de normalisation utilisée à l'ingestion, AVANT
que les DataFrames ne transitent vers les transformations.

Stratégie colonnes :
  1. Table fixe COLUMN_ALIASES_FR_TO_EN : seule source de vérité pour le renommage.
     Toute nouvelle correspondance FR manquante doit y être ajoutée explicitement.
  2. Colonnes EN natives (_EN_PASSTHROUGH_NAMES) : jamais retouchées.
  3. Colonnes sans correspondance : conservées telles quelles (pas de perte silencieuse).

  Pas de fuzzy fallback sur les colonnes : sur des fichiers à 100+ colonnes EN,
  le fuzzy génère des faux positifs catastrophiques (ex: "Section" → "Section description").

Stratégie feuilles :
  1. Table fixe SHEET_ALIASES_FR_TO_EN.
  2. Fuzzy fallback (seuil FUZZY_SCORE_CUTOFF) : acceptable car le nombre de feuilles
     est toujours faible (< 20).
"""
from __future__ import annotations
import logging
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    import pandas as pd
logger = logging.getLogger(__name__)
# ---------------------------------------------------------------------------
# Seuil de similarité pour le fuzzy fallback (0-100)
# ---------------------------------------------------------------------------
FUZZY_SCORE_CUTOFF = 85
# ---------------------------------------------------------------------------
# Table de correspondance FR → EN (noms de colonnes)
#
# Construite d'après :
#   - PROD_20250930_Liste_des_perimetres.xlsx  (feuille List_of_perimeters)
#   - BM_Sections_Courantes_*.xlsx             (feuille BM_Sections_Courantes)
# ---------------------------------------------------------------------------
COLUMN_ALIASES_FR_TO_EN: dict[str, str] = {
    # ── Export OD ───────────────────────────────────────────────────────────
    "Entité": "Entity",
    "Groupe de livres": "Ledger_Group",
    "Activité": "Activity",
    "Code Activité contrepartie": "Counterparty_Activity_Code",
    "Code Norme": "Normative_Code",
    "Application de gestion": "Management_Application",
    "Application remettante": "Accounting_Application",
    "Trade ID": "TradeID",
    "N° Contrat BO": "BO_Contract_Nb",
    "Lien deal externe - deal refi": "Link_ExternalDeal_RefiDeal",
    "code ISIN": "ISIN_Code",
    "Code Interprétation": "Interpretation_Code",
    "Libellé long PCI": "PCI_Description",
    "Code événement comptable": "Accounting_Event_Code",
    "Code produit RDJ": "RDJ_Product_Code",
    "Code Opération": "Operation_Code",
    "Date comptable": "Accounting_Date",
    "Date valeur": "Value_Date",
    "Date de valeur GEAC": "GEAC_Value_Date",
    "Devise origine": "Origin_Ccy",
    "Devise de comptabilisation": "Accounting_Ccy",
    "Date Interprétation Comptable": "Accounting_Interpretation_Date",
    "Type de stratégie": "Strategy_Type",
    "Intention de gestion French": "French_Accounting_Management_Intention",
    "Type de couverture": "Hedging_Type",
    "Référence du book (back)": "Back_Book_Reference",
    "Montant net en devise de compta": "Net_Amount_Accounting_Ccy",
    "Montant net en devise de base": "Net_Amount_Base_Ccy",
    "Libellé Ecriture": "Accounting_Entry_Comment",
    "Code transaction": "Transaction_Code",
    "Mnemo Tiers FM": "Mnemo_External_Party_FM",
    "Contrepartie externe": "External_Counterparty",
    "Date fin de Contrat": "Contract_End_Date",
    "Date début de Contrat": "Contract_Start_Date",
    "Exercice": "Closing_Year",
    "Période comptable": "Closing_Month",
    "Devise de base": "Base_Ccy",
    "Date imputation": "Imputation_Date",
    "Macro Catégorie d'OD": "Macro_Category_OD",
    "Identifiant du Valideur ou Recycleur": "Validator_ID",
    "Identifiant de l'Opérateur de Saisie": "Operator_ID",
    "Code événement de gestion": "Management_Event_Code",
    "Livre": "Ledger",
    "Ligne transaction": "Transaction_Line",
    "Niveau 2": "Level_2",
    "N° document": "Document_Nb",
    "N° ligne écriture GL": "Writing_Ledger_Row_Nb",
    "Ref Lien": "Link_Ref",
    "Référence contrat MSC": "MSC_Contract_Reference",
    # ── List_of_perimeters ──────────────────────────────────────────────────
    "Sous-section": "Sub-section",
    "Type de section": "Section type",
    "Resp. opérationnelle": "Operationnal responsibility",
    "Responsable pôle": "Unit manager",
    "Responsable section": "Section manager",
    "Resp. pôle hebdo": "Unit manager weekly",
    "Resp. section hebdo": "Section manager weekly",
    "Financement": "Financing",
    "Métier synthèse fin.": "Financing business",
    "Bu 5 - domaine": "Bu 5 - domain",
    "Bu 6 - périmètre": "Bu 6 - perimeter",
    "Bu 7 - sous-périmètre": "Bu 7 - sub-perimeter",
    "Entité comptable": "Accounting entity",
    "Localisation": "Location",
    "Localisation sous-section": "Sub-section location",
    "Devise de ref.": "Reference currency",
    "Closing compta": "Accounting closing",
    "Closing éco": "Economic closing",
    "Habilitation change": "Habilitation change",
    "Publié madonne": "Published madonne",
    "Suivi madonne": "Followed madonne",
    "Suivi ematch": "Followed ematch",
    "Suivi eco": "Followed eco",
    "Compta plateforme paris": "Compta plateforme paris",
    "Type section edn": "Section type edn",
    "Périmètre edn": "Perimeter edn",
    "Nom domaine": "Domain name",
    "Nom périmètre": "Perimeter name",
    "Nom sous périmètre": "Sub-perimeter name",
    "Pl ifrs book manager": "Pl ifrs book manager",
    "Libellé section": "Section label",
    "Compta en norme fr": "French accounting standard",
    "Compta en norme ifrs": "IFRS accounting standard",
    "Eco norme ifrs ematch": "IFRS economic standard ematch",
    "Source referentiel": "Reference source",
    "Desactivé": "Desactivated",
    "Commentaire": "Comment",
    # Variantes connues
    "Désactivé": "Desactivated",
    "Référence source": "Reference source",
    "Libelle section": "Section label",
    "Responsable pole": "Unit manager",
    "Resp. operationnelle": "Operationnal responsibility",
    # Nouveau List_of_perimeters (Ticket-2893) : les libellés BU5 à BU7 portent le suffixe « name »
    "Bu5 - domain name": "Domain name",
    "Bu6 - perimeter name": "Perimeter name",
    "Bu7 - sub-perimeter name": "Sub-perimeter name",
    # ── BM_Sections_Courantes ───────────────────────────────────────────────
    # Les colonnes EN du BM sont déjà en anglais — mais on garde les variantes FR
    # au cas où un export francisé arriverait.
    "Description section": "Section description",
    "Type section": "Section Type",
    "Desactivé(e)": "Deactivated",
    "Désactivé(e)": "Deactivated",
    "Entité légale": "Legal entity",
    "Commentaires": "Comments",
    "Statut version": "Version status",
    "Habilitation à gérer la position de change": "Habilitation change",
}
# ---------------------------------------------------------------------------
# Table de correspondance FR → EN (noms de feuilles)
# ---------------------------------------------------------------------------
SHEET_ALIASES_FR_TO_EN: dict[str, str] = {
    "Liste des périmètres": "List_of_perimeters",
    "Liste_des_perimetres": "List_of_perimeters",
    "Sections courantes": "BM_Sections_Courantes",
    "BM sections courantes": "BM_Sections_Courantes",
    # Variantes sans accents
    "Liste des perimetres": "List_of_perimeters",
}
# Ensemble des noms EN canoniques produits par la table de correspondance
_EN_COLUMN_NAMES: frozenset[str] = frozenset(COLUMN_ALIASES_FR_TO_EN.values())
# Colonnes EN "natives" qui ne doivent JAMAIS être retouchées, même par le
# fuzzy fallback. Ce sont des noms métier corrects dans les fichiers EN.
# Toute colonne présente dans ce set est laissée intacte.
_EN_PASSTHROUGH_NAMES: frozenset[str] = frozenset(
    {
        # Colonnes List_of_perimeters (EN)
        "Section",
        "Sub-section",
        "Section type",
        "Service",
        "Operationnal responsibility",
        "Unit manager",
        "Section manager",
        "Financing",
        "Financing business",
        "Business unit 3",
        "Business unit 4",
        "Bu 5 - domain",
        "Bu 6 - perimeter",
        "Bu 7 - sub-perimeter",
        "Accounting entity",
        "Entity",
        "Area",
        "Location",
        "Reference currency",
        "Accounting closing",
        "Economic closing",
        "Domain name",
        "Section label",
        "Reference source",
        "Desactivated",
        "Comment",
        "Followed madonne",
        "Followed ematch",
        "Followed eco",
        # Colonnes BM_Sections_Courantes (EN)
        "Section Code",
        "Section description",
        "Section Type",
        "Products Traded",
        "Legal entity",
        "Legal status",
        "Business Unit 1",
        "Business Unit 2",
        "Business Unit 3",
        "Business Unit 4",
        "Business Unit 5",
        "Business Unit 6",
        "Business Unit 7",
        "Business Unit 8",
        "Deactivated",
        "Comments",
        "Version",
        "Version status",
        # Colonnes techniques (_source_*)
        "_source_row",
        "_source_sheet",
        "_source_name",
        "_source_file",
    }
)
def normalize_columns(df: pd.DataFrame, source_hint: str = "") -> pd.DataFrame:
    """Renomme les colonnes FR vers leurs équivalents EN canoniques.

    1. Applique la table fixe COLUMN_ALIASES_FR_TO_EN.
    2. Pour les colonnes non trouvées dans la table, tente un fuzzy match
       contre les valeurs cibles EN (seuil FUZZY_SCORE_CUTOFF).
    3. Toute colonne sans correspondance est conservée sans modification.

    Args:
        df:          DataFrame dont on veut normaliser les colonnes.
        source_hint: Nom de la source (pour les logs), ex. "perimeters".

    Returns:
        Un nouveau DataFrame avec les colonnes renommées.
    """
    rename_map: dict[str, str] = {}
    # Colonnes à ne pas toucher : déjà EN native (passthrough) ou cible EN connue
    skip = _EN_PASSTHROUGH_NAMES | _EN_COLUMN_NAMES
    for col in df.columns:
        if col in skip:
            continue  # déjà en anglais, laisser intact
        if col in COLUMN_ALIASES_FR_TO_EN:
            target = COLUMN_ALIASES_FR_TO_EN[col]
            if target not in df.columns:  # éviter un doublon
                rename_map[col] = target
                logger.debug(
                    "[normalize_columns] %s : '%s' → '%s' (table fixe)",
                    source_hint,
                    col,
                    target,
                )
        # Pas de fuzzy fallback sur les colonnes : trop de faux positifs sur les
        # fichiers avec de nombreuses colonnes EN (ex: BM_Sections_Courantes, 158 cols).
        # Toute correspondance manquante doit être ajoutée à COLUMN_ALIASES_FR_TO_EN.
    return df.rename(columns=rename_map)
def normalize_sheet_name(sheet: str) -> str:
    """Retourne le nom de feuille EN canonique, ou le nom original si inconnu."""
    if sheet in SHEET_ALIASES_FR_TO_EN:
        canonical = SHEET_ALIASES_FR_TO_EN[sheet]
        logger.debug("[normalize_sheet_name] '%s' → '%s' (table fixe)", sheet, canonical)
        return canonical
    # Fuzzy sur les clés de la table FR et les valeurs EN
    try:
        from rapidfuzz import process as fuzz_process
        all_known = list(SHEET_ALIASES_FR_TO_EN.keys()) + list(SHEET_ALIASES_FR_TO_EN.values())
        match = fuzz_process.extractOne(sheet, all_known, score_cutoff=FUZZY_SCORE_CUTOFF)
        if match:
            # Résoudre jusqu'à la valeur EN finale
            candidate = match[0]
            canonical = SHEET_ALIASES_FR_TO_EN.get(candidate, candidate)
            logger.warning(
                "[normalize_sheet_name] fuzzy match '%s' → '%s' (via '%s', score=%.0f%%)",
                sheet,
                canonical,
                candidate,
                match[1],
            )
            return canonical
    except ImportError:
        pass
    return sheet
def _fuzzy_match_column(col: str, source_hint: str) -> str | None:
    """Tente un fuzzy match de `col` contre les noms EN canoniques.

    Retourne le nom EN si le score dépasse FUZZY_SCORE_CUTOFF, sinon None.
    """
    try:
        from rapidfuzz import process as fuzz_process
    except ImportError:
        return None
    # Pool : valeurs EN de la table + noms EN déjà connus
    pool = list(_EN_COLUMN_NAMES)
    match = fuzz_process.extractOne(col, pool, score_cutoff=FUZZY_SCORE_CUTOFF)
    if match:
        logger.warning(
            "[normalize_columns] %s : fuzzy match '%s' → '%s' (score=%.0f%%)",
            source_hint,
            col,
            match[0],
            match[1],
        )
        return match[0]
    return None
