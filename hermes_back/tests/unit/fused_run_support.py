"""Définitions de test du run fusionné « Écritures manuelles » (enrichissement OD puis catégorisation).

Module d'appui partagé par les tests `test_fused_run_*` : il ne contient aucun test.
"""

from pathlib import Path
from typing import Any

from app.core import control_store

CATEGORIZATION = "manual_entries_categorization"
OD = "od_data_generation"


def enrichment_definition(*, transform_ref: str = "passthrough.copy@v1", rule_status: str = "ko") -> dict[str, Any]:
    """Enrichissement à une source, avec un contrôle de cohérence : le PCI ne doit pas être « Missing »."""
    return {
        "control_id": OD,
        "label": "Enrichissement OD (test)",
        "data_ingestion": {"sources": {"entries_od": {"mode": "csv", "separator": ";"}}},
        "data_transformation": {"engine": "python", "transform_ref": transform_ref, "params": {}},
        "process_control": {
            "identity_columns": ["Key"],
            "rules": [
                {
                    "name": "pci_missing",
                    "status": rule_status,
                    "any_of": [{"column": "PCI_Classification", "op": "eq", "value": "Missing"}],
                }
            ],
        },
    }


def categorization_definition(
    *, enrichment: bool = True, transform_ref: str = "manual_entries_categorization.apply_rules@v1", q1_required: bool = False
) -> dict[str, Any]:
    """Catégorisation avec ses trois sources ; `enrichment` ajoute le bloc qui en fait un run fusionné."""
    definition: dict[str, Any] = {
        "control_id": CATEGORIZATION,
        "label": "Écritures manuelles (test)",
        "data_ingestion": {
            "sources": {
                "synthese_od": {"mode": "csv", "separator": ";", "encoding": "utf-8-sig"},
                "synthese_od_q1": {"mode": "csv", "separator": ";", "required": q1_required},
                "mapping_categorization": {"mode": "xlsx", "sheet": "Mapping", "cell_range": "A1:Z100", "required": False},
            }
        },
        "data_transformation": {
            "engine": "python",
            "transform_ref": transform_ref,
            "params": {"rules_source": "inline", "categorization_rules": []},
        },
        "process_control": {},
    }
    if enrichment:
        definition["enrichment"] = {"control_id": OD}
    return definition


def save_controls(controls_root: Path, **definitions: dict[str, Any]) -> None:
    """Enregistre chaque définition comme nouvelle version champion de son contrôle."""
    for definition in definitions.values():
        control_store.save_version(controls_root, definition["control_id"], definition)
