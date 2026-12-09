"""Les lignes jugées d'une exécution, mises en forme pour l'UI. Module PUR.

Même rôle que `report_context.py`, autre consommateur : celui-ci prépare le résultat
d'un contrôle pour l'écran de jugement au lieu du template
de rapport. Les deux sont ici parce que c'est le même métier — mettre en forme un
résultat pour quelqu'un qui va le lire — et parce que les garder purs est ce qui rend
la pagination et la troncature testables sans écrire un parquet sur disque.

Le contenu d'une ligne est FIGÉ : identité métier,
localisation dans le classeur, règle qui a mordu, détail, disposition. Renvoyer
« toutes les colonnes » paraît plus généreux, mais un contrôle à 200 colonnes ferait
des mégaoctets de JSON par page — et surtout le front se mettrait à choisir quoi
afficher, donc à porter une règle d'affichage que la suite Python ne teste pas
(CLAUDE.md §7).
"""

import datetime
import math
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from typing import Any

import pandas as pd

from app import config_control as cc


@dataclass(frozen=True)
class RowsPage:
    """Une page de lignes jugées, et de quoi savoir qu'il y en a d'autres.

    `total` est le nombre de lignes du statut demandé, PAS la taille de la page :
    sans lui, une UI ne peut pas distinguer « il n'y a que 50 anomalies » de
    « on t'en montre 50 sur 3 000 », et c'est précisément la confusion que
    ce qui induirait en erreur le lecteur sur le nombre réel d'anomalies.
    """

    rows: list[dict[str, Any]]
    total: int
    limit: int
    offset: int


def _clean(value: Any) -> Any:
    """Rend une valeur sérialisable en JSON.

    Trois familles de valeurs sortent de pandas sans être du JSON valide :

    - les manquants (`float('nan')`, `NaT`) — `json.dumps` produit le littéral `NaN`,
      que `JSON.parse` refuse côté navigateur, donc la page casse à l'affichage et
      non à la génération ;
    - les scalaires numpy, qui n'ont pas d'encodeur ;
    - les dates. `.item()` sur un `numpy.datetime64` rend un `datetime.date`, qui
      n'est pas plus sérialisable que ce dont il vient — d'où la conversion APRÈS la
      récursion. Un seul `isinstance` suffit pour les trois formes rencontrées :
      `pandas.Timestamp` hérite de `datetime.datetime`, qui hérite de `datetime.date`.
    """
    if value is None or value is pd.NaT or (isinstance(value, float) and math.isnan(value)):
        return None
    if hasattr(value, "item"):  # scalaire numpy
        return _clean(value.item())
    if isinstance(value, datetime.date | datetime.time):
        return value.isoformat()
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def _frozen_disposition(record: dict[Hashable, Any]) -> dict[str, Any] | None:
    """La disposition telle que le parquet l'a figée AU MOMENT DU RUN.

    Renvoyer `None` plutôt qu'un objet aux champs vides a une conséquence directe à
    l'écran : `if (row.disposition)` suffit à distinguer les deux cas, là où un objet
    toujours présent oblige à tester un champ en particulier — et le jour où c'est le
    mauvais champ qui est testé, une anomalie jugée s'affiche comme non jugée.
    """
    judgment = _clean(record.get(cc.COL_DISPOSITION_JUDGMENT))
    if judgment in (None, ""):
        return None
    return {
        "judgment": judgment,
        "author": _clean(record.get(cc.COL_DISPOSITION_AUTHOR)),
        "date": _clean(record.get(cc.COL_DISPOSITION_DATE)),
    }


def _row(
    record: dict[Hashable, Any],
    identity_columns: tuple[str, ...],
    current: Mapping[tuple[str, str], dict[str, Any]] | None,
) -> dict[str, Any]:
    """Une ligne jugée, réduite à ce dont l'écran de jugement a besoin.

    `current` porte les dispositions ACTIVES au moment de l'appel. Quand il est
    fourni, il fait autorité — absence comprise. Deux vérités coexistent en effet :
    le parquet garde ce qu'on savait au moment du run, ce qui est exactement ce que
    doit montrer le rapport PDF de ce run ; un écran interactif, lui, doit montrer
    l'état courant, sinon juger une anomalie ne change rien à l'affichage et
    l'utilisateur recommence. Laisser le parquet gagner ferait aussi réapparaître une
    disposition révoquée depuis.
    """
    key = _clean(record.get(cc.COL_IDENTITY_KEY))
    rule = _clean(record.get(cc.COL_CONTROL_RULE))
    if current is None:
        disposition = _frozen_disposition(record)
    else:
        disposition = current.get((str(key), str(rule)))

    return {
        "identity_key": key,
        "identity": {column: _clean(record.get(column)) for column in identity_columns},
        "source": {
            "name": _clean(record.get(cc.COL_SOURCE_NAME)),
            "sheet": _clean(record.get(cc.COL_SOURCE_SHEET)),
            "row": _clean(record.get(cc.COL_SOURCE_ROW)),
        },
        "control_status": _clean(record.get(cc.COL_CONTROL_STATUS)),
        "control_rule": rule,
        "control_detail": _clean(record.get(cc.COL_CONTROL_DETAIL)),
        "disposition": disposition,
    }


def select_rows(
    df: pd.DataFrame,
    *,
    identity_columns: tuple[str, ...],
    dispositions: Mapping[tuple[str, str], dict[str, Any]] | None = None,
    status: str | None = None,
    rule_name: str | None = None,
    limit: int,
    offset: int,
) -> RowsPage:
    """Filtre par statut, pagine, et met en forme.

    Le tri est FIXÉ sur (`_source_name`, `_source_row`) et pas laissé à l'ordre du
    parquet : sans tri stable, deux appels à la même page peuvent rendre des lignes
    différentes dès qu'une ligne est ajoutée, et un utilisateur qui pagine en saute
    ou en voit deux fois. Trier sur la localisation source a en plus l'avantage de
    suivre l'ordre du classeur, celui dans lequel le contrôleur va vérifier.
    """
    subset = df if status is None else df[df[cc.COL_CONTROL_STATUS] == status]
    if rule_name is not None:
        subset = subset[subset[cc.COL_CONTROL_RULE] == rule_name]

    sort_columns = [c for c in (cc.COL_SOURCE_NAME, cc.COL_SOURCE_ROW) if c in subset.columns]
    if sort_columns:
        subset = subset.sort_values(sort_columns, kind="stable")

    total = len(subset)
    page = subset.iloc[offset : offset + limit]
    present = tuple(column for column in identity_columns if column in df.columns)

    return RowsPage(
        rows=[_row(record, present, dispositions) for record in page.to_dict("records")],
        total=total,
        limit=limit,
        offset=offset,
    )
