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


def test_a_column_given_with_the_wrong_case_gets_a_hint():
    assert "colonne proche : Entity" in _call("compter", group_by="entity")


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
