"""Sources qu'un traitement sait ignorer : facultatives quel que soit le document du contrôle.

Le document peut toujours rendre une source facultative (`required: false`) ; cette liste couvre
les sources dont le code lui-même se passe, pour que toutes les versions et tous les environnements
les traitent de la même façon.
"""

OPTIONAL_BY_DESIGN: dict[str, frozenset[str]] = {
    # od_data_generation.py : `_directory` accepte des annuaires absents ; le nom de l'opérateur
    # vient alors du mapping des utilisateurs (mapping_user_department).
    "od_data_generation": frozenset({"directory_windows", "directory_people"}),
}


def optional_by_design(control_id: str) -> frozenset[str]:
    """Les sources facultatives par construction pour ce contrôle (vide le plus souvent)."""
    return OPTIONAL_BY_DESIGN.get(control_id, frozenset())
