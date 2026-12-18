"""Synthèse OD : le préfiltrage par liste d'entités est désactivé par défaut.

Retour métier : une entité absente de la liste avait été retirée de la Synthèse OD alors qu'elle devait y
figurer. Sans demande explicite, toutes les entités passent ; le filtre reste activable par le paramètre
``filter_synthesis_entities`` du contrôle (liste ``synthesis_entities``, ou la liste par défaut).
"""

import pandas as pd
import pytest

from app.core.issue_templates import render_issue
from app.main_pipeline_control.step2_data_transformation.transform import od_data_generation

LISTED, UNLISTED = "NX000", "ZZ123"


def _sources() -> dict[str, pd.DataFrame]:
    entries = pd.DataFrame(
        {
            "Entity": [LISTED, UNLISTED],
            "Activity": ["XXA12", "XXB07"],
            "Accounting_Application": ["SAP", "SAP"],
            "Management_Application": ["MGT", "MGT"],
            "PCI": ["601000", "702000"],
            "Base_Ccy": ["USD", "EUR"],
            "Operator_ID": ["jope", "jope"],
            "Validator_ID": ["vali", "vali"],
            "Document_Nb": ["0004512345", "0004512346"],
            "Writing_Ledger_Row_Nb": ["12", "1"],
            "Normative_Code": ["FRE", "FRE"],
            "Net_Amount_Base_Ccy": ["1500000,50", "-4000000"],
            "PCI_Description": ["Fees", "Autres"],
        }
    )
    return {
        "entries_od": entries,
        "accounts": pd.DataFrame({"Code": ["601000", "702000"], "Accounts type": ["STANDARD", "STANDARD"]}),
        "accounting_entities": pd.DataFrame(
            {"Code": [LISTED, UNLISTED], "Description": ["Entité A", "Entité Z"], "Short label": ["EA", "EZ"], "Area": ["EMEA", "EMEA"]}
        ),
        "perimeters": pd.DataFrame(
            {
                "Section": ["A12", "B07"],
                "Sub-section": ["A12", "B07"],
                "Service": ["CMF", "CMF"],
                "Accounting entity": [LISTED, UNLISTED],
                "Business unit 3": ["Global Markets", "Global Markets"],
                "Bu 5 - domain": ["Rates", "Rates"],
            }
        ),
        "excluded_sections": pd.DataFrame({"Section": [], "Exclusion p/l": [], "Comment": []}),
        "fx_rates": pd.DataFrame({"Ccy": ["EUR", "USD"], "Rate front": [1.0, 0.9]}),
        "ematch_correction_details": pd.DataFrame({"OD_KEY": [], "STATUT_CORRECTION_LIBELLE": []}),
        "mapping_pci_exception": pd.DataFrame({"PCI": [], "Is_PCI_Excluded": [], "PCI_Classification": []}),
        "mapping_section_exception": pd.DataFrame({"Section": []}),
        "mapping_bu_agr": pd.DataFrame({"BU3_BU5_FullName": ["Rates"], "BU3_BU5_ShortName": ["RAT"]}),
        "mapping_app_passage": pd.DataFrame({"Accounting_Application": ["SAP"], "Writing_Output_Typology": ["W"], "Entry_Type": ["Manu."]}),
        "mapping_user_department": pd.DataFrame({"ID_Letter": ["jope"], "Operator_Name": ["Jo Pe"], "Department": ["FDI"]}),
        "mapping_app_description": pd.DataFrame({"Management_Application": ["MGT"], "Management_Application_Description": ["Appli"]}),
    }


def _entities(synthesis: pd.DataFrame) -> set[str]:
    return set(synthesis["Entity"].astype(str))


def test_by_default_every_entity_reaches_the_synthesis():
    assert UNLISTED not in od_data_generation.DEFAULT_ENTITIES

    synthesis, stats = od_data_generation.build(_sources())

    assert _entities(synthesis) == {LISTED, UNLISTED}
    assert stats["synthesis_entity_filter"] is False


def test_a_list_alone_does_not_turn_the_filter_on():
    synthesis, _ = od_data_generation.build(_sources(), synthesis_entities=[LISTED])

    assert _entities(synthesis) == {LISTED, UNLISTED}


def test_the_filter_can_still_be_turned_on_with_the_default_list():
    synthesis, stats = od_data_generation.build(_sources(), filter_synthesis_entities=True)

    assert _entities(synthesis) == {LISTED}
    assert stats["synthesis_entity_filter"] is True


def test_the_filter_can_still_be_turned_on_with_a_given_list():
    synthesis, _ = od_data_generation.build(_sources(), filter_synthesis_entities=True, synthesis_entities=[UNLISTED])

    assert _entities(synthesis) == {UNLISTED}


def _empty_synthesis_message(sources: dict[str, pd.DataFrame], **params) -> str:
    with pytest.raises(od_data_generation.OdDataGenerationError) as caught:
        od_data_generation.build(sources, **params)
    (issue,) = caught.value.issues
    return render_issue(issue)


def test_an_empty_synthesis_names_the_entity_list_only_when_the_filter_is_on():
    automatic = _sources()
    automatic["mapping_app_passage"] = automatic["mapping_app_passage"].assign(Entry_Type="Auto.")
    assert "liste d'entités" not in _empty_synthesis_message(automatic)
    assert "liste d'entités" in _empty_synthesis_message(_sources(), filter_synthesis_entities=True, synthesis_entities=["XX999"])
