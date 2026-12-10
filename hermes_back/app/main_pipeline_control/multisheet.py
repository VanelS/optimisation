"""Définition centralisée des expansions multi-onglets.

Un seul endroit pour définir quels onglets supplémentaires d'un fichier xlsx
doivent être lus en plus de l'onglet principal. Consulté par :
  - `graph/nodes.py` au moment de l'ingestion
  - `api/controls.py` au moment de la validation de source (validate-source)

Clé   : (control_id, source_name)
Valeur: {nom_virtuel_source: nom_onglet_excel}
"""
# Feuilles Excel attendues au-delà de la feuille principale (`SourceParams.sheet`).
# Chaque entrée définit des "sources virtuelles" qui sont extraites du même fichier
# physique mais lues depuis des onglets différents.
MULTISHEET_EXPANSIONS: dict[tuple[str, str], dict[str, str]] = {
    ("section_setting", "setting"): {
        "setting_bu": "DefaultService_BU_Section",
        "setting_entity": "Default_EntityService",
        "setting_type": "Section_Type_NotEligible",
        "setting_porto": "Manager_List_PortoSide",
    },
}
# Renommages d'onglets acceptés : si l'onglet attendu est absent mais que son
# alias est présent, l'ingestion se rabat sur l'alias sans erreur.
SHEET_FALLBACKS: dict[str, str] = {
    "DefaultService_BU_Section": "BU_Eligible",
    "BU_Eligible": "DefaultService_BU_Section",
}


def covered_sources(control_id: str, reference_tables: dict | None) -> set[str]:
    """Sources dont tous les onglets sont fournis par les tables stockées avec la version.

    Une source couverte devient facultative : sans fichier déposé, le run lit les tables
    enregistrées ; avec un fichier, le fichier l'emporte pour ce run.
    """
    if not reference_tables:
        return set()
    return {
        source
        for (expansion_control, source), sheets in MULTISHEET_EXPANSIONS.items()
        if expansion_control == control_id and all(sheet in reference_tables for sheet in sheets.values())
    }
