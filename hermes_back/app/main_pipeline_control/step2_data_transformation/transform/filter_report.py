"""Rapport des filtres de périmètre : combien d'écritures chaque filtre retire, du fichier déposé au volume catégorisé.

Seule responsabilité : le décompte. Un filtre retire une écriture du périmètre, une règle lui donne une catégorie ;
les deux ne se mélangent pas. Les filtres s'appliquent dans un ordre fixe et une écriture retirée est comptée une
seule fois, au premier filtre qui l'écarte : le volume de départ moins les écritures retirées donne le volume final.

Ne garde que des compteurs : aucune copie des données, les masques sont ceux que le traitement calcule déjà.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pandas as pd


def from_counts(start: int, removed: Sequence[tuple[str, int]]) -> dict[str, Any]:
    """Rapport à partir de volumes déjà comptés, dans l'ordre des filtres."""
    remaining = int(start)
    filters = []
    for key, count in removed:
        remaining -= int(count)
        filters.append({"key": key, "removed": int(count), "remaining": remaining})
    return {"start": int(start), "filters": filters, "final": remaining}


def cascade(start: int, filters: Sequence[tuple[str, pd.Series]]) -> dict[str, Any]:
    """Rapport à partir des masques « écriture retirée par ce filtre », tous sur le même index.

    `start` est le nombre d'écritures que ces masques couvrent. Chaque masque dit ce que le filtre retirerait seul ;
    la cascade ne compte pour un filtre que les écritures encore présentes quand il s'applique.
    """
    counted: list[tuple[str, int]] = []
    gone: pd.Series | None = None
    for key, mask in filters:
        newly = mask if gone is None else mask & ~gone
        counted.append((key, int(newly.sum())))
        gone = mask if gone is None else gone | mask
    return from_counts(start, counted)


def chained(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """Deux rapports bout à bout : le second part du volume final du premier (enrichissement puis catégorisation)."""
    return from_counts(first["start"], [(step["key"], step["removed"]) for step in (*first["filters"], *second["filters"])])
