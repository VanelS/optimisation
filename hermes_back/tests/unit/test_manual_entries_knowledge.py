"""Base de connaissances du chatbot des écritures manuelles : lecture des fichiers et outil consulter_connaissances."""

import json

import pandas as pd
import pytest

from app.services.ai.manual_entries_chat_tools import CATEGORIZATION_CONTROL_ID, EntriesToolContext, execute_tool
from app.services.ai.manual_entries_knowledge import ACRONYMS_FILE, EVENT_GLOSSARY_FILE, KNOWLEDGE_FILE, load_knowledge

KNOWLEDGE = {
    "categories": {
        "Fees": {
            "description": "Commissions et frais facturés.",
            "notes": "Hors refacturation interne.",
            "submacro_categories": {
                "Brokerage": {"definition": "Frais de courtage payés aux brokers.", "scope_pnl_bs": "PnL"},
                "Custody": {"definition": "Droits de garde des titres.", "scope_pnl_bs": "PnL"},
            },
            "known_submacros_from_rules": ["Brokerage", "{dynamic: [Section]}"],
        },
        "Valuation": {
            "description": "Ajustements de valorisation.",
            "submacro_categories": {"MtM": {"definition": "Mark to market des positions."}},
        },
    }
}
GLOSSARY = {
    "source": {"file": "Code Events_Explanation (1).xlsx", "sheet": "Codes"},
    "events": {
        "RPRISA": {"label": "Reprise de provision sur actif", "row": 12},
        "ORDSOU": {"label": "Ordre de souscription", "row": 30},
    },
    "event_contexts": [{"opening_code": "ORDSOU", "amortization_code": "", "closing_code": "RPRISA", "sheet": "Bonds"}],
}
ACRONYMS = {
    "source": {"file": "Glossaire FDI.xlsx"},
    "acronyms": {"DATR": "Direction de l'analyse des transactions", "CC&C": "Contrôle comptable et catégorisation"},
}


@pytest.fixture
def directory(tmp_path):
    (tmp_path / KNOWLEDGE_FILE).write_text(json.dumps(KNOWLEDGE), encoding="utf-8")
    (tmp_path / EVENT_GLOSSARY_FILE).write_text(json.dumps(GLOSSARY), encoding="utf-8")
    (tmp_path / ACRONYMS_FILE).write_text(json.dumps(ACRONYMS), encoding="utf-8")
    return tmp_path


def _context(knowledge=None, **row) -> EntriesToolContext:
    df = pd.DataFrame([{"Key": "1|1", "Document_Nb": "1", "Writing_Ledger_Row_Nb": "1", "macro_category": "Fees", **row}])
    return EntriesToolContext(df=df, run_id="RUN", control_id=CATEGORIZATION_CONTROL_ID, knowledge=knowledge)


def _ask(context: EntriesToolContext, **params) -> str:
    return execute_tool(context, {"tool": "consulter_connaissances", "params": params})


def test_the_three_sources_are_read(directory):
    knowledge = load_knowledge(directory)

    assert [macro.name for macro in knowledge.macros] == ["Fees", "Valuation"]
    assert [sub.name for sub in knowledge.macro("fees").submacros] == ["Brokerage", "Custody"]  # le dynamique est écarté
    assert knowledge.event("rprisa").label == "Reprise de provision sur actif"
    assert "Code Events_Explanation (1).xlsx" in knowledge.event("RPRISA").source and "ligne 12" in knowledge.event("RPRISA").source
    assert set(knowledge.acronyms) == {"DATR", "CC&C"}
    assert knowledge.missing == ()


def test_a_missing_file_does_not_hide_the_others(directory):
    (directory / ACRONYMS_FILE).unlink()
    (directory / EVENT_GLOSSARY_FILE).write_text("{pas du json", encoding="utf-8")

    knowledge = load_knowledge(directory)

    assert knowledge.macros and not knowledge.events and not knowledge.acronyms
    assert set(knowledge.missing) == {ACRONYMS_FILE, EVENT_GLOSSARY_FILE}


def test_acronyms_can_live_in_the_knowledge_file(directory):
    (directory / ACRONYMS_FILE).unlink()
    (directory / KNOWLEDGE_FILE).write_text(json.dumps({**KNOWLEDGE, "acronyms": [{"acronym": "PCI", "definition": "Plan de comptes"}]}))

    knowledge = load_knowledge(directory)

    assert knowledge.acronyms["PCI"].definition == "Plan de comptes"
    assert knowledge.missing == ()


def test_an_event_code_is_explained_with_its_source_and_scenarios(directory):
    answer = _ask(_context(load_knowledge(directory)), theme="event_codes", recherche="RPRISA")

    assert "RPRISA : Reprise de provision sur actif" in answer
    assert "ligne 12" in answer
    assert "clôture" in answer and "ORDSOU" in answer
    assert "correspondances approchées" not in answer


def test_a_misspelled_event_code_is_found_but_flagged_as_approximate(directory):
    answer = _ask(_context(load_knowledge(directory)), theme="event codes", recherche="RPRISE")

    assert "RPRISA" in answer
    assert "correspondances approchées" in answer


def test_an_acronym_is_defined_from_the_list(directory):
    answer = _ask(_context(load_knowledge(directory)), theme="acronymes", recherche="datr")

    assert "DATR : Direction de l'analyse des transactions" in answer
    assert "Glossaire FDI.xlsx" in answer


def test_an_unknown_acronym_is_never_invented(directory):
    answer = _ask(_context(load_knowledge(directory)), theme="acronymes", recherche="XYZW")

    assert "n'est pas dans la liste" in answer and "de mémoire" in answer


def test_a_submacro_definition_is_found_by_name_or_by_its_words(directory):
    knowledge = load_knowledge(directory)

    by_name = _ask(_context(knowledge), theme="taxonomie", recherche="brokrage")
    by_words = _ask(_context(knowledge), theme="taxonomie", recherche="droits de garde")

    assert "Sous-macro Brokerage (macro Fees) : Frais de courtage payés aux brokers." in by_name
    assert "Custody" in by_words


def test_a_search_without_theme_looks_everywhere(directory):
    answer = _ask(_context(load_knowledge(directory)), recherche="DATR")

    assert "DATR" in answer
    assert "Taxonomie" not in answer  # rien trouvé dans la taxonomie : la section n'est pas affichée


def test_the_taxonomy_overview_lists_every_macro(directory):
    answer = _ask(_context(load_knowledge(directory)), theme="taxonomie")

    assert "2 macros" in answer and "Fees (2 sous-macros)" in answer and "Valuation" in answer


def test_without_acronym_list_the_tool_says_where_it_should_be(directory):
    (directory / ACRONYMS_FILE).unlink()

    answer = _ask(_context(load_knowledge(directory)), theme="acronymes", recherche="DATR")

    assert "acronyms.json" in answer and "de mémoire" in answer


def test_without_knowledge_the_tool_says_it_is_unavailable():
    assert "indisponible" in _ask(_context(None), theme="taxonomie")


def test_an_entry_shows_the_label_of_its_event_code(directory):
    context = _context(load_knowledge(directory), Accounting_Event_Code="ORDSOU")

    answer = execute_tool(context, {"tool": "trouver_ecriture", "params": {"identifiant": "1|1"}})

    assert "Event code ORDSOU : Ordre de souscription" in answer
