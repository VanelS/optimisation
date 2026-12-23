"""Reproduction déterministe du projet EasyMorph de génération des données OD."""
from __future__ import annotations
import logging
import re
from typing import Any
import pandas as pd
from rapidfuzz import fuzz
from app.core.data_issues import MAX_CONCERNED_KEYS, DataIssue, IssueCode
from app.main_pipeline_control.step2_data_transformation.transform import (
    filter_report,
    od_anomaly_origins,
    od_coherence_checks,
    od_person_names,
)
from app.main_pipeline_control.step2_data_transformation.transform.registry import register
_logger = logging.getLogger(__name__)
MISSING = "Missing"
REQUIRED_SOURCES = frozenset(
    {
        "entries_od",
        "accounts",
        "accounting_entities",
        "perimeters",
        "excluded_sections",
        "fx_rates",
        "ematch_correction_details",
        "mapping_pci_exception",
        "mapping_section_exception",
        "mapping_bu_agr",
        "mapping_app_passage",
        "mapping_user_department",
        "mapping_app_description",
    }
)
DEFAULT_ENTITIES = (
    "NX000",
    "NX278",
    "NX284",
    "NX91D",
    "NX76C",
    "PA868",
    "PA275",
    "PA273",
    "PA79E",
    "PA904",
    "PA869",
    "PA29E",
)
CONTROL_COLUMNS = {
    "section": "Section_T_NT",
    "pci": "PCI_Classification",
    "entry_type": "Entry_Type",
    "department": "Department",
    "bu": "BU3_BU5_ShortName",
    "app_description": "Management_Application_Description",
}
class OdDataGenerationError(ValueError):
    """Le jeu de sources ne permet pas une génération OD fiable."""
    def __init__(self, message: str, *, issues: tuple[DataIssue, ...] | list[DataIssue] = ()) -> None:
        super().__init__(message)
        self.issues: list[DataIssue] = list(issues)
def _required(df: pd.DataFrame, columns: set[str], source: str) -> None:
    missing = sorted(columns - set(df.columns))
    if missing:
        message = f"Source {source!r}: colonnes obligatoires absentes: {missing}"
        raise OdDataGenerationError(
            message,
            issues=[
                DataIssue(IssueCode.MISSING_COLUMNS, source=source, columns=tuple(missing), count=len(missing), technical_message=message)
            ],
        )
def _unique(df: pd.DataFrame, columns: list[str], source: str) -> None:
    if not columns or df.empty:
        return
    duplicates = df[df.duplicated(columns, keep=False)]
    if not duplicates.empty:
        sample = duplicates[columns].drop_duplicates().head(5).to_dict("records")
        message = f"Source {source!r}: clé non unique {columns}; exemples: {sample}"
        raise OdDataGenerationError(
            message,
            issues=[
                DataIssue(
                    IssueCode.NON_UNIQUE_KEY,
                    source=source,
                    columns=tuple(columns),
                    count=int(duplicates[columns].drop_duplicates().shape[0]),
                    examples=tuple("; ".join(f"{k}={v}" for k, v in record.items()) for record in sample),
                    technical_message=message,
                )
            ],
        )
def _text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()
def _normalize_displayname(series: pd.Series) -> pd.Series:
    """Reproduit le nettoyage EasyMorph des noms d'affichage."""
    result = _text(series)
    result = result.str.replace(r"\s*\(EXT\)\s*", "", regex=True)
    result = result.str.replace(r"\s*\([^)]*\)\s*$", "", regex=True)
    return result.str.normalize("NFD").str.encode("ascii", errors="ignore").str.decode("ascii")
def _lookup(
    left: pd.DataFrame,
    right: pd.DataFrame,
    *,
    left_on: str,
    right_on: str,
    columns: list[str],
    source: str,
    suffix: str = "_lookup",
) -> pd.DataFrame:
    _required(left, {left_on}, "entries_od")
    _required(right, {right_on, *columns}, source)
    _unique(right, [right_on], source)
    selected = right[[right_on, *columns]].copy()
    return left.merge(selected, how="left", left_on=left_on, right_on=right_on, suffixes=("", suffix)).drop(
        columns=[right_on] if right_on != left_on and right_on in left.columns else [], errors="ignore"
    )
def _coalesce(df: pd.DataFrame, target: str, candidates: list[str], default: str = MISSING) -> None:
    result = pd.Series("", index=df.index, dtype="object")
    for name in candidates:
        if name in df.columns:
            values = _text(df[name])
            result = result.where(result.ne(""), values)
    df[target] = result.replace("", default)
def _user_lookup(users: pd.DataFrame, key: str, columns: list[str]) -> pd.DataFrame:
    """Prépare un lookup utilisateur sans confondre alias et conflits métier."""
    keyed_users = users.loc[_text(users[key]).ne(""), [key, *columns]].copy()
    keyed_users[key] = _text(keyed_users[key]).str.lower()
    for column in columns:
        keyed_users[column] = _text(keyed_users[column])
    divergent_columns = keyed_users.groupby(key, dropna=False)[columns].nunique(dropna=False).gt(1)
    conflicts = divergent_columns.any(axis=1)
    if conflicts.any():
        conflicting_keys = conflicts[conflicts].index.tolist()
        sample = keyed_users.loc[keyed_users[key].isin(conflicting_keys)].head(10).to_dict("records")
        message = f"Source 'mapping_user_department': {key!r} contradictoire; clés: {conflicting_keys[:5]}; exemples: {sample}"
        raise OdDataGenerationError(
            message,
            issues=[
                DataIssue(
                    IssueCode.CONTRADICTORY_USER_MAPPING,
                    source="mapping_user_department",
                    columns=(key,),
                    count=len(conflicting_keys),
                    concerned_keys=tuple(conflicting_keys[:MAX_CONCERNED_KEYS]),
                    key_conflicts={
                        identifier: tuple(column for column in columns if divergent_columns.at[identifier, column])
                        for identifier in conflicting_keys[:MAX_CONCERNED_KEYS]
                    },
                    technical_message=message,
                )
            ],
        )
    return keyed_users.drop_duplicates(subset=[key])
def _build_pci(accounts: pd.DataFrame, exceptions: pd.DataFrame) -> pd.DataFrame:
    _required(accounts, {"Code", "Accounts type"}, "accounts")
    pci = accounts.copy()
    rename = {
        "Code": "PCI",
        "Accounting pl type": "Accouting_PnL_Type",
        "Type": "Accounting_Type",
        "P/l": "Accounting_Result",
        "P/l df": "Accounting_Result_df",
        "Instrument": "eMatch_Product",
        "Accounts type": "Account_Typology",
    }
    pci = pci.rename(columns=rename)
    # C6 — Keep colonnes PCI (iso EasyMorph action index 3 de PCI List) :
    # ne conserver que les 8 colonnes attendues AVANT le full join exceptions.
    PCI_KEEP_COLUMNS = [
        "PCI",  # ex "Code"
        "Accouting_PnL_Type",
        "Accounting_Type",
        "Accounting_Result",
        "Accounting_Result_df",
        "eMatch_Product",
        "Account_Typology",
        "Perimeter",
    ]
    pci = pci[[c for c in PCI_KEEP_COLUMNS if c in pci.columns]]
    _required(exceptions, {"PCI"}, "mapping_pci_exception")
    exception_columns = [c for c in ("Exception_root_cause", "Is_PCI_Excluded", "PCI_Classification") if c in exceptions.columns]
    # D1/D3 — EasyMorph sépare en 3 étapes :
    # 1. FullJoin (outer) sur double clé (PCI, PCI_Typology) → Exception_root_cause
    # 2. Lookup sur clé simple PCI → Is_PCI_Excluded (premier match)
    # 3. Lookup sur clé simple PCI → PCI_Classification (premier match)
    # Les lookups alimentent les colonnes AVANT la logique de défaut ci-dessous.
    if "PCI_Typology" in exceptions.columns and "Account_Typology" in pci.columns:
        _unique(exceptions, ["PCI", "PCI_Typology"], "mapping_pci_exception")
        # Étape 1 : FullJoin sur double clé — ramène SEULEMENT Exception_root_cause
        root_cause_cols = [c for c in ["Exception_root_cause"] if c in exceptions.columns]
        if root_cause_cols:
            selected = exceptions[["PCI", "PCI_Typology", *root_cause_cols]].copy()
            pci = pci.merge(
                selected,
                how="outer",
                left_on=["PCI", "Account_Typology"],
                right_on=["PCI", "PCI_Typology"],
            )
            pci = pci.drop(columns="PCI_Typology", errors="ignore")
        # Étape 2 : Lookup Is_PCI_Excluded sur clé simple PCI (premier match)
        if "Is_PCI_Excluded" in exceptions.columns:
            exc_lookup = exceptions.drop_duplicates(subset=["PCI"])[["PCI", "Is_PCI_Excluded"]]
            pci = pci.merge(exc_lookup, how="left", on="PCI", suffixes=("", "_exc"))
            if "Is_PCI_Excluded_exc" in pci.columns:
                pci["Is_PCI_Excluded"] = pci["Is_PCI_Excluded_exc"]
                pci = pci.drop(columns="Is_PCI_Excluded_exc")
        # Étape 3 : Lookup PCI_Classification sur clé simple PCI (premier match)
        if "PCI_Classification" in exceptions.columns:
            exc_lookup = exceptions.drop_duplicates(subset=["PCI"])[["PCI", "PCI_Classification"]]
            pci = pci.merge(exc_lookup, how="left", on="PCI", suffixes=("", "_exc"))
            if "PCI_Classification_exc" in pci.columns:
                pci["PCI_Classification"] = pci["PCI_Classification_exc"]
                pci = pci.drop(columns="PCI_Classification_exc")
    else:
        _unique(exceptions, ["PCI"], "mapping_pci_exception")
        pci = pci.merge(exceptions[["PCI", *exception_columns]], how="outer", on="PCI")
    code = _text(pci["PCI"])
    prefix = pd.to_numeric(code.str[:1], errors="coerce")
    prefix3 = pd.to_numeric(code.str[:3], errors="coerce")
    # C3 — EasyMorph iferror : si le préfixe n'est pas numérique → "Missing"
    is_numeric = prefix.notna()
    default_classification = pd.Series(MISSING, index=pci.index)
    default_classification = default_classification.mask(is_numeric, "Bilan")
    default_classification = default_classification.mask(prefix.isin([6, 7]), "PnL")
    default_classification = default_classification.mask(prefix.eq(9), "Hors bilan")
    default_classification = default_classification.mask(prefix3.eq(566), MISSING)
    if "PCI_Classification" not in pci:
        pci["PCI_Classification"] = default_classification
    else:
        pci["PCI_Classification"] = _text(pci["PCI_Classification"]).replace("", pd.NA).fillna(default_classification)
    if "Is_PCI_Excluded" not in pci:
        pci["Is_PCI_Excluded"] = pd.NA
    current = _text(pci["Is_PCI_Excluded"]).replace("", pd.NA)
    # C2 — EasyMorph DefaultValue : PCI 566 → "Missing", sinon "False"
    code = _text(pci["PCI"])
    prefix3_default = pd.to_numeric(code.str[:3], errors="coerce")
    default_excluded = pd.Series("False", index=pci.index)
    default_excluded = default_excluded.mask(prefix3_default.eq(566), MISSING)
    pci["Is_PCI_Excluded"] = current.fillna(default_excluded)
    # C4 — EasyMorph bloque le traitement si PCI dupliqué après le full join.
    # Les lignes orphelines (exceptions sans compte) doivent être conservées
    # uniquement si elles ne créent pas de doublon.
    if "Account_Typology" in pci.columns:
        has_typology = _text(pci["Account_Typology"]).ne("")
        dups = pci.duplicated("PCI", keep=False)
        orphans = dups & ~has_typology
        # Ne retirer que les orphelines dont le PCI existe aussi avec données compte
        orphan_pcis_with_data = set(pci.loc[dups & has_typology, "PCI"])
        removable = orphans & pci["PCI"].isin(orphan_pcis_with_data)
        pci = pci.loc[~removable]
    _unique(pci, ["PCI"], "accounts + mapping_pci_exception")
    return pci
def _build_perimeters(
    perimeters: pd.DataFrame,
    entities: pd.DataFrame,
    exclusions: pd.DataFrame,
    exceptions: pd.DataFrame,
    bu_mapping: pd.DataFrame,
) -> pd.DataFrame:
    _required(perimeters, {"Section", "Service", "Accounting entity"}, "perimeters")
    result = perimeters.copy()
    # "Accounting entity" is the canonical perimeter key.  Some source files
    # also expose a legacy "Entity" column; remove it before the canonical
    # column is renamed below to keep DataFrame column labels unique.
    if "Entity" in result.columns:
        result = result.drop(columns="Entity")
    # --- Full joins entités/exclusions (iso EasyMorph) ---
    if "Code" in entities.columns:
        entity_columns = [c for c in ("Description", "Short label", "Area", "Base ccy", "Localization") if c in entities]
        _unique(entities, ["Code"], "accounting_entities")
        # C6 — Utiliser suffixes=("_perim", "") pour que les colonnes entité
        # gardent le nom canonique (Area, Localization) et que les colonnes
        # périmètre portent le suffixe _perim.
        overlapping = [c for c in entity_columns if c in result.columns]
        result = result.merge(
            entities[["Code", *entity_columns]],
            how="outer",
            left_on="Accounting entity",
            right_on="Code",
            suffixes=("_perim", ""),
        )
        # Supprimer les colonnes périmètre dupliquées (_perim) — EasyMorph
        # Keep retient Area(2)/Localization(2) (entité) et supprime les originaux.
        for col in overlapping:
            perim_col = f"{col}_perim"
            if perim_col in result.columns:
                result = result.drop(columns=perim_col)
    if "Section" in exclusions.columns:
        exclusion_columns = [c for c in ("Exclusion p/l", "Comment") if c in exclusions]
        _unique(exclusions, ["Section"], "excluded_sections")
        result = result.merge(exclusions[["Section", *exclusion_columns]], how="outer", on="Section")
    # C6 — Keep colonnes périmètre (iso EasyMorph action 3 de Perimeter List
    # eMatch xlsx) : ne conserver que les 19 colonnes attendues AVANT la logique
    # Section/Sub-section et les renommages.
    PERIMETER_KEEP_COLUMNS = [
        "Section",
        "Sub-section",
        "Service",
        "Unit manager",
        "Section manager",
        "Business unit 3",
        "Business unit 4",
        "Bu 5 - domain",
        "Accounting entity",
        "Ccy base",
        "Accounting closing",
        "Domain name",
        "Description",
        "Short label",
        "Area",
        "Base ccy",
        "Localization",
        "Exclusion p/l",
        "Comment",
    ]
    available = [c for c in PERIMETER_KEEP_COLUMNS if c in result.columns]
    result = result[available]
    # C1 — Section/Sub-section : reproduire la logique EasyMorph de déduplication.
    # EasyMorph : 1) supprimer Sub-section, 2) dédupliquer, 3) retirer les
    # sections ayant au moins une ligne racine (Section == Sub-section),
    # 4) réappendre les lignes racines.
    if "Sub-section" in result.columns:
        section = _text(result["Section"])
        subsection = _text(result["Sub-section"])
        root_rows = result.loc[section.eq(subsection)].copy()
        without_subsection = result.drop(columns="Sub-section").drop_duplicates()
        root_sections = set(root_rows["Section"].dropna().unique())
        non_root = without_subsection.loc[~without_subsection["Section"].isin(root_sections)]
        result = pd.concat(
            [non_root, root_rows.drop(columns="Sub-section")],
            ignore_index=True,
        )
    result = result.rename(
        columns={
            "Service": "Section_Service",
            "Unit manager": "Division_Manager",
            "Section manager": "Section_Manager",
            "Business unit 3": "BU3",
            "Business unit 4": "BU4",
            "Bu 5 - domain": "BU5",
            "Accounting entity": "Entity",
            "Ccy base": "Ref_Ccy",
            "Accounting closing": "Localisation_Accounting_Closing",
            "Description": "Entity_FullName",
            "Short label": "Entity_ShortName",
            "Domain name": "Domain_Name",
            "Base ccy": "Base_Ccy",
            "Localization": "Localisation",
            "Exclusion p/l": "Is_Section_Result_Excluded",
            "Comment": "Excluded_Section_Commentary",
        }
    )
    result = result.drop_duplicates()
    excluded = (
        _text(result.get("Is_Section_Result_Excluded", pd.Series("", index=result.index))).str.lower().isin({"true", "1", "yes", "oui"})
    )
    service = _text(result["Section_Service"])
    result["Section_T_NT"] = "NT"
    result.loc[service.isin(["CMF", "CMFR", "PnL-BS-PA CMFR", "PnL-BS-PA CMF"]), "Section_T_NT"] = "T"
    result.loc[service.eq(""), "Section_T_NT"] = MISSING
    result.loc[excluded, "Section_T_NT"] = "NT"
    if "Section" in exceptions.columns:
        _unique(exceptions, ["Section"], "mapping_section_exception")
        override_columns = [
            c
            for c in (
                "Entity",
                "Entity_FullName",
                "Area",
                "Section_Service",
                "Division_Manager",
                "Section_Manager",
                "BU3",
                "BU4",
                "BU5",
                "Section_T_NT",
            )
            if c in exceptions
        ]
        result = result.merge(exceptions[["Section", *override_columns]], how="outer", on="Section", suffixes=("", "_override"))
        for column in override_columns:
            override = f"{column}_override"
            if override in result:
                values = _text(result[override])
                result[column] = values.where(values.ne(""), result.get(column, ""))
                result = result.drop(columns=override)
    result["BU3_BU5"] = _text(result.get("BU3", pd.Series("", index=result.index))).where(
        _text(result.get("BU3", pd.Series("", index=result.index))).ne("Global Markets"),
        _text(result.get("BU5", pd.Series("", index=result.index))),
    )
    if {"BU3_BU5_FullName", "BU3_BU5_ShortName"}.issubset(bu_mapping.columns):
        _unique(bu_mapping, ["BU3_BU5_FullName"], "mapping_bu_agr")
        result = result.merge(
            bu_mapping[["BU3_BU5_FullName", "BU3_BU5_ShortName"]],
            how="left",
            left_on="BU3_BU5",
            right_on="BU3_BU5_FullName",
        )
        # EasyMorph Lookup ne ramène que BU3_BU5_ShortName ; supprimer la
        # colonne résiduelle pour éviter qu'elle ne se propage en aval.
        result = result.drop(columns="BU3_BU5_FullName", errors="ignore")
    _coalesce(result, "BU3_BU5_ShortName", ["BU3_BU5_ShortName"], MISSING)
    # Le outer join (iso FullJoin EasyMorph) peut introduire des lignes
    # orphelines sans Section.  L'unicité ne porte que sur les lignes ayant
    # une Section renseignée.
    has_section = _text(result["Section"]).ne("")
    _unique(result.loc[has_section], ["Section"], "perimeters enrichis")
    return result
def _directory(directory_windows: pd.DataFrame | None, directory_people: pd.DataFrame | None) -> pd.DataFrame:
    windows = directory_windows.copy() if directory_windows is not None else pd.DataFrame()
    people = directory_people.copy() if directory_people is not None else pd.DataFrame()
    if "displayname" not in people.columns and {"nom", "prenom"}.issubset(people.columns):
        people["displayname"] = _text(people["nom"]).str.lower() + " " + _text(people["prenom"]).str.lower()
    if "iup" in people.columns:
        _unique(people, ["iup"], "directory_people")
    if "iup" in windows.columns and "iup" in people.columns:
        windows = windows.merge(people[["iup", "displayname"]], how="outer", on="iup", suffixes=("", "_people"))
        _coalesce(windows, "displayname", ["displayname", "displayname_people"], "")
    if "displayname" in windows.columns:
        windows["displayname"] = _normalize_displayname(windows["displayname"])
    if "windowsaccount" in windows.columns:
        windows["windowsaccount"] = _text(windows["windowsaccount"]).str.lower()
        _unique(windows, ["windowsaccount"], "directory_windows")
    if windows.empty and not people.empty and "windowsaccount" in people.columns:
        windows = people.copy()
    return windows
def _enrich_entries(
    entries: pd.DataFrame,
    pci: pd.DataFrame,
    perimeters: pd.DataFrame,
    sources: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    _required(
        entries,
        {
            "Entity",
            "Activity",
            "Accounting_Application",
            "Management_Application",
            "PCI",
            "Base_Ccy",
            "Operator_ID",
            "Validator_ID",
            "Document_Nb",
            "Writing_Ledger_Row_Nb",
            "Normative_Code",
        },
        "entries_od",
    )
    # Filtrer les lignes vides ou sans Document_Nb / Writing_Ledger_Row_Nb
    valid_entries_mask = _text(entries["Document_Nb"]).ne("") & _text(entries["Writing_Ledger_Row_Nb"]).ne("")
    result = entries.loc[valid_entries_mask].copy()
    # Si des colonnes enrichies existent déjà dans le fichier source brut, les retirer pour éviter les collisions
    columns_to_strip = [
        "Section",
        "FX_Rate",
        "Amount BaseCcy M€",
        "Department",
        "Management_Application_Description",
        "Key",
    ]
    result = result.drop(columns=[c for c in columns_to_strip if c in result.columns], errors="ignore")
    for amount in ("Net_Amount_Base_Ccy", "Net_Amount_Accounting_Ccy"):
        if amount in result:
            result[amount] = _text(result[amount]).str.replace(",", ".", regex=False)
    activity = _text(result["Activity"])
    result["Section"] = activity.where(activity.str[:2].eq("AA"), activity.str.slice(2, 5))
    result["Operator_ID"] = _text(result["Operator_ID"]).str.lower()
    app_passage = sources["mapping_app_passage"]
    result = _lookup(
        result,
        app_passage,
        left_on="Accounting_Application",
        right_on="Accounting_Application",
        columns=["Writing_Output_Typology", "Entry_Type"],
        source="mapping_app_passage",
    )
    pci_columns = [c for c in pci.columns if c != "PCI" and c != "PCI_Description" and not c.startswith("_source_")]
    result = _lookup(result, pci, left_on="PCI", right_on="PCI", columns=pci_columns, source="pci_reference")
    fx = sources["fx_rates"]
    rate_column = "Rate front" if "Rate front" in fx.columns else "FX_Rate"
    result = _lookup(result, fx, left_on="Base_Ccy", right_on="Ccy", columns=[rate_column], source="fx_rates")
    result = result.rename(columns={rate_column: "FX_Rate"})
    if "Net_Amount_Base_Ccy" in result:
        amount = pd.to_numeric(result["Net_Amount_Base_Ccy"], errors="coerce")
        rate = pd.to_numeric(result["FX_Rate"], errors="coerce")
        result["Amount BaseCcy M€"] = amount * rate / 1_000_000
    users = sources["mapping_user_department"].copy()
    date_columns = [column for column in users.columns if column == "added_date"]
    if "ID_Number" in users.columns and not date_columns:
        normalized_columns = [
            (column, re.sub(r"[\s_./\\-]+", "", column.casefold())) for column in users.columns if isinstance(column, str)
        ]
        date_columns = [column for column, normalized in normalized_columns if normalized == "addeddate"]
        if not date_columns:
            # Compare whole names, not partial/token scores that also match unrelated dates.
            date_columns = [
                column for column, normalized in normalized_columns if fuzz.ratio(normalized, "addeddate", score_cutoff=90) >= 90
            ]
    if "ID_Number" in users.columns and len(date_columns) > 1:
        date_columns = sorted(date_columns)
        message = f"Source 'mapping_user_department': colonne 'added_date' ambigue: {date_columns}"
        raise OdDataGenerationError(
            message,
            issues=[
                DataIssue(
                    IssueCode.UNKNOWN,
                    source="mapping_user_department",
                    columns=tuple(date_columns),
                    count=len(date_columns),
                    technical_message=message,
                )
            ],
        )
    if "ID_Number" in users.columns and date_columns:
        numbers = _text(users["ID_Number"]).str.lower()
        dates = pd.to_datetime(_text(users[date_columns[0]]), format="mixed", dayfirst=True, errors="coerce", utc=True)
        latest_dates = dates.groupby(numbers).transform("max")
        # Keep ties for the existing conflict checks, and leave unnumbered users unchanged.
        users = users.loc[numbers.eq("") | latest_dates.isna() | dates.eq(latest_dates)].copy()
    user_columns = [
        c
        for c in (
            "Operator_Name",
            "Department",
            "Department_FullName",
            "Department_SubService",
            "Department_SubService_FullName",
        )
        if c in users
    ]
    user_names: list[dict[str, str]] = []
    for key, suffix in (("ID_Letter", "_letter"), ("ID_Number", "_number")):
        if key not in users:
            continue
        keyed_users = _user_lookup(users, key, user_columns)
        user_names.append(od_person_names.mapping(keyed_users, key, "Operator_Name"))
        selected = keyed_users[[key, *user_columns]].rename(columns={c: f"{c}{suffix}" for c in user_columns})
        result = result.merge(selected, how="left", left_on="Operator_ID", right_on=key).drop(columns=key, errors="ignore")
    directory = _directory(sources.get("directory_windows"), sources.get("directory_people"))
    if {"windowsaccount", "displayname"}.issubset(directory.columns):
        result = result.merge(
            directory[["windowsaccount", "displayname"]],
            how="left",
            left_on="Operator_ID",
            right_on="windowsaccount",
        ).drop(columns="windowsaccount", errors="ignore")
    if {"iup", "displayname"}.issubset(directory.columns):
        iup_lookup = directory[["iup", "displayname"]].copy()
        cleaned_iup = _text(iup_lookup["iup"])
        iup_lookup = iup_lookup.loc[cleaned_iup.ne("")]
        iup_lookup["iup"] = cleaned_iup.loc[iup_lookup.index].str.upper()
        iup_lookup = iup_lookup.rename(columns={"displayname": "displayname_iup"})
        iup_lookup = iup_lookup.drop_duplicates(subset=["iup"])
        result["_iup_tmp"] = _text(result["Operator_ID"]).str.upper()
        result = result.merge(iup_lookup, how="left", left_on="_iup_tmp", right_on="iup")
        result = result.drop(columns=["_iup_tmp", "iup"], errors="ignore")
    for column in user_columns:
        if column == "Operator_Name":
            _coalesce(
                result,
                column,
                ["displayname", "displayname_iup", f"{column}_letter", f"{column}_number"],
                MISSING,
            )
        else:
            _coalesce(result, column, [f"{column}_letter", f"{column}_number"], MISSING)
    # Nom du validateur : mêmes sources et même ordre que le nom de l'opérateur, sans jointure de plus.
    result["Validator_Name"] = od_person_names.names(
        result["Validator_ID"],
        [
            od_person_names.mapping(directory, "windowsaccount", "displayname"),
            od_person_names.mapping(directory, "iup", "displayname"),
            *user_names,
        ],
        default=MISSING,
    )
    non_manual = _text(result.get("Entry_Type", pd.Series("", index=result.index))).ne("Manu.")
    result.loc[non_manual, "Department"] = _text(result.loc[non_manual, "Management_Application"])
    app_description = sources["mapping_app_description"]
    result = _lookup(
        result,
        app_description,
        left_on="Management_Application",
        right_on="Management_Application",
        columns=["Management_Application_Description"],
        source="mapping_app_description",
    )
    # Filtrer les lignes orphelines (introduites par le outer join E3) pour les
    # lookups : seules les lignes avec une Section renseignée sont utilisables.
    # Le référentiel complet (avec orphelines) reste dans l'artefact perimeter_list_all.
    perimeters_for_lookup = perimeters.loc[_text(perimeters["Section"]).ne("")]
    entity_cols = [c for c in ("Entity", "Entity_FullName", "Entity_ShortName", "Area") if c in perimeters_for_lookup]
    entity_reference = perimeters_for_lookup[entity_cols].drop_duplicates()
    # Section-level overrides (e.g. mapping_section_exception) may set
    # entity-level attributes like Area for some sections but not others,
    # producing multiple rows per Entity that differ only by NaN vs a real
    # value.  Collapse to one row per Entity, preferring non-null values.
    non_entity = [c for c in entity_cols if c != "Entity"]
    if non_entity:
        entity_reference = entity_reference.sort_values(non_entity, na_position="last").drop_duplicates(subset=["Entity"], keep="first")
    entity_columns = [c for c in entity_reference if c != "Entity"]
    result = _lookup(result, entity_reference, left_on="Entity", right_on="Entity", columns=entity_columns, source="perimeters par entité")
    # EasyMorph entity lookups (Module 2 actions 19-22) ont DefaultValue="Missing"
    # pour Entity_FullName, Entity_ShortName et Area.  Sans cette normalisation
    # les écritures dont l'Entity est absente du référentiel garderaient NaN.
    for _ec in entity_columns:
        _coalesce(result, _ec, [_ec], MISSING)
    perimeter_columns = [
        c
        for c in (
            "Section_Service",
            "Division_Manager",
            "Section_Manager",
            "BU3",
            "BU4",
            "BU5",
            "Ref_Ccy",
            "Localisation_Accounting_Closing",
            "Localisation",
            "Is_Section_Result_Excluded",
            "Excluded_Section_Commentary",
            "Section_T_NT",
            "BU3_BU5",
            "BU3_BU5_ShortName",
            "Base_Ccy",
        )
        if c in perimeters_for_lookup
    ]
    result = _lookup(result, perimeters_for_lookup, left_on="Section", right_on="Section", columns=perimeter_columns, source="perimeters")
    # Clé OD pour le contrôle d'unicité et le lookup eMatch (appliqué plus tard
    # dans build(), après le filtre de synthèse — iso EasyMorph "OD Final").
    result["Key"] = _text(result["Document_Nb"]) + "|" + _text(result["Writing_Ledger_Row_Nb"])
    _coalesce(result, "Base_Ccy", ["Base_Ccy", "Base_Ccy_lookup"], MISSING)
    for column in (
        "Section_T_NT",
        "PCI_Classification",
        "Account_Typology",
        "Entry_Type",
        "Is_PCI_Excluded",
        "Management_Application_Description",
    ):
        _coalesce(result, column, [column], MISSING)
    # Logique IFT spécifique à Is_PCI_Excluded — reproduit l'action 24
    # d'EasyMorph Module 2, appliquée au niveau de chaque écriture OD.
    # PCI_Description vient du CSV OD (renommée depuis "Libelle long PCI"),
    # pas du référentiel PCI.
    exception_root = _text(result.get("Exception_root_cause", pd.Series("", index=result.index)))
    pci_desc = _text(result.get("PCI_Description", pd.Series("", index=result.index)))
    # C8 — EasyMorph contains() est sensible à la casse par défaut
    contains_ift = pci_desc.str.contains("IFT", case=True, na=False)
    contains_encours = pci_desc.str.contains("En-cours/Emprunt", case=True, na=False)
    result.loc[exception_root.eq("") & contains_ift & contains_encours, "Is_PCI_Excluded"] = MISSING
    return result
def _business_filters(df: pd.DataFrame) -> list[tuple[str, pd.Series]]:
    """Filtres métier, dans l'ordre du rapport des filtres : (clé, écritures que ce filtre retire)."""
    account_allowed = _text(df["PCI_Classification"]).eq("PnL") | _text(df["Account_Typology"]).isin(["STANDARD", MISSING])
    return [
        ("section_nt", _text(df["Section_T_NT"]).eq("NT")),
        ("entry_type_auto", _text(df["Entry_Type"]).eq("Auto.")),
        ("pci_excluded", _text(df["Is_PCI_Excluded"]).eq("True")),
        ("account_typology", ~account_allowed),
        ("normative_code", _text(df["Normative_Code"]).isin(["INT", "LOC"])),
    ]
def _kept(filters: list[tuple[str, pd.Series]], index: pd.Index) -> pd.Series:
    """Écritures qu'aucun de ces filtres ne retire."""
    kept = pd.Series(True, index=index)
    for _key, removed in filters:
        kept &= ~removed
    return kept
def _business_mask(df: pd.DataFrame) -> pd.Series:
    """C5 — Filtre métier SANS restriction aux entités (iso EasyMorph Check OD unicity)."""
    return _kept(_business_filters(df), df.index)
def _synthesis_mask(df: pd.DataFrame, entities: tuple[str, ...] | None) -> pd.Series:
    """Filtre métier, restreint aux ``entities`` seulement si une liste est donnée (``None`` : toutes les entités)."""
    mask = _business_mask(df)
    return mask if entities is None else mask & _text(df["Entity"]).isin(entities)
def _controls(
    df: pd.DataFrame,
    sources: dict[str, pd.DataFrame],
    *,
    full_data: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    controls: dict[str, pd.DataFrame] = {}
    for name, column in CONTROL_COLUMNS.items():
        if name == "section":
            mask = _text(df[column]).ne("T")
        elif name == "pci":
            mask = (
                _text(df["PCI_Classification"]).eq(MISSING)
                | _text(df["Is_PCI_Excluded"]).eq(MISSING)
                | _text(df["Account_Typology"]).ne("STANDARD")
            )
        else:
            mask = _text(df[column]).eq(MISSING)
        controls[name] = df.loc[mask].copy()
    # Le contrôle operator_validator porte sur full_data (toutes les écritures
    # enrichies), comme dans le Module 2 d'EasyMorph — pas sur la synthèse filtrée.
    # D8 — EasyMorph agrège par (Management_Application, Accounting_Application,
    # Validator_ID, Operator_ID, Entry_Type, Operator_Name, Is_OK) et compte
    # le nombre d'écritures (Nb_Entries), puis filtre Is_OK = FALSE.
    ov_data = full_data if full_data is not None else df
    operator = ov_data["Operator_ID"].fillna("").astype(str)
    validator = ov_data["Validator_ID"].fillna("").astype(str)
    pre_filter = operator.ne("") & operator.ne(" ") & operator.ne("batch")
    is_ok = operator.ne(validator) & validator.ne(" ") & validator.ne("")
    ov_filtered = ov_data.loc[pre_filter].copy()
    ov_filtered["Is_OK"] = is_ok.loc[pre_filter]
    group_cols = [
        c
        for c in [
            "Management_Application",
            "Accounting_Application",
            "Validator_ID",
            "Operator_ID",
            "Entry_Type",
            "Operator_Name",
            "Is_OK",
        ]
        if c in ov_filtered.columns
    ]
    if group_cols and "Key" in ov_filtered.columns:
        aggregated = ov_filtered.groupby(group_cols, dropna=False).agg(Nb_Entries=("Key", "count")).reset_index()
        controls["operator_validator"] = aggregated.loc[~aggregated["Is_OK"]].copy()
    else:
        controls["operator_validator"] = ov_filtered.loc[~ov_filtered["Is_OK"]].copy()
    people = sources.get("directory_people")
    if people is not None and not controls["department"].empty and "iup" in people.columns:
        hierarchy_columns = [
            column
            for column in (
                "nom",
                "prenom",
                "hierarchiqueiup",
                "hierarchiquenom",
                "hierarchiqueprenom",
                "mvt_aff5code",
                "mvt_aff5liben",
                "mvt_aff6code",
                "mvt_aff6liben",
                "mvt_aff7code",
                "mvt_aff7liben",
                "mvt_aff8code",
                "mvt_aff8liben",
                "mvt_aff9code",
                "mvt_aff9liben",
                "mvt_aff10code",
                "mvt_aff10liben",
            )
            if column in people.columns
        ]
        if hierarchy_columns:
            people_lookup = people[["iup", *hierarchy_columns]].copy()
            people_lookup["iup"] = _text(people_lookup["iup"]).str.lower()
            people_lookup = people_lookup.drop_duplicates(subset=["iup"])
            controls["department"] = (
                controls["department"]
                .merge(
                    people_lookup,
                    how="left",
                    left_on="Operator_ID",
                    right_on="iup",
                )
                .drop(columns="iup", errors="ignore")
            )
    return controls
def _anomaly_origins(synthesis: pd.DataFrame, sources: dict[str, pd.DataFrame]) -> tuple[dict[str, Any], pd.DataFrame] | None:
    """Origine des anomalies de la synthèse (résumé, table de détail). Une aide : son échec ne coûte pas le run."""
    try:
        return od_anomaly_origins.diagnose(synthesis, sources)
    except Exception as error:  # noqa: BLE001 - le diagnostic ne doit jamais faire échouer la génération OD
        _logger.warning("Origine des anomalies non calculée (%s: %s) : le run continue sans elle.", type(error).__name__, error)
        return None
@register("od_data_generation.build", version="v1")
def build(
    sources: dict[str, pd.DataFrame],
    *,
    synthesis_entities: list[str] | None = None,
    filter_synthesis_entities: bool = False,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Construit Full Data, Synthèse OD et les populations de contrôle.

    La Synthèse OD garde toutes les entités par défaut. ``filter_synthesis_entities=True`` la restreint à
    ``synthesis_entities`` (ou, à défaut, à ``DEFAULT_ENTITIES``) ; une liste seule n'active pas le filtre.
    """
    missing_sources = sorted(REQUIRED_SOURCES - set(sources))
    if missing_sources:
        message = f"Sources OD manquantes: {missing_sources}"
        raise OdDataGenerationError(
            message, issues=[DataIssue(IssueCode.MISSING_SOURCES, examples=tuple(missing_sources), technical_message=message)]
        )
    pci = _build_pci(sources["accounts"], sources["mapping_pci_exception"])
    perimeters = _build_perimeters(
        sources["perimeters"],
        sources["accounting_entities"],
        sources["excluded_sections"],
        sources["mapping_section_exception"],
        sources["mapping_bu_agr"],
    )
    full_data = _enrich_entries(sources["entries_od"], pci, perimeters, sources)
    # C5 — Contrôle d'unicité OD avant restriction d'entités (iso EasyMorph
    # "Check OD unicity" qui applique le filtre métier SANS restriction aux
    # 12 entités).
    # Les masques des filtres sont calculés une fois : ils servent au filtre, à la synthèse et au rapport.
    business_filters = _business_filters(full_data)
    business_mask = _kept(business_filters, full_data.index)
    business_filtered = full_data.loc[business_mask]
    duplicate_keys = business_filtered[business_filtered.duplicated("Key", keep=False)]
    if not duplicate_keys.empty:
        sample = sorted(duplicate_keys["Key"].astype(str).unique())[:5]
        message = f"Clés OD dupliquées après filtre métier: {sample}"
        raise OdDataGenerationError(
            message,
            issues=[
                DataIssue(
                    IssueCode.DUPLICATE_OD_KEYS,
                    source="entries_od",
                    count=int(duplicate_keys["Key"].nunique()),
                    examples=tuple(sample),
                    technical_message=message,
                )
            ],
        )
    # Préfiltrage par liste d'entités : désactivé par défaut (retour métier, une entité absente de la liste
    # avait été retirée à tort), activable par le paramètre `filter_synthesis_entities` du contrôle.
    entities = tuple(synthesis_entities or DEFAULT_ENTITIES) if filter_synthesis_entities else None
    entity_filters = [] if entities is None else [("entity", ~_text(full_data["Entity"]).isin(entities))]
    synthesis = full_data.loc[_kept(entity_filters, full_data.index) & business_mask].copy()
    n_entries = len(sources["entries_od"])
    filters = filter_report.chained(
        filter_report.from_counts(n_entries, [("empty_rows", n_entries - len(full_data))]),
        filter_report.cascade(len(full_data), [*entity_filters, *business_filters]),
    )
    if synthesis.empty:
        message = "Le filtre de Synthèse OD a produit 0 ligne."
        empty_context = {"n_rows_full_data": len(full_data), "n_rows_after_business_filter": len(business_filtered)}
        if entities is not None:
            empty_context["n_synthesis_entities"] = len(entities)
        raise OdDataGenerationError(
            message,
            issues=[
                DataIssue(
                    IssueCode.EMPTY_SYNTHESIS,
                    source="entries_od",
                    count=0,
                    context=empty_context,
                    technical_message=message,
                )
            ],
        )
    # Lookup eMatch corrections — appliqué après le filtre de synthèse,
    # comme dans EasyMorph "OD Final" (actions 5-7, après le filtre action 3).
    correction = sources["ematch_correction_details"]
    if "OD_KEY" in correction.columns:
        correction_columns = [c for c in ("STATUT_CORRECTION_LIBELLE", "CORRECTION_CATEGORIE", "TYPE_CORRECTION_DETAIL") if c in correction]
        if correction_columns:
            _required(correction, {"OD_KEY", *correction_columns}, "ematch_correction_details")
            _unique(correction, ["OD_KEY"], "ematch_correction_details")
            selected = correction[["OD_KEY", *correction_columns]].copy()
            synthesis = synthesis.merge(selected, how="left", left_on="Key", right_on="OD_KEY", suffixes=("", "_ematch")).drop(
                columns="OD_KEY", errors="ignore"
            )
            synthesis = synthesis.rename(
                columns={
                    "STATUT_CORRECTION_LIBELLE": "Correction_Status_Label",
                    "CORRECTION_CATEGORIE": "Correction_Category",
                    "TYPE_CORRECTION_DETAIL": "Correction_Type_Detail",
                }
            )
    # M4 — EasyMorph met "Missing" comme valeur par défaut pour les 3
    # lookups eMatch (actions 4-6 de "OD Final").
    for col in ("Correction_Status_Label", "Correction_Category", "Correction_Type_Detail"):
        if col in synthesis.columns:
            synthesis[col] = synthesis[col].fillna(MISSING)
    # D6 — Colonnes de catégorisation — iso EasyMorph OD Final action 9 :
    # Macro_Category = if([Department]="FDI","Missing","")
    # Submacro_Category = if([Department]="FDI","Missing","")
    is_fdi = _text(synthesis["Department"]).eq("FDI")
    synthesis["Macro_Category"] = ""
    synthesis.loc[is_fdi, "Macro_Category"] = MISSING
    synthesis["Submacro_Category"] = ""
    synthesis.loc[is_fdi, "Submacro_Category"] = MISSING
    controls = _controls(synthesis, sources, full_data=full_data)
    artifacts: dict[str, pd.DataFrame] = {
        "full_data": full_data,
        "synthese_od": synthesis,
        "pci_list_with_exception": pci,
        "perimeter_list_all": perimeters,
        **{f"control_{name}": value for name, value in controls.items()},
    }
    control_counts = {name: len(data) for name, data in controls.items()}
    metrics: dict[str, Any] = {
        "artifacts": artifacts,
        "control_counts": control_counts,
        "draft": any(control_counts.values()),
        "n_rows_full_data": len(full_data),
        "n_rows_synthese_od": len(synthesis),
        "synthesis_entity_filter": entities is not None,
        "filter_report": filters,
    }
    # Contrôles de cohérence déclarés (`od_coherence_checks`) : volume et statut de chacun, pour l'écran d'arrêt.
    metrics["coherence_checks"] = od_coherence_checks.summary(synthesis)
    # D'où vient chaque anomalie : résumé dans les métriques, valeurs à corriger dans `anomaly_origins.csv`.
    origins = _anomaly_origins(synthesis, sources)
    if origins is not None:
        metrics["anomaly_origins"], origin_values = origins
        if not origin_values.empty:
            artifacts["control_anomaly_origins"] = origin_values
    return synthesis, metrics
