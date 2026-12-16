"""Outils du chatbot contextuel pour les écritures manuelles : recherche, enrichissement, agrégats, couverture, comparaison."""

import pandas as pd
import pytest

from app.services.ai import manual_entries_chat_tools as tools
from app.services.ai.manual_entries_chat_tools import EntriesToolContext, ToolInputError, execute_tool

OPERATOR = "Jeanne Operatrice"


def _entries() -> pd.DataFrame:
    rows = [
        # Key, entity, pci, section, amount M€, macro, submacro, source, alternative key, BU short name
        ("0004512345|12", "NX000", "601000", "A12", 1.5, "Fees", "Brokerage", "RULE", "601000|STANDARD|A12|EUR", "GM"),
        ("0004512346|1", "NX000", "702000", "B07", -4.0, "Missing", "Missing", "AI_UNRESOLVED", "702000|STANDARD|B07|USD", "Missing"),
        ("777|2", "PA868", "601000", "A12", 0.5, "Fees", "Missing", "Q1", "601000|STANDARD|A12|USD", "GM"),
        ("888|3", "PA868", "655000", "C01", 1.0, "Missing", "Missing", "NONE", "655000|STANDARD|C01|EUR", "GM"),
        ("999|4", "NX278", "707000", "D04", 3.0, "Valuation", "MtM", "AI_FALLBACK", "707000|STANDARD|D04|EUR", "GM"),
    ]
    records = []
    for position, (key, entity, pci, section, amount, macro, submacro, source, alternative, bu) in enumerate(rows):
        document, line = key.split("|")
        records.append(
            {
                "Key": key,
                "Document_Nb": document,
                "Writing_Ledger_Row_Nb": line,
                "Entity": entity,
                "PCI": pci,
                "Section": section,
                "Activity": f"XX{section}",
                "Accounting_Application": "SAP",
                "Management_Application": "MGT",
                "Base_Ccy": "EUR",
                "Normative_Code": "FRE",
                "Entry_Type": "Manu.",
                "Section_T_NT": "T",
                "Is_PCI_Excluded": "False",
                "PCI_Classification": "PnL",
                "Account_Typology": "STANDARD",
                "Department": "FDI",
                "BU3_BU5": "Global Markets",
                "BU3_BU5_ShortName": bu,
                "Net_Amount_Base_Ccy": f"{amount * 1_000_000:.2f}",
                "FX_Rate": 1.0,
                "Amount BaseCcy M€": amount,
                "Operator_ID": "jope",
                "Operator_Name": OPERATOR,
                "Validator_ID": "vali",
                "macro_category": macro,
                "submacro_category": submacro,
                "categorization_source": source,
                "rule_id": "12" if source == "RULE" else "",
                "categorization_rationale": "Matched rule 12" if source == "RULE" else "",
                "AlternativeKey": alternative,
                "control_status": "ko" if macro == "Missing" else "ok",
                "_source_row": position + 2,
            }
        )
    return pd.DataFrame.from_records(records)


def _context(df: pd.DataFrame | None = None, **overrides) -> EntriesToolContext:
    values = {
        "df": _entries() if df is None else df,
        "run_id": "RUN-Q3",
        "control_id": tools.CATEGORIZATION_CONTROL_ID,
        "control_date": "2025-09-30",
    }
    return EntriesToolContext(**{**values, **overrides})


def _call(tool: str, context: EntriesToolContext | None = None, **params) -> str:
    return execute_tool(context or _context(), {"tool": tool, "params": params})


# --- trouver_ecriture -------------------------------------------------------


def test_an_entry_is_found_by_document_and_line_with_its_categorization():
    answer = _call("trouver_ecriture", identifiant="0004512345", ligne="12")

    assert "1 écriture trouvée" in answer
    assert "macro_category : Fees" in answer
    assert "submacro_category : Brokerage" in answer
    assert "categorization_source : RULE" in answer
    assert "rule_id : 12" in answer
    assert "Correspondance approchée" not in answer
    assert "exécution RUN-Q3" in answer and "5 écritures" in answer


def test_an_entry_is_found_by_its_od_key():
    assert "macro_category : Valuation" in _call("trouver_ecriture", identifiant="999|4")


@pytest.mark.parametrize(("identifier", "line"), [("4512345", "12"), (4512345, 12), ("4512345.0", "12.0"), ("4512345|12", None)])
def test_leading_zeroes_and_excel_suffixes_do_not_hide_an_entry(identifier, line):
    params = {"identifiant": identifier} if line is None else {"identifiant": identifier, "ligne": line}

    answer = _call("trouver_ecriture", **params)

    assert "1 écriture trouvée" in answer
    assert "Correspondance approchée" in answer
    assert "Key : 0004512345|12" in answer


def test_a_missing_entry_says_where_the_search_ran_instead_of_a_bare_no():
    answer = _call("trouver_ecriture", identifiant="123456", ligne="9")

    assert "Aucune écriture trouvée pour « 123456, ligne 9 »" in answer
    assert "Document_Nb" in answer
    assert "exécution RUN-Q3" in answer and "5 écritures" in answer and "2025-09-30" in answer
    assert "périmètre FDI" in answer


def test_a_document_with_several_lines_asks_for_the_line():
    df = pd.concat([_entries(), _entries().iloc[[0]].assign(Key="0004512345|13", Writing_Ledger_Row_Nb="13")], ignore_index=True)
    more = pd.concat([df, *[df.iloc[[0]].assign(Key=f"0004512345|{n}", Writing_Ledger_Row_Nb=str(n)) for n in (14, 15)]], ignore_index=True)

    answer = _call("trouver_ecriture", _context(more), identifiant="0004512345")

    assert "4 écritures trouvées" in answer
    assert "précise le paramètre « ligne »" in answer


def test_operator_identity_never_reaches_the_model():
    context = _context()
    answers = [
        _call("trouver_ecriture", context, identifiant="999|4"),
        _call("expliquer_enrichissement", context, identifiant="999|4"),
        _call("filtrer", context),
        _call("decrire", context),
        tools.tools_description(context),
    ]

    for answer in answers:
        assert OPERATOR not in answer
        assert "jope" not in answer
        assert "Operator_Name" not in answer
        assert "_source_row" not in answer
    for column in ("Operator_Name", "Operator_ID", "Validator_ID", "_source_row"):
        assert "non autorisée" in _call("filtrer", context, columns=[column])
        assert "non autorisée" in _call("compter", context, group_by=column)
        assert "non autorisée" in _call("filtrer", context, filters={column: "x"})


# --- expliquer_enrichissement ----------------------------------------------


def test_enrichment_of_an_entry_names_each_reference_table_and_flags_missing_values():
    answer = _call("expliquer_enrichissement", identifiant="0004512346|1")

    assert "Référentiel mapping_bu_agr, clé BU3_BU5 = Global Markets" in answer
    assert "BU3_BU5_ShortName : Missing  ← aucune correspondance" in answer
    assert "Référentiel mapping_user_department, clé Operator_ID (non affiché)" in answer
    assert "Department : FDI" in answer
    assert "Section_T_NT = T → respectée" in answer
    assert "Department = FDI → dans le périmètre" in answer
    assert "ne conserve pas la ligne du référentiel" in answer


def test_scope_conditions_report_the_failing_one():
    df = _entries()
    df.loc[0, ["Section_T_NT", "Department"]] = ["NT", "ALM"]

    answer = _call("expliquer_enrichissement", _context(df), identifiant="0004512345|12")

    assert "Section_T_NT = NT → NON respectée" in answer
    assert "Department = ALM → hors périmètre" in answer


def test_enrichment_without_identifier_counts_missing_values_per_column():
    answer = _call("expliquer_enrichissement")

    assert "BU3_BU5_ShortName (référentiel mapping_bu_agr, clé BU3_BU5) : 1 Missing (20.0 %), 0 vides, sur 5" in answer
    assert "Section_T_NT (référentiel perimeters, excluded_sections, mapping_section_exception, clé Section) : 0 Missing" in answer


def test_the_tools_read_the_real_output_of_the_od_enrichment():
    """Garde-fou : la table de provenance et les noms de colonnes suivent la transformation ``od_data_generation.build``."""
    from app.main_pipeline_control.step2_data_transformation.transform import od_data_generation

    entries = pd.DataFrame(
        {
            "Entity": ["NX000", "NX000"],
            "Activity": ["XXA12", "XXB07"],
            "Accounting_Application": ["SAP", "SAP"],
            "Management_Application": ["MGT", "MGT"],
            "PCI": ["601000", "702000"],
            "Base_Ccy": ["USD", "EUR"],
            "Operator_ID": ["JOPE", "inconnu"],
            "Validator_ID": ["vali", "vali"],
            "Document_Nb": ["0004512345", "0004512346"],
            "Writing_Ledger_Row_Nb": ["12", "1"],
            "Normative_Code": ["FRE", "FRE"],
            "Net_Amount_Base_Ccy": ["1500000,50", "-4000000"],
            "PCI_Description": ["Fees", "Autres"],
        }
    )
    sources = {
        "entries_od": entries,
        "accounts": pd.DataFrame({"Code": ["601000", "702000"], "Accounts type": ["STANDARD", "STANDARD"]}),
        "accounting_entities": pd.DataFrame({"Code": ["NX000"], "Description": ["Entité A"], "Short label": ["EA"], "Area": ["EMEA"]}),
        "perimeters": pd.DataFrame(
            {
                "Section": ["A12", "B07"],
                "Sub-section": ["A12", "B07"],
                "Service": ["CMF", "CMF"],
                "Accounting entity": ["NX000", "NX000"],
                "Business unit 3": ["Global Markets", "Autre BU"],
                "Bu 5 - domain": ["Rates", "Fx"],
            }
        ),
        "excluded_sections": pd.DataFrame({"Section": [], "Exclusion p/l": [], "Comment": []}),
        "fx_rates": pd.DataFrame({"Ccy": ["EUR", "USD"], "Rate front": [1.0, 0.9]}),
        "ematch_correction_details": pd.DataFrame({"OD_KEY": [], "STATUT_CORRECTION_LIBELLE": []}),
        "mapping_pci_exception": pd.DataFrame({"PCI": [], "Is_PCI_Excluded": [], "PCI_Classification": []}),
        "mapping_section_exception": pd.DataFrame({"Section": []}),
        "mapping_bu_agr": pd.DataFrame({"BU3_BU5_FullName": ["Rates"], "BU3_BU5_ShortName": ["RAT"]}),
        "mapping_app_passage": pd.DataFrame({"Accounting_Application": ["SAP"], "Writing_Output_Typology": ["W"], "Entry_Type": ["Manu."]}),
        "mapping_user_department": pd.DataFrame({"ID_Letter": ["jope"], "Operator_Name": [OPERATOR], "Department": ["FDI"]}),
        "mapping_app_description": pd.DataFrame({"Management_Application": ["MGT"], "Management_Application_Description": ["Appli"]}),
    }
    synthesis, _ = od_data_generation.build(sources, synthesis_entities=["NX000"])
    context = _context(synthesis.reset_index(drop=True), control_id=tools.OD_CONTROL_ID)

    found = _call("trouver_ecriture", context, identifiant="4512345", ligne="12")
    assert "Key : 0004512345|12" in found and "Amount BaseCcy M€ : 1.35" in found and "Department : FDI" in found
    unmatched = _call("expliquer_enrichissement", context, identifiant="0004512346|1")
    assert "Department : Missing  ← aucune correspondance" in unmatched
    assert "BU3_BU5_ShortName : Missing  ← aucune correspondance" in unmatched
    assert "PCI_Classification : PnL" in unmatched
    assert "Department = Missing → hors périmètre" in unmatched
    overview = _call("expliquer_enrichissement", context)
    assert "Department (référentiel mapping_user_department, clé Operator_ID (non affiché)) : 1 Missing (50.0 %)" in overview
    assert "net -2.65 M€, absolu 5.35 M€" in _call("agreger", context, group_by="Department")
    for answer in (found, unmatched, overview):
        assert OPERATOR not in answer and "jope" not in answer


# --- filtrer / compter / agreger / decrire ---------------------------------


def test_filter_lists_uncategorized_entries_by_decreasing_absolute_amount():
    answer = _call("filtrer", filters={"macro_category": {"op": "missing", "value": True}}, sort_by="montant", sort_desc=True)

    # -4,0 M€ pèse plus que +1,0 M€ : le tri porte sur la valeur absolue.
    assert answer.index("0004512346|1") < answer.index("888|3")
    assert "(2 lignes)" in answer
    assert "millions d'euros" in answer


def test_filter_operators_and_truncation():
    assert "(2 lignes)" in _call("filtrer", filters={"montant": {"op": "gte", "value": 1.5}})
    assert "(3 lignes)" in _call("filtrer", filters={"Entity": {"op": "in", "value": ["PA868", "nx278"]}})
    assert "(3 lignes)" in _call("filtrer", filters={"macro_category": {"op": "ne", "value": "missing"}})
    assert "(1 ligne)" in _call("filtrer", filters={"PCI": "601", "Entity": {"op": "eq", "value": "nx000"}})
    assert "tronqué : 2 lignes affichées sur 5" in _call("filtrer", limit=2)


@pytest.mark.parametrize(
    "params",
    [
        {"filters": {"Inconnue": "x"}},
        {"filters": {"montant": {"op": "gt", "value": "beaucoup"}}},
        {"filters": {"Entity": {"op": "entre", "value": 1}}},
        {"filters": {"Entity": {"op": "missing", "value": "oui"}}},
        {"filters": ["Entity"]},
        {"limit": 0},
        {"columns": []},
    ],
)
def test_invalid_filter_calls_return_an_explicit_error(params):
    assert _call("filtrer", **params).startswith("Erreur lors de l'exécution de l'outil 'filtrer'")


def test_a_column_given_with_the_wrong_case_is_resolved_and_said():
    # Avant le lot 1, la casse fausse était refusée avec un indice ; la colonne est désormais résolue et signalée.
    answer = _call("compter", group_by="entity")

    assert "Comptage par Entity" in answer
    assert "« entity » interprétée comme « Entity »" in answer


def test_count_by_group_reconciles_with_the_total():
    answer = _call("compter", group_by="categorization_source")

    assert "RULE : 1" in answer and "NONE : 1" in answer
    assert "Total : 5" in answer
    assert _call("compter", filters={"Entity": "NX000"}).startswith("Nombre d'écritures : 2")


def test_aggregate_gives_counts_and_amounts_whose_shares_add_up():
    answer = _call("agreger", group_by="macro_category")

    assert "Missing : 2 écritures (40.0 %), net -3.00 M€, absolu 5.00 M€ (50.0 % du montant absolu)" in answer
    assert "Valuation : 1 écritures (20.0 %), net 3.00 M€, absolu 3.00 M€ (30.0 % du montant absolu)" in answer
    assert "Fees : 2 écritures (40.0 %), net 2.00 M€, absolu 2.00 M€ (20.0 % du montant absolu)" in answer
    assert "Total : 5 écritures, net 2.00 M€, absolu 10.00 M€" in answer
    assert answer.index("Missing :") < answer.index("Valuation :") < answer.index("Fees :")
    by_count = _call("agreger", group_by="macro_category", sort="nombre")
    assert by_count.index("Fees :") < by_count.index("Missing :") < by_count.index("Valuation :")


def test_amounts_fall_back_to_the_base_currency_with_a_warning():
    answer = _call("agreger", _context(_entries().drop(columns=["Amount BaseCcy M€"])), group_by="Entity")

    assert "NON convertie" in answer
    assert "absolu 5 500 000.00 devise de base" in answer


def test_aggregate_without_any_amount_column_counts_only():
    df = _entries().drop(columns=["Amount BaseCcy M€", "Net_Amount_Base_Ccy"])

    answer = _call("agreger", _context(df), group_by="Entity")

    assert "NX000 : 2 écritures (40.0 %)" in answer
    assert "répartition en nombre uniquement" in answer


def test_describe_lists_exposed_columns():
    answer = _call("decrire")

    assert "macro_category (" in answer and "3 valeurs distinctes, 2 vides ou Missing" in answer
    assert "5 écritures" in answer


# --- couverture -------------------------------------------------------------


def test_coverage_in_count_and_amount_with_the_effort_needed_on_the_remainder():
    answer = _call("couverture")

    assert "Macro et sous-macro attribuées : 2 (40.0 % du nombre), 4.50 M€ en montant absolu (45.0 % du montant)" in answer
    assert "Macro attribuée, sous-macro manquante : 1 (20.0 % du nombre), 0.50 M€ en montant absolu (5.0 % du montant)" in answer
    assert "Non catégorisées (macro manquante) : 2 (40.0 % du nombre), 5.00 M€ en montant absolu (50.0 % du montant)" in answer
    assert "AI_UNRESOLVED : 1 (20.0 % du nombre), 4.00 M€ (40.0 % du montant)" in answer
    assert "Reste à catégoriser : 2 écritures pour 5.00 M€. Par montant décroissant, traiter 1 écriture couvre 80.0 % de ce reste" in answer
    assert "(seuil demandé : 80 %)." in answer
    assert "Couvert ne veut pas dire juste" in answer
    assert "traiter 2 écritures couvre 100.0 %" in _call("couverture", seuil_pct=90)


def test_coverage_is_refused_on_a_run_without_categorization():
    df = _entries().drop(columns=["macro_category", "submacro_category"])

    answer = _call("couverture", _context(df, control_id=tools.OD_CONTROL_ID))

    assert "ne porte pas de catégorisation" in answer
    assert "Erreur" in _call("couverture", seuil_pct=0)


# --- suivi_validation -------------------------------------------------------


def _validation(by_actor):
    return lambda: {
        "available": True,
        "total": 5,
        "counts": {"new": 2, "to_follow": 1, "accepted": 2, "rejected": 0},
        "modified_rate": 0.5,
        "analysis": {"status": "cloturee", "closed_at": "2025-10-12T09:00:00+00:00"},
        "by_actor": by_actor,
    }


def test_validation_follow_up_for_a_manager():
    answer = _call("suivi_validation", _context(validation=_validation([{"name": "Alice Martin", "count": 2}])))

    assert "5 écritures évaluables" in answer
    assert "À traiter : 2 (40.0 %)" in answer
    assert "Validées : 2 (40.0 %)" in answer
    assert "catégorie a été modifiée : 50.0 %" in answer
    assert "Analyse : clôturée le 2025-10-12T09:00:00+00:00." in answer
    assert "Alice Martin : 2" in answer


def test_validation_follow_up_hides_the_breakdown_from_a_controller():
    answer = _call("suivi_validation", _context(validation=_validation(None)))

    assert "réservé aux profils manager et administrateur" in answer
    assert "Alice" not in answer


def test_validation_follow_up_unavailable_cases():
    unavailable = _context(validation=lambda: {"available": False, "reason": "traces de contrôle absentes"})

    assert "indisponible pour cette exécution : traces de contrôle absentes" in _call("suivi_validation", unavailable)
    assert "n'existe que pour une exécution de manual_entries_categorization" in _call("suivi_validation", _context())
    od_run = _context(control_id=tools.OD_CONTROL_ID, validation=_validation(None))
    assert "n'existe que pour" in _call("suivi_validation", od_run)


# --- comparer_trimestres ----------------------------------------------------


def _previous_quarter() -> pd.DataFrame:
    previous = _entries().iloc[:4].copy()
    # La clé stable 601000|STANDARD|A12|EUR change de sous-macro ; 702000|... était catégorisée au trimestre précédent.
    previous.loc[0, "submacro_category"] = "Clearing"
    previous.loc[1, ["macro_category", "submacro_category", "categorization_source"]] = ["Funding", "Repo", "RULE"]
    return previous


def test_two_quarters_are_compared_on_aggregates_and_stable_keys():
    asked = []

    def comparison(reference):
        asked.append(dict(reference))
        return {"run_id": "RUN-Q2", "control_date": "2025-06-30"}, _previous_quarter()

    answer = _call("comparer_trimestres", _context(comparison=comparison), periode="2025-06")

    assert asked == [{"periode": "2025-06"}]
    assert "A = 2025-09-30 (exécution RUN-Q3) ; B = 2025-06-30 (exécution RUN-Q2)" in answer
    assert "Volume : A = 5 écritures, B = 4 écritures (écart +1)." in answer
    assert "Montant absolu : A = 10.00 M€, B = 7.00 M€ (écart 3.00)." in answer
    assert "Missing : A = 2 (40.0 %), B = 1 (25.0 %), écart +1" in answer
    assert "RULE : A = 1 (20.0 %), B = 2 (50.0 %), écart -1" in answer
    assert "3 en A, 3 en B, 2 communes, dont 1 avec une catégorie différente" in answer
    assert "601000|STANDARD|A12|EUR : A = Fees / Brokerage ; B = Fees / Clearing" in answer
    assert "même période" not in answer


def test_comparison_defaults_to_the_previous_period_and_warns_on_the_same_period():
    asked = []

    def comparison(reference):
        asked.append(dict(reference))
        return {"run_id": "RUN-BIS", "control_date": "2025-09-30"}, _previous_quarter()

    answer = _call("comparer_trimestres", _context(comparison=comparison))

    assert asked == [{}]
    assert "les deux exécutions portent la même période" in answer


def test_comparison_errors_are_reported_without_a_result():
    def refused(reference):
        raise ToolInputError("Aucune exécution réussie pour la période 2024-12.")

    assert "Aucune exécution réussie pour la période 2024-12." in _call(
        "comparer_trimestres", _context(comparison=refused), periode="2024-12"
    )
    both = _call("comparer_trimestres", _context(comparison=refused), periode="2025-06", run_id="RUN-Q2")
    assert "soit « periode », soit « run_id »" in both
    assert "n'est pas disponible" in _call("comparer_trimestres")


def test_amounts_in_different_units_are_not_compared():
    def comparison(reference):
        return {"run_id": "RUN-Q2", "control_date": "2025-06-30"}, _previous_quarter().drop(columns=["Amount BaseCcy M€"])

    answer = _call("comparer_trimestres", _context(comparison=comparison))

    assert "Montants non comparés" in answer
    assert "Montant absolu : A" not in answer


# --- expliquer_regle --------------------------------------------------------


def _rules() -> tuple[dict, ...]:
    """Règles produites par le vrai compilateur de mapping : le rendu suit le format réellement stocké dans un run."""
    from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import compile_mapping

    mapping = pd.DataFrame(
        {
            "_source_row": [12, 15, 20, 31, 40],
            "Formula_Macro_Category": [
                "if([PCI]='601000' and [Section]='A12','Fees',[Macro_Category])",
                "if([Entity]='NX000' or [Entity]='PA868','Valuation',[Macro_Category])",
                "if(contains([PCI_Description],'swap'),'Funding',[Macro_Category])",
                None,
                f"if([Operator_Name]='{OPERATOR}','Perso',[Macro_Category])",
            ],
            "Formula_Submacro_Category": [
                "if([PCI]='601000' and [Section]='A12','Brokerage',[Submacro_Category])",
                None,
                "if(contains([PCI_Description],'swap'),'Swap ' & [Section],[Submacro_Category])",
                "if([Macro_Category]='Fees' and in([Base_Ccy],'USD,GBP',','),'FX fees',[Submacro_Category])",
                None,
            ],
        }
    )
    return tuple(compile_mapping(mapping)["rules"])


def _with_rules(df: pd.DataFrame | None = None, **overrides) -> EntriesToolContext:
    return _context(df, rules=_rules(), rules_source="mapping", **overrides)


def test_the_rule_of_an_entry_is_explained_with_its_conditions_and_the_values_it_read():
    answer = _call("expliquer_regle", _with_rules(), identifiant="4512345", ligne="12")

    assert "Écriture 0004512345|12" in answer
    assert "Règle 12 — ligne 12 de la feuille de mapping" in answer and "passe 1 : attribue la macro et la sous-macro" in answer
    assert "1. [PCI] = '601000'" in answer and "2. [Section] = 'A12'" in answer
    assert "Macro attribuée : Fees" in answer and "Sous-macro attribuée : Brokerage" in answer
    assert "Valeurs de l'écriture lues par la règle : PCI = 601000 ; Section = A12" in answer
    assert "rule_id désigne la dernière règle qui a contribué" in answer


def test_finding_an_entry_already_gives_its_rule():
    answer = _call("trouver_ecriture", _with_rules(), identifiant="0004512345|12")

    assert "Règle de catégorisation :" in answer
    assert "1. [PCI] = '601000'" in answer and "Macro attribuée : Fees" in answer


def test_an_entry_without_rule_says_which_step_categorized_it():
    q1 = _call("expliquer_regle", _with_rules(), identifiant="777|2")
    unresolved = _call("expliquer_regle", _with_rules(), identifiant="0004512346|1")

    assert "Aucune règle n'est enregistrée pour cette écriture (rule_id vide) : source de catégorisation = Q1" in q1
    assert "historique du trimestre précédent" in q1
    assert "Ni les règles, ni l'historique, ni l'IA n'ont abouti" in unresolved
    assert "Aucune écriture trouvée" in _call("expliquer_regle", _with_rules(), identifiant="424242")


def test_each_kind_of_rule_is_rendered_as_a_readable_formula():
    context = _with_rules()

    macro_only = _call("expliquer_regle", context, regle=15)
    assert "passe 2 : attribue la macro seule" in macro_only
    assert "1. [Entity] = 'NX000' or [Entity] = 'PA868'" in macro_only
    assert "Macro attribuée : Valuation" in macro_only and "Sous-macro attribuée" not in macro_only
    dynamic = _call("expliquer_regle", context, regle="20")
    assert "1. contains([PCI_Description], 'swap')" in dynamic
    assert "Sous-macro attribuée : formule : 'Swap ' & [Section]" in dynamic
    completion = _call("expliquer_regle", context, regle=31.0)
    assert "complète la sous-macro seule" in completion
    assert "1. [Macro_Category] = 'Fees'" in completion and "2. [Base_Ccy] in ('USD', 'GBP')" in completion
    assert "Sous-macro attribuée : FX fees" in completion and "Macro attribuée" not in completion


def test_parentheses_follow_operator_precedence():
    from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import parse_expression

    for formula in (
        "([A] = 'x' or [B] = 'y') and [C] <> 'z'",
        "[A] = 'x' or [B] = 'y' and [C] <> 'z'",
        "not ([A] = 'x' and isempty([B]))",
        "left([A], 3) & '-' & [B] = 'abc-1'",
        "[A] - ([B] - [C]) > 0",
        "[A] in ('x', 'it''s')",
    ):
        rendered = tools._render_expression(parse_expression(formula))
        # Le rendu se relit avec le même analyseur et donne le même arbre : il ne change pas le sens de la règle.
        assert _shape(parse_expression(rendered)) == _shape(parse_expression(formula)), rendered
    assert (
        tools._render_expression(parse_expression("([A] = 'x' or [B] = 'y') and [C] <> 'z'")) == "([A] = 'x' or [B] = 'y') and [C] <> 'z'"
    )


def _shape(node):
    """Arbre sans les positions de caractères, seules différences attendues entre deux écritures d'une même formule."""
    if isinstance(node, dict):
        return {key: _shape(value) for key, value in node.items() if key != "position"}
    return [_shape(item) for item in node] if isinstance(node, list) else node


def test_a_rule_reports_how_many_entries_it_classified():
    df = _entries()
    df["rule_id"] = pd.array([12, None, None, None, 12], dtype=pd.Int64Dtype())

    answer = _call("expliquer_regle", _with_rules(df), regle=12)

    assert "Usage dans cette exécution : 2 écritures sur 5 portent cette règle, pour 4.50 M€ en montant absolu." in answer
    assert "0 écriture sur 5 porte cette règle." in _call("expliquer_regle", _with_rules(df), regle=15)


def test_rules_that_fired_are_listed_by_decreasing_count():
    df = _entries()
    df["rule_id"] = ["20", "12.0", "", "12", None]

    answer = _call("expliquer_regle", _with_rules(df))

    assert "3 écritures sur 5 portent une règle ; 2 règles différentes ont classé au moins une écriture." in answer
    assert "L'exécution a appliqué 5 règles ; 3 n'ont classé aucune écriture." in answer
    assert "Règle 12 : 2 écritures → macro Fees, sous-macro Brokerage" in answer
    assert "Règle 20 : 1 écriture → macro Funding, sous-macro formule : 'Swap ' & [Section]" in answer
    assert answer.index("Règle 12 :") < answer.index("Règle 20 :")


def test_the_rule_is_found_on_the_real_output_of_the_categorization():
    """Garde-fou : ``rule_id`` tel que l'écrit ``apply_rules`` (entier nullable) se relie aux règles compilées."""
    from app.main_pipeline_control.step2_data_transformation.transform import manual_entries_categorization

    computed = ["macro_category", "submacro_category", "categorization_source", "rule_id", "categorization_rationale", "control_status"]
    synthesis = _entries().drop(columns=[*computed, "_source_row"]).assign(Macro_Category="Missing", Submacro_Category="Missing")
    synthesis["PCI_Description"] = ["frais", "a SWAP leg", "frais", "frais", "frais"]
    rules = [rule for rule in _rules() if rule["rule_id"] != 40]
    result, _ = manual_entries_categorization.apply_rules({"synthese_od": synthesis}, categorization_rules=rules, enable_ai_fallback=False)
    context = _context(result.reset_index(drop=True), rules=tuple(rules), rules_source="mapping")

    swap = _call("expliquer_regle", context, identifiant="0004512346|1")
    assert "submacro_category : Swap B07" in swap
    assert "Règle 20 — ligne 20 de la feuille de mapping" in swap
    assert "1. contains([PCI_Description], 'swap')" in swap
    assert "Valeurs de l'écriture lues par la règle : PCI_Description = a SWAP leg" in swap
    unmatched = _call("expliquer_regle", context, identifiant="999|4")
    assert "rule_id vide" in unmatched and "Aucune règle ne correspond à cette écriture" in unmatched
    overview = _call("expliquer_regle", context)
    assert "Règle 12 : 2 écritures → macro Fees, sous-macro Brokerage" in overview
    assert "Règle 15 : 1 écriture → macro Valuation" in overview and "Règle 15 : 1 écriture → macro Valuation," not in overview


def test_a_condition_on_operator_identity_is_masked():
    answer = _call("expliquer_regle", _with_rules(), regle=40)

    assert "(condition sur l'identité d'un opérateur : masquée)" in answer
    assert OPERATOR not in answer and "Operator_Name" not in answer
    assert "Macro attribuée : Perso" in answer


def test_a_run_without_captured_rules_says_so_instead_of_inventing_conditions():
    without = _context()

    by_entry = _call("expliquer_regle", without, identifiant="0004512345|12")
    assert "Règle appliquée : n° 12." in by_entry
    assert "n'a pas conservé les règles" in by_entry and "Conditions" not in by_entry
    assert "n'a pas conservé les règles" in _call("expliquer_regle", without, regle=12)
    assert "n'a pas conservé les règles" in _call("expliquer_regle", without)
    assert "ne figure pas parmi les 5 règles appliquées" in _call("expliquer_regle", _with_rules(), regle=999)
    assert "regle attend un numéro" in _call("expliquer_regle", _with_rules(), regle="douze")
    assert "regle attend un numéro" in _call("expliquer_regle", _with_rules(), regle=True)
    od_run = _with_rules(control_id=tools.OD_CONTROL_ID)
    assert "ne concernent qu'une exécution de manual_entries_categorization" in _call("expliquer_regle", od_run, regle=12)


def test_malformed_rules_are_reported_without_failing_the_turn():
    broken = (
        {
            "rule_id": 12,
            "macro_category": "{expression_v1: pas du json}",
            "submacro_category": None,
            "conditions": [
                {"column": "PCI", "op": "regex", "value": "x"},
                "texte",
                {"expression_version": 1, "expression": {"type": "inconnu"}},
            ],
        },
        {"rule_id": "sans numéro"},
        "pas une règle",
    )

    answer = _call("expliquer_regle", _context(rules=broken, rules_source=None), regle=12)

    assert "origine non précisée par l'exécution" in answer
    assert answer.count("non affichable") == 4
    assert "Sous-macro attribuée : (aucune)" in answer


# --- protocole --------------------------------------------------------------


def test_unknown_tools_and_malformed_calls_are_answered_not_raised():
    assert _call("supprimer_ecriture").startswith("Outil inconnu : supprimer_ecriture")
    assert "params doit être un objet" in execute_tool(_context(), {"tool": "compter", "params": ["x"]})
    assert "identifiant requis" in _call("trouver_ecriture")
    assert "identifiant requis" in _call("trouver_ecriture", identifiant=True)


def test_an_unexpected_failure_does_not_leak_its_message(monkeypatch):
    def boom(context, params):
        raise RuntimeError("chemin /secret/untracked/runs")

    monkeypatch.setattr(tools, "_exec_count", boom)

    answer = _call("compter")

    assert "traitement impossible" in answer
    assert "secret" not in answer


def test_a_long_result_is_truncated(monkeypatch):
    monkeypatch.setattr(tools, "_MAX_RESULT_CHARS", 200)

    answer = _call("decrire")

    assert len(answer) < 300
    assert "résultat tronqué" in answer


def test_the_prompt_lists_the_run_and_its_exposed_columns():
    description = tools.tools_description(_context())

    assert "trouver_ecriture" in description and "comparer_trimestres" in description
    assert "RUN-Q3 (manual_entries_categorization, période 2025-09-30), 5 écritures" in description
    assert "macro_category" in description and "AlternativeKey" in description
    assert "<<<TOOL_CALL>>>" in description


# --- lot 1 : toutes les colonnes, même mal orthographiées --------------------


def _with_columns(**columns) -> pd.DataFrame:
    df = _entries()
    for name, values in columns.items():
        df[name.replace("__", " ")] = values
    return df


def test_a_misspelled_column_is_resolved_and_the_substitution_is_said():
    answer = _call("compter", filters={"macro_categroy": "Fees"})

    assert "Nombre d'écritures : 2" in answer
    assert "« macro_categroy » interprétée comme « macro_category »" in answer


def test_a_french_business_word_designates_its_column():
    answer = _call("compter", group_by="entité")

    assert "Comptage par Entity" in answer
    assert "« entité » interprétée comme « Entity »" in answer


def test_an_exact_column_name_wins_over_a_longer_close_name():
    df = _with_columns(Section__description=["desc"] * 5)

    answer = _call("compter", _context(df), group_by="Section")

    assert "Comptage par Section (" in answer
    assert "interprétée" not in answer


def test_an_ambiguous_column_is_never_guessed():
    df = _with_columns(Correction_Status_Label=["Done"] * 5, Correction_Category=["Fix"] * 5)

    answer = _call("compter", _context(df), filters={"correction": "x"})

    assert answer.startswith("Erreur")
    assert "Correction_Category" in answer and "Correction_Status_Label" in answer


def test_two_columns_differing_only_by_case_resolve_to_the_closest_spelling():
    df = _with_columns(Macro_Category=["Source"] * 5)

    answer = _call("compter", _context(df), filters={"macro_categroy": "Fees"})

    assert "Nombre d'écritures : 2" in answer
    assert "« macro_category »" in answer and "Macro_Category" in answer


def test_a_misspelled_operator_column_is_never_resolved():
    answer = _call("filtrer", filters={"Operatr_Name": "Jeanne"}, columns=["Operator_Nme"])

    assert answer.startswith("Erreur")
    assert OPERATOR not in answer


def test_find_column_lists_close_names_with_their_values():
    answer = _call("trouver_colonne", nom="Acounting_Applicaton")

    first = answer.splitlines()[1]
    assert "Accounting_Application" in first
    assert "SAP" in first
    assert OPERATOR not in answer


def test_find_column_says_operator_identity_is_not_available():
    answer = _call("trouver_colonne", nom="operator name")

    assert "identité" in answer
    assert OPERATOR not in answer and "jope" not in answer


def test_list_columns_groups_every_exposed_column_by_origin():
    answer = _call("lister_colonnes")

    for title in ("Identification et montants", "Enrichissement OD", "Catégorisation", "Contrôle"):
        assert title in answer
    assert "Activity" in answer and "BU3_BU5_ShortName" in answer and "AlternativeKey" in answer
    assert "Operator_Name" not in answer and "_source_row" not in answer
    assert "4 colonnes masquées" in answer  # Operator_ID, Operator_Name, Validator_ID, _source_row


def test_list_columns_can_be_narrowed_by_a_search():
    answer = _call("lister_colonnes", recherche="section")

    assert "Section" in answer and "Section_T_NT" in answer
    assert "Base_Ccy" not in answer


def test_an_entry_shows_every_exposed_column_never_the_operator():
    answer = _call("trouver_ecriture", identifiant="777|2")

    assert "Activity : XXA12" in answer
    assert "BU3_BU5_ShortName : GM" in answer
    assert "Account_Typology : STANDARD" in answer
    assert OPERATOR not in answer and "jope" not in answer and "vali" not in answer


# --- lot 3 : histoire d'une écriture ----------------------------------------


def _history_entries() -> pd.DataFrame:
    df = _entries()
    df["Macro_Category"] = ["Fees", "Missing", "Fees", "", "Valuation"]
    df["Submacro_Category"] = ["Custody", "Missing", "", "", "Other"]
    df["preexisting_macro_category"] = ["Fees", "Missing", "Fees", "Missing", "Valuation"]
    df["preexisting_submacro_category"] = ["Custody", "Missing", "Missing", "Missing", "Other"]
    df["rule_macro"] = ["Fees", "Missing", "Fees", "Missing", "Missing"]
    df["rule_sub_macro"] = ["Brokerage", "Missing", "Missing", "Missing", "Missing"]
    df["q1_macro"] = ["", "", "", "", ""]
    df["q1_sub_macro"] = ["", "", "Missing", "", ""]
    df["ai_solicited"] = [False, True, False, False, True]
    df["ai_macro"] = ["", "Missing", "", "", "Valuation"]
    df["ai_sub_macro"] = ["", "Missing", "", "", "MtM"]
    df["ai_outcome"] = ["", "rejected_below_threshold", "", "", "accepted"]
    df["macro_resolved_by"] = ["RULES_1", "NONE", "RULES_1", "NONE", "AI"]
    df["submacro_resolved_by"] = ["RULES_1", "NONE", "NONE", "NONE", "AI"]
    df["categorization_confidence"] = ["high", "low", "medium", "low", "low"]
    df["categorization_confidence_detail"] = ["Confidence high: rule.", "", "", "", "Confidence low: A verifier."]
    df["categorization_rationale"] = ["Matched rule 12", "", "", "", "Commentaire « MTM adj » : ajustement de valorisation."]
    df["categorization_review_required"] = [False, False, False, False, True]
    return df


_ACTIONS = {
    "available": True,
    "names_visible": False,
    "workflow_state": "validee",
    "evaluation": {
        "status": "accepted",
        "initial_macro": "Valuation",
        "initial_submacro": "MtM",
        "business_macro": "Valuation",
        "business_submacro": "Reserve",
        "comment_label": "book 1 vs book 2",
        "reason": "Réserve de valorisation, pas un MtM",
        "ticket_link": "https://jira/FDI-12",
        "datr_macro": None,
        "datr_submacro": None,
        "final_macro": "Valuation",
        "final_submacro": "Reserve",
        "final_comment": "Validé en comité",
        "validated_at": "2025-10-03T10:00:00",
        "effective_macro": "Valuation",
        "effective_submacro": "Reserve",
        "categories_modified": True,
    },
    "events": [
        {
            "kind": "proposition_ccc",
            "actor_profile": "ccc",
            "created_at": "2025-10-01T09:00:00",
            "detail": {"business_submacro": "Reserve"},
        },
        {"kind": "decision_ccc", "actor_profile": "datr", "created_at": "2025-10-03T10:00:00", "detail": {"reason": None}},
    ],
}


def _history(identifier: str, actions=None, **overrides) -> str:
    context = _context(_history_entries(), actions=actions, **overrides)
    return _call("historique_ecriture", context, identifiant=identifier)


def test_the_history_tells_the_story_from_source_to_final_value():
    answer = _history("999|4", lambda row: _ACTIONS)

    order = ["Fichier source", "Calcul du pipeline", "Résultat du pipeline", "Actions des utilisateurs", "Catégorie en vigueur"]
    positions = [answer.index(title) for title in order]
    assert positions == sorted(positions)
    assert "Valuation / Other" in answer  # valeur du fichier source
    assert "Arbitrage IA : sollicitée" in answer and "proposition retenue" in answer
    assert "ajustement de valorisation" in answer  # rationnel de l'IA
    assert "macro : arbitrage IA" in answer
    assert "revue humaine requise" in answer
    assert "Proposition CC&C : Valuation / Reserve" in answer and "Réserve de valorisation" in answer and "FDI-12" in answer
    assert "Valeur finale validée : Valuation / Reserve" in answer
    assert "proposition CC&C" in answer and "proposition CC&C validée" in answer  # chronologie
    assert "Catégorie en vigueur : Valuation / Reserve (modifiée par les utilisateurs)" in answer


def test_a_rule_categorization_names_its_rule_and_the_step_that_set_each_dimension():
    answer = _history("0004512345|12", lambda row: {"available": False, "reason": "aucune évaluation"})

    assert "Règles : Fees / Brokerage (règle 12)" in answer
    assert "macro : règle (passe 1)" in answer and "sous-macro : règle (passe 1)" in answer
    assert "Actions des utilisateurs : indisponibles (aucune évaluation)" in answer
    assert "Catégorie en vigueur : Fees / Brokerage (résultat du pipeline)" in answer


def test_names_of_reviewers_are_shown_only_when_visible():
    named = {**_ACTIONS, "names_visible": True, "evaluation": {**_ACTIONS["evaluation"], "author": "alice", "validated_by": "bob"}}
    hidden = {**_ACTIONS, "evaluation": {**_ACTIONS["evaluation"], "author": "alice", "validated_by": "bob"}}

    assert "alice" in _history("999|4", lambda row: named) and "bob" in _history("999|4", lambda row: named)
    answer = _history("999|4", lambda row: hidden)
    assert "alice" not in answer and "bob" not in answer
    assert OPERATOR not in answer


def test_history_without_action_provider_still_tells_the_pipeline_story():
    answer = _history("888|3")

    assert "Calcul du pipeline" in answer
    assert "Actions des utilisateurs : non disponibles pour cette exécution" in answer
    assert "Catégorie en vigueur : Missing / Missing" in answer


def test_history_of_an_od_run_is_refused():
    answer = _history("888|3", control_id=tools.OD_CONTROL_ID)

    assert "manual_entries_categorization" in answer


# --- lot 4 : classification à la demande, avec rationnel --------------------


class _Categorizer:
    """Remplace le service d'arbitrage : enregistre les appels et renvoie une proposition par ligne."""

    def __init__(self, proposals=None):
        self.calls = []
        self.proposals = proposals

    def __call__(self, rows, mode):
        self.calls.append((list(rows["Key"]), mode))
        if self.proposals is not None:
            return self.proposals[: len(rows)]

        def macro(row):
            return row["macro_category"] if mode == "submacro_only" else "Fees"

        return [
            {
                "macro": macro(row),
                "submacro": "Brokerage",
                "confidence": 0.82,
                "rationale": f"Commentaire de {row['Key']}.",
                "technical_failure": False,
            }
            for _, row in rows.iterrows()
        ]


def _propose(categorizer=None, **params) -> str:
    context = _context(_history_entries(), categorize=categorizer)
    return _call("proposer_categorie", context, **params)


def test_a_proposal_comes_with_its_rationale_and_verifiable_facts():
    categorizer = _Categorizer()

    answer = _propose(categorizer, identifiant="888|3")

    assert categorizer.calls == [(["888|3"], "full")]
    assert "Catégorie actuelle : Missing / Missing" in answer
    assert "Proposition : Fees / Brokerage (confiance 82 %)" in answer
    assert "Rationnel : Commentaire de 888|3." in answer
    assert "rien n'est enregistré" in answer


def test_several_entries_are_classified_in_one_call():
    categorizer = _Categorizer()

    answer = _propose(categorizer, identifiants=["888|3", "0004512346|1"])

    assert categorizer.calls == [(["888|3", "0004512346|1"], "full")]
    assert answer.count("Proposition : Fees / Brokerage") == 2


def test_submacro_mode_keeps_the_macro_and_skips_entries_without_one():
    categorizer = _Categorizer()

    answer = _propose(categorizer, identifiants=["777|2", "888|3"], mode="sous_macro")

    assert categorizer.calls == [(["777|2"], "submacro_only")]
    assert "Proposition : Fees / Brokerage" in answer
    assert "888|3 : pas de macro" in answer


def test_the_cap_is_explained_instead_of_silently_truncating(monkeypatch):
    monkeypatch.setattr(tools, "_MAX_PROPOSALS", 1)
    categorizer = _Categorizer()

    answer = _propose(categorizer, identifiants=["888|3", "0004512346|1"])

    assert categorizer.calls == []
    assert answer.startswith("Erreur") and "au plus 1" in answer


def test_unknown_or_ambiguous_entries_are_reported_and_the_others_classified():
    categorizer = _Categorizer()

    answer = _propose(categorizer, identifiants=["888|3", "inconnue|9"])

    assert categorizer.calls == [(["888|3"], "full")]
    assert "inconnue|9 : introuvable" in answer


def test_a_technical_failure_is_never_shown_as_a_category():
    failure = {
        "macro": "Missing",
        "submacro": "Missing",
        "confidence": 0.0,
        "rationale": "Technical AI arbitration failure.",
        "technical_failure": True,
    }

    answer = _propose(_Categorizer([failure]), identifiant="888|3")

    assert "échec technique" in answer and "Proposition :" not in answer


def test_an_incomplete_proposal_is_said():
    incomplete = {
        "macro": "Fees",
        "submacro": "Missing",
        "confidence": 0.4,
        "rationale": "Sous-macro incertaine.",
        "technical_failure": False,
    }

    answer = _propose(_Categorizer([incomplete]), identifiant="888|3")

    assert "proposition incomplète" in answer and "Sous-macro incertaine." in answer


def test_without_categorizer_the_tool_says_it_is_unavailable():
    assert "indisponible" in _propose(None, identifiant="888|3")


# --- lot 5 : explication SHAP d'une catégorisation ML -----------------------


def _explanation():
    from app.domain.categorization_ml_explain import Contribution, Explanation, Section

    terms = (("courtage", 0.6, True), ("garde", -0.2, False))
    main = Section(
        "Fees / Brokerage",
        "score brut du modèle",
        -1.0,
        1.9,
        (
            Contribution("PCI", "601000", 1.5, ()),
            Contribution("Accounting_Entry_Comment", "frais de courtage", 0.6, terms),
            Contribution("Section", "S1", -0.2, ()),
        ),
    )
    versus = Section("écart avec Fees / Custody", "écart de score brut", 0.1, 2.0, (Contribution("PCI", "601000", 1.9, ()),))
    return Explanation(
        "LightGBM",
        "suggested",
        ({"macro": "Fees", "submacro": "Brokerage", "score": 0.93}, {"macro": "Fees", "submacro": "Custody", "score": 0.05}),
        "uncalibrated_joint",
        ("Section",),
        (main, versus),
    )


def _ml_df() -> pd.DataFrame:
    df = _history_entries()
    df.loc[0, "categorization_source"] = "ML"
    return df


def _explain(provider, identifier="0004512345|12") -> str:
    return _call("expliquer_prediction_ml", _context(_ml_df(), explain_ml=provider), identifiant=identifier)


def test_an_ml_categorization_is_explained_by_the_weight_of_each_column():
    data = {
        "available": True,
        "model_id": "abc123def456",
        "run_model_id": "abc123def456",
        "imposed_macro": None,
        "explanation": _explanation(),
    }

    answer = _explain(lambda row: data)

    assert "modèle abc123def456 (LightGBM)" in answer
    assert "catégorisée par le modèle ML" in answer
    assert "1. Fees / Brokerage : score 0.93" in answer and "pas des probabilités" in answer
    lines = answer.splitlines()
    pci = next(line for line in lines if "PCI = 601000" in line and "+1.50" in line)
    comment = next(line for line in lines if "Accounting_Entry_Comment" in line)
    section = next(line for line in lines if "Section = S1" in line)
    assert lines.index(pci) < lines.index(comment) < lines.index(section)
    assert "« courtage » présent (+0.60)" in comment and "« garde » absent (-0.20)" in comment
    assert "écart avec Fees / Custody" in answer
    assert "valeur de base -1.00, total 1.90" in answer
    assert "Valeurs inconnues du modèle : Section" in answer
    assert "pas la cause comptable" in answer


def test_an_entry_not_decided_by_ml_is_explained_as_an_indication():
    data = {"available": True, "model_id": "abc", "run_model_id": None, "imposed_macro": None, "explanation": _explanation()}

    answer = _explain(lambda row: data, identifier="777|2")

    assert "pas été catégorisée par le modèle ML" in answer and "à titre indicatif" in answer


def test_an_imposed_macro_is_said():
    data = {"available": True, "model_id": "abc", "run_model_id": "abc", "imposed_macro": "Fees", "explanation": _explanation()}

    assert "macro Fees était déjà fixée" in _explain(lambda row: data)


def test_an_unavailable_explanation_gives_its_reason_and_no_invented_factor():
    answer = _explain(lambda row: {"available": False, "reason": "le modèle déployé n'est pas celui de l'exécution"})

    assert "n'est pas celui de l'exécution" in answer
    assert "PCI =" not in answer


def test_without_ml_provider_the_tool_says_no_model_is_deployed():
    assert "aucun modèle ML" in _explain(None)


# --- lot 7 : description des outils donnée au modèle ------------------------


def test_the_prompt_describes_every_tool_and_routes_business_questions():
    description = tools.tools_description(_context())

    for name in tools._TOOL_NAMES:
        assert f"**{name}**" in description, name
    assert "noms approchés" in description  # colonnes mal orthographiées
    assert "historique_ecriture" in description and "DATR" in description and "CC&C" in description
    assert "consulter_connaissances" in description and "de mémoire" in description
    assert f"au plus {tools._MAX_PROPOSALS}" in description and "rien n'est enregistré" in description
    assert "SHAP" in description and "pas la cause" in description
    assert "Cite la clé de l'écriture" in description


def test_every_tool_name_in_the_description_is_dispatched():
    for name in tools._TOOL_NAMES:
        assert not _call(name).startswith("Outil inconnu"), name
