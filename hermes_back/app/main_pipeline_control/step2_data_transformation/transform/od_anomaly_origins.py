"""Origine des anomalies de l'enrichissement OD.

Un contrôle dit « PCI manquant » et le métier ne sait pas quoi en faire. Ce module dit, pour chaque écriture en
anomalie sur une colonne enrichie, d'où vient le trou : valeur vide dans le fichier des écritures, valeur absente du
fichier de référence, valeur écrite autrement, colonne vide dans le fichier de référence, règle du traitement.

Il ne modifie rien : il relit les tables que le traitement OD a déjà en mémoire. Le résumé va dans les métriques du
run (borné), la table de détail dans le fichier `anomaly_origins.csv`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import pandas as pd

VERSION = 1
#: Valeurs gardées par cause dans le résumé ; la table de détail les porte toutes.
MAX_VALUES = 10

KEY_EMPTY = "key_empty"
KEY_FORMAT = "key_format"
KEY_ABSENT = "key_absent"
VALUE_EMPTY = "value_empty"
PROCESSING_RULE = "processing_rule"
BUSINESS_VALUE = "business_value"
UNEXPLAINED = "unexplained"
VALIDATOR_EMPTY = "validator_empty"
SAME_OPERATOR = "same_operator"

ENTRIES_SOURCE = "entries_od"

#: Libellé court de chaque cause dans le fichier de détail, lu hors de l'application.
ORIGIN_LABELS = {
    KEY_EMPTY: "valeur vide dans le fichier des écritures",
    KEY_FORMAT: "valeur écrite autrement",
    KEY_ABSENT: "valeur absente du fichier de référence",
    VALUE_EMPTY: "colonne vide dans le fichier de référence",
    PROCESSING_RULE: "règle du traitement",
    BUSINESS_VALUE: "valeur présente à vérifier",
    UNEXPLAINED: "origine non expliquée",
    VALIDATOR_EMPTY: "validateur vide",
    SAME_OPERATOR: "validateur identique à l'opérateur",
}

DETAIL_COLUMNS = [
    "Controlled_Column",
    "Origin",
    "Origin_Label",
    "Rule",
    "Source",
    "Source_Column",
    "Key_Column",
    "Value",
    "Found_Value",
    "Nb_Entries",
]

#: Une ligne par écriture en anomalie : sa cause et ce qui permet de la corriger.
_ORIGIN_FIELDS = ["code", "rule", "source", "source_column", "key_column", "value", "found"]


def _text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


def _loose(series: pd.Series) -> pd.Series:
    """Écriture repliée d'une clé : espaces, casse, `.0` final et zéros de tête ne comptent plus."""
    text = _text(series).str.casefold().str.replace(r"\.0+$", "", regex=True)
    digits = text.str.fullmatch(r"\d+")
    return text.mask(digits, text.str.lstrip("0").replace("", "0"))


def lookup_origins(
    keys: pd.Series,
    reference: pd.DataFrame,
    *,
    key_column: str,
    value_column: str | None,
    source: str,
    entries_column: str,
    exact: Callable[[pd.Series], pd.Series] | None = None,
) -> pd.DataFrame:
    """Cause d'une recherche sans résultat, pour chaque valeur cherchée de `keys` (même index).

    `keys` : la valeur de l'écriture (colonne `entries_column`), cherchée dans `reference[key_column]` (fichier
    `source`) pour en lire `value_column`. `exact` rend les deux côtés comparables comme le fait la recherche du
    traitement ; par défaut la valeur brute, comme un `merge`.

    Première condition vraie : valeur vide (`key_empty`), connue seulement à l'écriture près (`key_format`), inconnue
    (`key_absent`), connue mais `value_column` vide (`value_empty`), sinon `unexplained`.
    """
    text = _text(keys)
    known = reference.loc[_text(reference[key_column]).ne("")]
    same = exact or (lambda values: values)
    left, right = same(keys), same(known[key_column])
    found = left.isin(set(right)) & text.ne("")
    written_differently = ~found & _loose(keys).isin(set(_loose(known[key_column])))

    code = pd.Series(UNEXPLAINED, index=keys.index, dtype="object")
    if value_column is not None:
        values = pd.Series(_text(known[value_column]).to_numpy(), index=right.to_numpy())
        values = values[~values.index.duplicated()]
        code = code.mask(found & left.map(values).fillna("").eq(""), VALUE_EMPTY)
    code = code.mask(~found, KEY_ABSENT).mask(written_differently, KEY_FORMAT).mask(text.eq(""), KEY_EMPTY)

    origins = pd.DataFrame(
        {"code": code, "rule": "", "source": source, "source_column": key_column, "key_column": entries_column, "value": text, "found": ""},
        index=keys.index,
    )
    origins.loc[code.eq(KEY_EMPTY), ["source", "source_column"]] = [ENTRIES_SOURCE, entries_column]
    if value_column is not None:
        origins.loc[code.eq(VALUE_EMPTY), "source_column"] = value_column
    return origins[_ORIGIN_FIELDS]


def _counted(found: Mapping[str, pd.DataFrame | None]) -> pd.DataFrame:
    """Toutes les causes à plat : une ligne par colonne contrôlée, cause et valeur, avec son nombre d'écritures."""
    frames = [frame[_ORIGIN_FIELDS].assign(column=column) for column, frame in found.items() if frame is not None and not frame.empty]
    if not frames:
        return pd.DataFrame(columns=["column", *_ORIGIN_FIELDS, "n_rows"])
    return (
        pd.concat(frames, ignore_index=True)
        .groupby(["column", *_ORIGIN_FIELDS], sort=False, dropna=False)
        .size()
        .reset_index(name="n_rows")
    )


def summarize(found: Mapping[str, pd.DataFrame | None]) -> dict[str, Any]:
    """Résumé pour les métriques du run : par colonne contrôlée, ses causes de la plus grosse à la plus petite.

    Chaque cause garde ses `MAX_VALUES` valeurs les plus fréquentes ; `n_values` dit combien il y en a en tout.
    """
    columns: dict[str, Any] = {}
    counted = _counted(found)
    for column, rows in counted.groupby("column", sort=False):
        origins = []
        for (code, rule, source, source_column, key_column), group in rows.groupby(_ORIGIN_FIELDS[:5], sort=False):
            named = group.loc[group["value"].ne("")].sort_values(["n_rows", "value"], ascending=[False, True])
            origin: dict[str, Any] = {"code": code}
            if rule:
                origin["rule"] = rule
            origin |= {
                "source": source,
                "source_column": source_column,
                "key_column": key_column,
                "n_rows": int(group["n_rows"].sum()),
                "n_values": len(named),
                "values": [
                    {"value": value, "n_rows": int(n_rows)} | ({"found": seen} if seen else {})
                    for value, seen, n_rows in named[["value", "found", "n_rows"]].head(MAX_VALUES).itertuples(index=False)
                ],
            }
            origins.append(origin)
        origins.sort(key=lambda origin: (-origin["n_rows"], origin["code"], origin["source"]))
        columns[str(column)] = {"n_rows": int(rows["n_rows"].sum()), "origins": origins}
    return {"version": VERSION, "columns": columns}


def detail(found: Mapping[str, pd.DataFrame | None]) -> pd.DataFrame:
    """Table du fichier `anomaly_origins.csv` : toutes les valeurs à corriger, par fichier puis par contrôle."""
    counted = _counted(found)
    table = pd.DataFrame(
        {
            "Controlled_Column": counted["column"],
            "Origin": counted["code"],
            "Origin_Label": counted["code"].map(ORIGIN_LABELS).fillna(""),
            "Rule": counted["rule"],
            "Source": counted["source"],
            "Source_Column": counted["source_column"],
            "Key_Column": counted["key_column"],
            "Value": counted["value"],
            "Found_Value": counted["found"],
            "Nb_Entries": counted["n_rows"].astype("int64"),
        },
        columns=DETAIL_COLUMNS,
    )
    order = ["Source", "Controlled_Column", "Origin", "Nb_Entries", "Value"]
    return table.sort_values(order, ascending=[True, True, True, False, True], kind="stable").reset_index(drop=True)
