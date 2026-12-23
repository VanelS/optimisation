"""Jeu OD complet et sans anomalie, pour les tests d'origine des anomalies : chaque test y change une seule chose."""

from typing import Any

import pandas as pd

from app.main_pipeline_control.step2_data_transformation.transform import od_anomaly_origins, od_data_generation

ENTRIES: dict[str, list[str]] = {
    "Entity": ["NX000", "ZZ123"],
    "Activity": ["XXA12", "XXB07"],
    "Accounting_Application": ["SAP", "SAP"],
    "Management_Application": ["MGT", "MGT"],
    "PCI": ["601000", "702000"],
    "Base_Ccy": ["USD", "EUR"],
    "Operator_ID": ["jope", "jope"],
    "Validator_ID": ["vali", "vali"],
    "Document_Nb": ["0004512345", "0004512346"],
    "Writing_Ledger_Row_Nb": ["12", "1"],
    "Normative_Code": ["FRE", "FRE"],
    "Net_Amount_Base_Ccy": ["1500000,50", "-4000000"],
    "PCI_Description": ["Fees", "Autres"],
}
ACCOUNTS = {"Code": ["601000", "702000"], "Accounts type": ["STANDARD", "STANDARD"]}
PERIMETERS = {
    "Section": ["A12", "B07"],
    "Sub-section": ["A12", "B07"],
    "Service": ["CMF", "CMF"],
    "Accounting entity": ["NX000", "ZZ123"],
    "Business unit 3": ["Global Markets", "Global Markets"],
    "Bu 5 - domain": ["Rates", "Rates"],
}


def frame(base: dict[str, list[str]], **columns: list[str]) -> pd.DataFrame:
    """La table de base, une ou plusieurs colonnes remplacées."""
    return pd.DataFrame(base | columns)


def sources(**frames: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Les treize sources obligatoires d'un run OD où tout se trouve ; `frames` en remplace."""
    clean = {
        "entries_od": frame(ENTRIES),
        "accounts": frame(ACCOUNTS),
        "accounting_entities": pd.DataFrame(
            {"Code": ["NX000", "ZZ123"], "Description": ["Entité A", "Entité Z"], "Short label": ["EA", "EZ"], "Area": ["EMEA", "EMEA"]}
        ),
        "perimeters": frame(PERIMETERS),
        "excluded_sections": pd.DataFrame({"Section": [], "Exclusion p/l": [], "Comment": []}),
        "fx_rates": pd.DataFrame({"Ccy": ["EUR", "USD"], "Rate front": [1.0, 0.9]}),
        "ematch_correction_details": pd.DataFrame({"OD_KEY": [], "STATUT_CORRECTION_LIBELLE": []}),
        "mapping_pci_exception": pd.DataFrame({"PCI": [], "Is_PCI_Excluded": [], "PCI_Classification": []}),
        "mapping_section_exception": pd.DataFrame({"Section": []}),
        "mapping_bu_agr": pd.DataFrame({"BU3_BU5_FullName": ["Rates"], "BU3_BU5_ShortName": ["RAT"]}),
        "mapping_app_passage": pd.DataFrame({"Accounting_Application": ["SAP"], "Writing_Output_Typology": ["W"], "Entry_Type": ["Manu."]}),
        "mapping_user_department": pd.DataFrame(
            {"ID_Letter": ["jope", "vali"], "Operator_Name": ["Jo Pe", "Va Li"], "Department": ["FDI", "FDI"]}
        ),
        "mapping_app_description": pd.DataFrame({"Management_Application": ["MGT"], "Management_Application_Description": ["Appli"]}),
    }
    return clean | frames


def diagnosis(data: dict[str, pd.DataFrame]) -> tuple[dict[str, Any], pd.DataFrame]:
    """Résumé et détail des origines pour ce jeu de sources, sur la synthèse que rend le traitement OD."""
    synthesis, _stats = od_data_generation.build(data)
    return od_anomaly_origins.diagnose(synthesis, data)


def origins(data: dict[str, pd.DataFrame]) -> dict[str, Any]:
    """Origines par colonne contrôlée."""
    return diagnosis(data)[0]["columns"]


def only(found: dict[str, Any], column: str) -> dict[str, Any]:
    """L'unique origine de cette colonne contrôlée."""
    (origin,) = found[column]["origins"]
    return origin
