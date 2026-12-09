"""L'état circulant entre les 4 nœuds.

Il ne transporte PAS de DataFrame : il transporte des chemins de fichiers. Un état
qui porte un DataFrame rend le graphe non sérialisable (donc pas de checkpoint, pas
de reprise), fait grossir la mémoire proportionnellement au volume, et surtout : le
fichier intermédiaire *est* la preuve d'audit.
"""

from typing import TypedDict


class ControlState(TypedDict, total=False):
    """État partagé. Les clés absentes valent None tant que le nœud n'a pas tourné."""

    # Identité de l'exécution
    control_id: str
    control_version: str
    control_date: str | None
    run_id: str
    run_timestamp: str

    # Sources — un chemin et un parquet PAR SOURCE
    source_paths: dict[str, str]
    source_shas: dict[str, str]
    ingested_paths: dict[str, str]

    # Chemins produits
    transformed_path: str
    transform_artifact_paths: dict[str, str]
    processed_path: str
    excel_path: str
    perimeters_path: str
    cc_c_distribution_path: str
    report_path: str
    report_format: str

    # Observabilité
    row_counts: dict[str, int]
    status_counts: dict[str, int]
    transform_metrics: dict[str, object]
    execution_status: str
    fdi_stats: dict[str, object]
    n_new_ko: int
    send_status: str
    send_receipt: dict[str, object]
    errors: list[str]
    failed_node: str
