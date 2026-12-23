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
MISSING = "Missing"
#: Règles du traitement qui donnent « Missing » alors que le compte est connu.
RULE_PCI_566 = "pci_566"
RULE_PCI_NOT_NUMERIC = "pci_not_numeric"
RULE_IFT_OUTSTANDING = "ift_outstanding"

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

#: Qui doit agir sur chaque cause : le métier sur ses fichiers, l'équipe Hermes quand le manque vient du traitement,
#: ou personne sur un fichier quand la donnée est présente et seulement à vérifier. Même partage que l'écran.
BUSINESS = "business"
PIPELINE = "pipeline"
REVIEW = "review"
ACTORS = {
    KEY_EMPTY: BUSINESS,
    KEY_ABSENT: BUSINESS,
    VALUE_EMPTY: BUSINESS,
    KEY_FORMAT: PIPELINE,
    PROCESSING_RULE: PIPELINE,
    UNEXPLAINED: PIPELINE,
    BUSINESS_VALUE: REVIEW,
    VALIDATOR_EMPTY: REVIEW,
    SAME_OPERATOR: REVIEW,
}
ACTOR_LABELS = {BUSINESS: "métier", PIPELINE: "équipe Hermes", REVIEW: "à vérifier"}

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
    "Actor",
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
    """Toutes les causes à plat : une ligne par colonne contrôlée, cause et valeur, avec son nombre d'écritures.

    Chaque colonne contrôlée est comptée à part avant d'être réunie aux autres : la table ne porte jamais une ligne
    par écriture en anomalie de toutes les colonnes à la fois.
    """
    counts = [
        frame.groupby(_ORIGIN_FIELDS, sort=False, dropna=False).size().reset_index(name="n_rows").assign(column=column)
        for column, frame in found.items()
        if frame is not None and not frame.empty
    ]
    if not counts:
        return pd.DataFrame(columns=["column", *_ORIGIN_FIELDS, "n_rows"])
    return pd.concat(counts, ignore_index=True)[["column", *_ORIGIN_FIELDS, "n_rows"]]


def summarize(found: Mapping[str, pd.DataFrame | None]) -> dict[str, Any]:
    """Résumé pour les métriques du run : par colonne contrôlée, ses causes de la plus grosse à la plus petite.

    Chaque cause garde ses `MAX_VALUES` valeurs les plus fréquentes ; `n_values` dit combien il y en a en tout.
    """
    return _summary(_counted(found))


def _summary(counted: pd.DataFrame) -> dict[str, Any]:
    columns: dict[str, Any] = {}
    for column, rows in counted.groupby("column", sort=False):
        origins = []
        for (code, rule, source, source_column, key_column), group in rows.groupby(_ORIGIN_FIELDS[:5], sort=False):
            named = group.loc[group["value"].ne("")].sort_values(["n_rows", "value"], ascending=[False, True])
            origin: dict[str, Any] = {"code": code, "actor": ACTORS.get(str(code), PIPELINE)}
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
    return _detail(_counted(found))


def _detail(counted: pd.DataFrame) -> pd.DataFrame:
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
            "Actor": counted["code"].map(ACTORS).map(ACTOR_LABELS).fillna(ACTOR_LABELS[PIPELINE]),
        },
        columns=DETAIL_COLUMNS,
    )
    order = ["Source", "Controlled_Column", "Origin", "Nb_Entries", "Value"]
    return table.sort_values(order, ascending=[True, True, True, False, True], kind="stable").reset_index(drop=True)


# --- les colonnes contrôlées du traitement OD -------------------------------------------------------------------------
#
# Une fonction par colonne enrichie. Chacune prend les écritures en anomalie de la synthèse et rend leur cause, ou None
# quand une colonne ou un fichier dont elle a besoin manque : la colonne contrôlée est alors sautée, sans origine inventée.


def _has(table: pd.DataFrame | None, *columns: str) -> bool:
    return table is not None and all(column in table.columns for column in columns)


def _missing(synthesis: pd.DataFrame, column: str) -> pd.DataFrame:
    return synthesis.loc[_text(synthesis[column]).eq(MISSING)]


def _mapped(synthesis: pd.DataFrame, reference: pd.DataFrame | None, *, column: str, key: str, source: str) -> pd.DataFrame | None:
    """Colonne lue telle quelle dans un mapping : `key` de l'écriture cherchée dans la colonne `key` de `source`."""
    if not _has(synthesis, column, key) or reference is None or not _has(reference, key, column):
        return None
    return lookup_origins(
        _missing(synthesis, column)[key], reference, key_column=key, value_column=column, source=source, entries_column=key
    )


def _department(synthesis: pd.DataFrame, users: pd.DataFrame | None) -> pd.DataFrame | None:
    """Département d'une écriture manuelle : son opérateur, cherché en minuscules dans les identifiants du mapping."""
    identifiers = [column for column in ("ID_Letter", "ID_Number") if _has(users, column)]
    if not _has(synthesis, "Department", "Operator_ID", "Entry_Type") or users is None or not identifiers or "Department" not in users:
        return None
    reference = pd.concat(
        [pd.DataFrame({"ID": users[column], "Department": users["Department"]}) for column in identifiers], ignore_index=True
    )
    manual = _missing(synthesis, "Department")
    manual = manual.loc[_text(manual["Entry_Type"]).eq("Manu.")]
    found = lookup_origins(
        manual["Operator_ID"],
        reference,
        key_column="ID",
        value_column="Department",
        source="mapping_user_department",
        entries_column="Operator_ID",
        exact=lambda values: _text(values).str.lower(),
    )
    found.loc[found["source_column"].eq("ID"), "source_column"] = " / ".join(identifiers)
    return found


def _person_name(synthesis: pd.DataFrame, users: pd.DataFrame | None, *, column: str, identifier: str) -> pd.DataFrame | None:
    """Nom d'une personne : son identifiant, cherché en minuscules dans les identifiants du fichier des utilisateurs."""
    identifiers = [name for name in ("ID_Letter", "ID_Number") if _has(users, name)]
    if not _has(synthesis, column, identifier) or users is None or not identifiers or "Operator_Name" not in users:
        return None
    reference = pd.concat(
        [pd.DataFrame({"ID": users[name], "Operator_Name": users["Operator_Name"]}) for name in identifiers], ignore_index=True
    )
    found = lookup_origins(
        _missing(synthesis, column)[identifier],
        reference,
        key_column="ID",
        value_column="Operator_Name",
        source="mapping_user_department",
        entries_column=identifier,
        exact=lambda values: _text(values).str.lower(),
    )
    found.loc[found["source_column"].eq("ID"), "source_column"] = " / ".join(identifiers)
    return found


def _known_account(rows: pd.DataFrame, sources: Mapping[str, pd.DataFrame]) -> pd.DataFrame | None:
    """Le compte de l'écriture est-il connu de `accounts` ou de `mapping_pci_exception` ? Sinon : absent de `accounts`."""
    accounts, exceptions = sources.get("accounts"), sources.get("mapping_pci_exception")
    if accounts is None or not _has(accounts, "Code"):
        return None
    codes = [accounts["Code"], *([exceptions["PCI"]] if exceptions is not None and _has(exceptions, "PCI") else [])]
    known = pd.DataFrame({"Code": pd.concat(codes, ignore_index=True)})
    return lookup_origins(rows["PCI"], known, key_column="Code", value_column=None, source="accounts", entries_column="PCI")


def _by_rule(found: pd.DataFrame, rows: pd.Series, rule: str, source_column: str) -> None:
    """Compte connu, « Missing » par une règle du traitement : l'exception se renseigne dans `mapping_pci_exception`."""
    found.loc[rows, ["code", "rule", "source", "source_column"]] = [PROCESSING_RULE, rule, "mapping_pci_exception", source_column]


def _pci_classification(synthesis: pd.DataFrame, sources: Mapping[str, pd.DataFrame]) -> pd.DataFrame | None:
    if not _has(synthesis, "PCI_Classification", "PCI"):
        return None
    rows = _missing(synthesis, "PCI_Classification")
    found = _known_account(rows, sources)
    if found is None:
        return None
    account, known = _text(rows["PCI"]), found["code"].eq(UNEXPLAINED)
    # Mêmes défauts que `_build_pci` : pas de classification pour un compte non numérique ni pour un compte 566.
    _by_rule(found, known & pd.to_numeric(account.str[:1], errors="coerce").isna(), RULE_PCI_NOT_NUMERIC, "PCI_Classification")
    _by_rule(found, known & pd.to_numeric(account.str[:3], errors="coerce").eq(566), RULE_PCI_566, "PCI_Classification")
    return found


def _pci_exclusion(synthesis: pd.DataFrame, sources: Mapping[str, pd.DataFrame]) -> pd.DataFrame | None:
    if not _has(synthesis, "Is_PCI_Excluded", "PCI"):
        return None
    rows = _missing(synthesis, "Is_PCI_Excluded")
    found = _known_account(rows, sources)
    if found is None:
        return None
    account, known = _text(rows["PCI"]), found["code"].eq(UNEXPLAINED)
    empty = pd.Series("", index=rows.index)
    root_cause = _text(rows["Exception_root_cause"]) if "Exception_root_cause" in rows else empty
    label = _text(rows["PCI_Description"]) if "PCI_Description" in rows else empty
    # Même règle que `_enrich_entries` : libellé IFT En-cours/Emprunt sans cause d'exception renseignée.
    ift = root_cause.eq("") & label.str.contains("IFT", regex=False) & label.str.contains("En-cours/Emprunt", regex=False)
    _by_rule(found, known & ift, RULE_IFT_OUTSTANDING, "Exception_root_cause")
    _by_rule(found, known & pd.to_numeric(account.str[:3], errors="coerce").eq(566), RULE_PCI_566, "Is_PCI_Excluded")
    return found


def _account_typology(synthesis: pd.DataFrame, accounts: pd.DataFrame | None) -> pd.DataFrame | None:
    """Typologie autre que STANDARD : inconnue (trou dans `accounts`) ou connue et non standard (constat)."""
    if not _has(synthesis, "Account_Typology", "PCI") or accounts is None or not _has(accounts, "Code", "Accounts type"):
        return None
    typology = _text(synthesis["Account_Typology"])
    rows = synthesis.loc[typology.ne("STANDARD")]
    found = lookup_origins(rows["PCI"], accounts, key_column="Code", value_column="Accounts type", source="accounts", entries_column="PCI")
    seen = typology.loc[rows.index]
    known = found["code"].eq(UNEXPLAINED) & ~seen.isin(["", MISSING])
    found.loc[known, ["code", "source_column"]] = [BUSINESS_VALUE, "Accounts type"]
    found.loc[known, "found"] = seen[known]
    return found


def _section(synthesis: pd.DataFrame, perimeters: pd.DataFrame | None) -> pd.DataFrame | None:
    """Section sans statut : la section déduite de l'activité, cherchée dans `perimeters` pour son service."""
    if not _has(synthesis, "Section_T_NT", "Section") or perimeters is None or not _has(perimeters, "Section", "Service"):
        return None
    # Une section peut avoir plusieurs lignes (sous-sections) : celle sans service explique le « Missing ».
    reference = perimeters.loc[_text(perimeters["Service"]).ne("").sort_values(kind="stable").index]
    found = lookup_origins(
        _missing(synthesis, "Section_T_NT")["Section"],
        reference,
        key_column="Section",
        value_column="Service",
        source="perimeters",
        entries_column="Section",
    )
    found.loc[found["code"].eq(KEY_EMPTY), ["source_column", "key_column"]] = ["Activity", "Activity"]
    return found


def _business_unit(synthesis: pd.DataFrame, mapping: pd.DataFrame | None) -> pd.DataFrame | None:
    """BU agrégée : la BU de la section (lue dans `perimeters`), cherchée dans `mapping_bu_agr` pour son libellé court."""
    if not _has(synthesis, "BU3_BU5_ShortName", "BU3_BU5", "Section") or mapping is None:
        return None
    if not _has(mapping, "BU3_BU5_FullName", "BU3_BU5_ShortName"):
        return None
    rows = _missing(synthesis, "BU3_BU5_ShortName")
    found = lookup_origins(
        rows["BU3_BU5"],
        mapping,
        key_column="BU3_BU5_FullName",
        value_column="BU3_BU5_ShortName",
        source="mapping_bu_agr",
        entries_column="BU3_BU5",
    )
    # Pas de BU à chercher : c'est la section qui n'en a pas dans `perimeters` (BU 5 sous Global Markets, BU 3 sinon).
    unset = found["code"].eq(KEY_EMPTY)
    global_markets = _text(rows["BU3"]).eq("Global Markets") if "BU3" in rows else pd.Series(False, index=rows.index)
    found.loc[unset, ["code", "source", "key_column"]] = [VALUE_EMPTY, "perimeters", "Section"]
    found.loc[unset, "source_column"] = pd.Series("Business unit 3", index=rows.index).mask(global_markets, "Bu 5 - domain")[unset]
    found.loc[unset, "value"] = _text(rows["Section"])[unset]
    return found


def _four_eyes(synthesis: pd.DataFrame) -> pd.DataFrame | None:
    """Écriture validée par personne ou par son opérateur, comme le contrôle `operator_validator` du traitement."""
    if not _has(synthesis, "Operator_ID", "Validator_ID"):
        return None
    operator = synthesis["Operator_ID"].fillna("").astype(str)
    validator = synthesis["Validator_ID"].fillna("").astype(str)
    alone = validator.isin(["", " "])
    rows = ~operator.isin(["", " ", "batch"]) & (alone | operator.eq(validator))
    return pd.DataFrame(
        {
            "code": pd.Series(SAME_OPERATOR, index=synthesis.index).mask(alone, VALIDATOR_EMPTY)[rows],
            "rule": "",
            "source": ENTRIES_SOURCE,
            "source_column": "Validator_ID",
            "key_column": "Operator_ID",
            "value": _text(operator)[rows],
            "found": "",
        }
    )


def diagnose(synthesis: pd.DataFrame, sources: Mapping[str, pd.DataFrame]) -> tuple[dict[str, Any], pd.DataFrame]:
    """Origine des anomalies de la synthèse OD : (résumé pour les métriques, table du fichier de détail).

    `sources` : les fichiers déposés, tels que le traitement les a lus. C'est dans ces fichiers que les causes se
    cherchent, parce que ce sont eux que le métier corrige.
    """
    found = {
        "Section_T_NT": _section(synthesis, sources.get("perimeters")),
        "PCI_Classification": _pci_classification(synthesis, sources),
        "Is_PCI_Excluded": _pci_exclusion(synthesis, sources),
        "Account_Typology": _account_typology(synthesis, sources.get("accounts")),
        "Entry_Type": _mapped(
            synthesis, sources.get("mapping_app_passage"), column="Entry_Type", key="Accounting_Application", source="mapping_app_passage"
        ),
        "Department": _department(synthesis, sources.get("mapping_user_department")),
        "BU3_BU5_ShortName": _business_unit(synthesis, sources.get("mapping_bu_agr")),
        "Management_Application_Description": _mapped(
            synthesis,
            sources.get("mapping_app_description"),
            column="Management_Application_Description",
            key="Management_Application",
            source="mapping_app_description",
        ),
        "Validator_ID": _four_eyes(synthesis),
        "Operator_Name": _person_name(synthesis, sources.get("mapping_user_department"), column="Operator_Name", identifier="Operator_ID"),
        "Validator_Name": _person_name(
            synthesis, sources.get("mapping_user_department"), column="Validator_Name", identifier="Validator_ID"
        ),
    }
    counted = _counted(found)
    return _summary(counted), _detail(counted)
