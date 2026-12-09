"""Les deux moteurs de transformation.

Aucun des deux n'exécute de code venu du JSON : le moteur `python` résout une
référence dans le registre, le moteur `sql` lit une requête versionnée sur disque.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from app import config_control as cc
from app.main_pipeline_control.models.control_params import DataTransformationParams
from app.main_pipeline_control.step2_data_transformation.transform.registry import resolve
from app.main_pipeline_control.step2_data_transformation.transform.sql_registry import resolve_sql


class EmptyResultError(RuntimeError):
    """La transformation a produit zéro ligne.

    C'est le piège que le multi-sources ouvre, et il est vicieux : un JOIN qui ne
    matche rien ne lève pas, il rend une table vide. Zéro ligne contrôlée, zéro
    « ko », rapport vert, envoi effectué.
    """


class GrainNotRespectedError(RuntimeError):
    """Une transformation a détruit l'identité de ligne sans le déclarer."""


def _open_duckdb() -> duckdb.DuckDBPyConnection:
    """Connexion DuckDB fermée à tout accès extérieur.

    Liste BLANCHE par configuration du moteur, pas liste noire de noms de fonctions :
    une liste noire (`read_csv`, `read_parquet`, `COPY`, `ATTACH`) oublie toujours
    un membre — `read_text`, `read_blob`, `glob`, `INSTALL`, ou le simple
    `FROM '/chemin.parquet'`. `lock_configuration` empêche la requête de rouvrir
    la porte elle-même.
    """  # import local : module PUR ne doit pas charger duckdb à l'import

    conn = duckdb.connect(database=":memory:")
    conn.execute("SET enable_external_access=false")
    conn.execute("SET lock_configuration=true")
    return conn


def _execute_sql(sources: dict[str, pd.DataFrame], query: str) -> pd.DataFrame:
    """Exécute la requête, chaque source étant exposée sous son nom."""
    conn = _open_duckdb()
    try:
        for name, df in sources.items():
            conn.register(name, df)
        return conn.execute(query).fetch_df()
    finally:
        conn.close()


def _check_grain(result: pd.DataFrame, grain: str, reference: str) -> None:
    """Vérifie que l'identité de ligne a survécu, ou qu'un agrégat l'a déclarée."""
    if grain == "aggregated":
        if cc.COL_SOURCE_ROWS not in result.columns:
            raise GrainNotRespectedError(
                f"{reference} déclare grain='aggregated' mais ne produit pas "
                f"{cc.COL_SOURCE_ROWS!r} : le « ko » ne pourrait désigner aucune ligne source."
            )
        return
    missing = [c for c in cc.TECHNICAL_IDENTITY_COLUMNS if c not in result.columns]
    if missing:
        raise GrainNotRespectedError(
            f"{reference} a supprimé l'identité technique : {missing} absente(s). "
            "Une transformation qui change la granularité doit déclarer "
            "grain='aggregated' et produire _source_rows."
        )


def _count_unmatched(sources: dict[str, pd.DataFrame], result: pd.DataFrame) -> dict[str, int | None]:
    """Lignes de chaque source qui n'atteignent pas le résultat.

    `None` signifie « non mesurable », et c'est une réponse à part entière : après
    une jointure, la requête ne conserve en général que l'identité de la source
    PILOTE (`SELECT c._source_row ...`). L'identité de la source jointe ne survit pas,
    donc rien dans le résultat ne dit si ses lignes ont trouvé preneur.

    La version précédente comptait les occurrences de `_source_name`, qui vaut le
    nom du pilote pour toutes les lignes : elle rendait systématiquement 0 % côté
    pilote et 100 % côté joint, quelle que soit la réalité. Une métrique qui
    invente un chiffre est pire qu'une métrique absente — on prend des décisions
    dessus. Pour rendre une source mesurable, la requête doit conserver son
    `_source_row` (par exemple `g._source_row AS _source_row_gl`).
    """
    if cc.COL_SOURCE_ROW not in result.columns or cc.COL_SOURCE_NAME not in result.columns:
        return dict.fromkeys(sources, None)

    reached = set(zip(result[cc.COL_SOURCE_NAME], result[cc.COL_SOURCE_ROW], strict=True))
    present_names = set(result[cc.COL_SOURCE_NAME])

    counts: dict[str, int | None] = {}
    for name, df in sources.items():
        if name not in present_names or cc.COL_SOURCE_ROW not in df.columns:
            counts[name] = None
            continue
        origin = set(zip([name] * len(df), df[cc.COL_SOURCE_ROW], strict=True))
        counts[name] = len(origin - reached)
    return counts


def transform(
    sources: dict[str, pd.DataFrame],
    params: DataTransformationParams,
    *,
    transform_root: Path,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Applique la transformation déclarée et renvoie (résultat, métriques)."""
    extra_meta: dict[str, Any] = {}
    if params.engine == "none":
        reference = "engine=none"
        result = next(iter(sources.values())).copy()
        grain = "row"
    elif params.engine == "python":
        entry = resolve(str(params.transform_ref))
        reference, grain = entry.reference, entry.grain
        raw = entry.function(sources, **params.params)
        # Une transformation peut retourner (DataFrame, metadata_dict) pour
        # transmettre des métriques ou des artefacts secondaires. Les DataFrames
        # secondaires sont retirés des métriques par le nœud avant journalisation.
        if isinstance(raw, tuple):
            result, extra_meta = raw[0], raw[1]
        else:
            result = raw
    else:
        sql_entry = resolve_sql(transform_root, str(params.sql_ref))
        reference, grain = sql_entry.reference, sql_entry.grain
        result = _execute_sql(sources, sql_entry.text)

    if result.empty:
        volumes = ", ".join(f"{name} = {len(df)} lignes" for name, df in sources.items())
        raise EmptyResultError(
            f"La transformation « {reference} » a produit 0 ligne.\n"
            f"Sources en entrée : {volumes}.\n"
            "Cause probable : une jointure ne trouve aucune correspondance — vérifier "
            "le format des colonnes de jointure (casse, espaces, type)."
        )

    _check_grain(result, grain, reference)
    metrics: dict[str, Any] = {
        "reference": reference,
        "engine": params.engine,
        "grain": grain,
        "n_rows_in": {name: len(df) for name, df in sources.items()},
        "n_rows_out": len(result),
        "n_rows_unmatched": _count_unmatched(sources, result),
        **extra_meta,
    }
    return result, metrics
