"""Nom d'une personne de l'enrichissement OD (opérateur, validateur), retrouvé par son identifiant.

Seule responsabilité : chercher un identifiant dans plusieurs sources de noms, dans l'ordre, sans jointure sur la
table des écritures. Les sources sont celles du nom de l'opérateur : l'annuaire quand il est fourni, puis le fichier
des utilisateurs (`mapping_user_department`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pandas as pd


def _text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


def mapping(table: pd.DataFrame | None, key: str, value: str) -> dict[str, str]:
    """`identifiant en minuscules -> nom` pour une source ; vide si la source ou une de ses colonnes manque.

    Un identifiant vide ou un nom vide ne compte pas ; le premier nom d'un identifiant répété est gardé.
    """
    if table is None or key not in table.columns or value not in table.columns:
        return {}
    keys, values = _text(table[key]).str.lower(), _text(table[value])
    kept = keys.ne("") & values.ne("") & ~keys.duplicated()
    return dict(zip(keys[kept], values[kept], strict=True))


def names(identifiers: pd.Series, sources: Sequence[Mapping[str, str]], *, default: str) -> pd.Series:
    """Nom de chaque identifiant : celui de la première source qui le connaît, `default` sinon."""
    keys = _text(identifiers).str.lower()
    found = pd.Series("", index=identifiers.index, dtype="object")
    for source in sources:
        if source:
            found = found.where(found.ne(""), keys.map(source).fillna(""))
    return found.replace("", default)
