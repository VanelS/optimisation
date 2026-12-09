"""Le contexte injecté dans tout template de rapport. Module PUR.

Les clés exposées sont figées : un template ne voit QUE celles-là, et
`analyze_template` refuse tout le reste. Les construire ici plutôt que dans le nœud
a une conséquence directe : le calcul des taux et la troncature sont testables hors
ligne, et le front n'a rien à recalculer (CLAUDE.md §7).

`max_rows` est un PARAMÈTRE et non une lecture de config : une valeur par défaut
d'argument est évaluée à la définition de la fonction, donc elle capture le plafond
une fois pour toutes et cesse d'être substituable en test.
"""

import math
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from app import config_control as cc
from app.main_pipeline_control.models.control_params import ControlParams


@dataclass(frozen=True)
class RunSummary:
    """Ce qu'une exécution a produit, vu du rapport.

    Regroupé en un objet plutôt qu'étalé en cinq paramètres : ces valeurs voyagent
    toujours ensemble, du nœud 4 au template, et les passer une par une multiplie
    les occasions d'en intervertir deux du même type — `run_id` et `run_timestamp`
    sont deux chaînes que rien ne distingue à l'appel.
    """

    run_id: str
    run_timestamp: str
    counts: dict[str, int] = field(default_factory=dict)
    source_shas: dict[str, str] = field(default_factory=dict)
    n_new_ko: int = 0


def _clean(value: Any) -> Any:
    """Rend une valeur affichable par un template.

    Une valeur manquante de pandas est un `float('nan')`, que Jinja rend
    littéralement « nan ». Un rapport financier qui affiche « nan » dans une colonne
    de montant est pire qu'une cellule vide : il a l'air d'être une donnée. Les
    types numpy passent en types Python pour la même raison — `numpy.int64` se rend
    correctement, mais ne se sérialise pas en JSON si le template est remplacé un
    jour par un export.
    """
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if value is pd.NaT:
        return None
    if hasattr(value, "item"):  # numpy scalar
        return _clean(value.item())
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def _rows(df: pd.DataFrame, status: str, max_rows: int) -> tuple[list[dict[str, Any]], bool]:
    """Les lignes d'un statut, tronquées, et le drapeau qui le DIT.

    Un template qui itère sans limite produit un document de 400 pages le jour où un
    contrôle part de travers. Mais une troncature silencieuse est pire : le lecteur
    croit voir toutes les anomalies (règle du vide). D'où le booléen, rendu au
    template, à lui de l'afficher.
    """
    subset = df[df[cc.COL_CONTROL_STATUS] == status]
    truncated = len(subset) > max_rows
    records = [{str(key): _clean(value) for key, value in record.items()} for record in subset.head(max_rows).to_dict("records")]
    return records, truncated


def build_report_context(
    df: pd.DataFrame,
    params: ControlParams,
    summary: RunSummary,
    *,
    max_rows: int,
) -> dict[str, Any]:
    """Construit le contexte du rapport.

    Les clés sont FIGÉES : `analyze_template` refuse à l'upload tout ce qui n'est pas
    ici, donc en ajouter une est un changement de contrat, pas un détail.
    """
    counts = summary.counts
    total = int(sum(counts.values()))
    rows_ko, ko_truncated = _rows(df, cc.STATUS_KO, max_rows)
    rows_pending, pending_truncated = _rows(df, cc.STATUS_PENDING, max_rows)

    return {
        "control": {
            "id": params.control_id,
            "version": params.version,
            "label": params.label,
            "description": params.description,
            "owner": params.owner,
        },
        "run": {
            "id": summary.run_id,
            "timestamp_utc": summary.run_timestamp,
            "sources": {name: {"sha256": summary.source_shas.get(name, "")} for name in params.source_names},
        },
        "counts": {**{str(k): int(v) for k, v in counts.items()}, "total": total},
        "rates": {status: (counts.get(status, 0) / total if total else 0.0) for status in params.process_control.declared_statuses},
        "n_new_ko": summary.n_new_ko,
        "rows_ko": rows_ko,
        "rows_ko_truncated": ko_truncated,
        "rows_pending": rows_pending,
        "rows_pending_truncated": pending_truncated,
        "rules": [
            {
                "name": rule.name,
                "status": rule.status,
                "mode": rule.mode,
                "conditions": [
                    {
                        "column": condition.column,
                        "op": str(condition.op),
                        "value": _clean(condition.value),
                        "other_column": condition.other_column,
                    }
                    for condition in rule.conditions
                ],
            }
            for rule in params.process_control.rules
        ],
    }
