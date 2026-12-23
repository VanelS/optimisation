"""Libellés harmonisés à l'écriture des classeurs Excel.

Les sources écrivent « hors bilan » de plusieurs façons (`HORS_BILAN`, `Hors Bilan`, `hors-bilan`…). Les classeurs
produits n'en montrent qu'une : `Hors bilan`. Seule une cellule qui ne contient que ce libellé est réécrite ; un texte
plus long qui le cite (formule d'une règle, commentaire) reste tel quel.

L'harmonisation ne touche que ce qui est écrit dans le classeur : le résultat du run (Parquet), les CSV, l'écran et les
règles gardent la valeur d'origine.
"""

import re
from typing import Any, Final

import pandas as pd

HORS_BILAN: Final = "Hors bilan"
_HORS_BILAN: Final = re.compile(r"\s*hors[\s_\-]*bilan\s*", re.IGNORECASE)


def excel_label(value: Any) -> Any:
    """`Hors bilan` pour toute écriture de ce libellé ; toute autre valeur est rendue telle quelle."""
    if isinstance(value, str) and value != HORS_BILAN and _HORS_BILAN.fullmatch(value):
        return HORS_BILAN
    return value


def _spellings(series: pd.Series) -> list[str]:
    """Écritures de « hors bilan » présentes dans la colonne, autres que le libellé retenu (une lecture par valeur distincte)."""
    distinct: Any
    try:
        distinct = series.unique()
    except TypeError:  # cellule non hachable (liste, dictionnaire) : lecture cellule par cellule
        distinct = list(series)
    found = {value for value in distinct if isinstance(value, str) and excel_label(value) is not value}
    return sorted(found)


def excel_labels(data: pd.DataFrame) -> pd.DataFrame:
    """Le tableau à écrire, libellés harmonisés. Rend `data` lui-même s'il n'y a rien à changer ; ne le modifie jamais."""
    changed: dict[int, pd.Series] = {}
    for position in range(data.shape[1]):
        series = data.iloc[:, position]
        if not (pd.api.types.is_object_dtype(series.dtype) or isinstance(series.dtype, pd.StringDtype | pd.CategoricalDtype)):
            continue
        spellings = _spellings(series)
        if not spellings:
            continue
        if isinstance(series.dtype, pd.CategoricalDtype):
            series = series.astype(object)
        changed[position] = series.where(~series.isin(spellings), HORS_BILAN)
    if not changed:
        return data
    result = data.copy(deep=False)
    for position, series in changed.items():
        result.isetitem(position, series.array)
    return result
