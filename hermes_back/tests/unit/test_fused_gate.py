"""Porte d'un run fusionné (ticket NXHMD75-3185) : arrêt après l'enrichissement et choix des étapes.

Le run s'arrête toujours après l'enrichissement : pour montrer les KO de cohérence s'il y en a, et dans tous les cas
pour que quelqu'un choisisse les étapes de la catégorisation. La reprise reçoit ce choix, le trace avec son auteur et
le fige dans les options du run. Sans choix, seule la passe 1 tourne.
"""

from pathlib import Path

import pytest
from fused_run_support import CLEAN_ENTRIES, history, launch, make_workspace, resume, steps

from app.core import repository
from app.main_pipeline_control.orchestrator import fused_gate, fused_run
from app.main_pipeline_control.step2_data_transformation.transform.categorization_steps import DEFAULT


@pytest.fixture
def clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Écritures sans anomalie de cohérence."""
    return make_workspace(tmp_path, monkeypatch, entries=CLEAN_ENTRIES)


@pytest.fixture
def with_ko(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Une écriture a un PCI manquant : un KO de cohérence."""
    return make_workspace(tmp_path, monkeypatch)


def _fusion(execution: dict) -> dict:
    return execution["transform_metrics"]["fusion"]


# ---- l'arrêt ----


def test_a_clean_fused_run_stops_for_the_choice(clean: dict[str, Path]):
    execution = launch(clean, choose=None)

    assert execution["status"] == repository.STATUS_HALTED
    gate = _fusion(execution)["gate"]
    assert (gate["reason"], gate["ko"]) == ("choice", 0)
    assert steps(clean, execution["run_id"])["categorization"] == "pending"
    assert "execution_manifest" not in execution["transform_metrics"]


def test_a_run_with_ko_stops_for_the_ko(with_ko: dict[str, Path]):
    execution = launch(with_ko, choose=None)

    assert execution["status"] == repository.STATUS_HALTED
    gate = _fusion(execution)["gate"]
    assert (gate["reason"], gate["ko"]) == ("ko", 1)


def test_the_gate_says_which_steps_can_be_chosen(clean: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(fused_gate.settings, "categorization_ml_enabled", False)
    monkeypatch.setattr(fused_gate.settings, "categorization_ml_mode", "off")
    available = _fusion(launch(clean, choose=None))["gate"]["available"]

    assert available["rules_pass1"] is True and available["rules_pass2"] is True and available["preexisting"] is True
    assert available["q1"] is True, "l'historique Q-1 a été déposé au lancement"
    assert available["ml"] is False


def test_without_the_q1_file_the_q1_step_cannot_be_chosen(clean: dict[str, Path]):
    execution = launch(clean, sources={"entries_od": "entries.csv"}, choose=None)

    assert _fusion(execution)["gate"]["available"]["q1"] is False


def test_the_entries_file_alone_takes_a_run_to_its_categorized_results(clean: dict[str, Path]):
    """Critère du ticket : un seul fichier déposé suffit, l'historique Q-1 étant facultatif."""
    halted = launch(clean, sources={"entries_od": "entries.csv"}, choose=None)
    assert halted["status"] == repository.STATUS_HALTED

    done = resume(clean, halted["run_id"], steps={"rules_pass1": True, "rules_pass2": True, "preexisting": True})

    assert done["status"] == repository.STATUS_SUCCEEDED
    assert done["n_rows"] and done["n_rows"] > 0
    summary = done["transform_metrics"]["campaign_summary"]
    assert summary["step_selection"]["q1"] is False
    assert summary["filters"]["final"] == done["n_rows"]


def test_q1_asked_without_its_file_is_refused_and_the_run_stays_halted(clean: dict[str, Path]):
    halted = launch(clean, sources={"entries_od": "entries.csv"}, choose=None)

    with pytest.raises(fused_run.FusedRunError, match="q1"):
        resume(clean, halted["run_id"], steps={"q1": True})

    assert repository.get_execution(clean["db"], halted["run_id"])["status"] == repository.STATUS_HALTED


def test_the_public_metrics_carry_the_gate(clean: dict[str, Path]):
    execution = launch(clean, choose=None)
    public = fused_run.public_metrics(execution["transform_metrics"])

    assert public["fusion"]["gate"]["reason"] == "choice"


# ---- la reprise ----


def test_a_resume_without_choice_runs_pass_one_only(clean: dict[str, Path]):
    halted = launch(clean, choose=None)
    done = resume(clean, halted["run_id"])

    assert done["status"] == repository.STATUS_SUCCEEDED
    chosen = _fusion(done)["steps"]
    assert chosen["selection"] == DEFAULT.as_dict()
    assert done["transform_metrics"]["execution_manifest"]["options"]["steps"] == DEFAULT.as_dict()
    assert done["transform_metrics"]["campaign_summary"]["step_selection"] == DEFAULT.as_dict()


def test_a_resume_records_the_choice_and_who_made_it(clean: dict[str, Path]):
    halted = launch(clean, choose=None)
    done = resume(clean, halted["run_id"], steps={"rules_pass2": True, "q1": True}, author_id="sub:u1", launched_by="Ada")

    chosen = _fusion(done)["steps"]
    assert chosen["selection"] == DEFAULT.as_dict() | {"rules_pass2": True, "q1": True}
    assert (chosen["by"], chosen["by_name"]) == ("sub:u1", "Ada") and chosen["at"]
    assert done["transform_metrics"]["campaign_summary"]["step_selection"]["q1"] is True


def test_pass_one_cannot_be_unchecked_at_the_resume(clean: dict[str, Path]):
    halted = launch(clean, choose=None)

    with pytest.raises(fused_run.FusedRunError, match="passe 1"):
        resume(clean, halted["run_id"], steps={"rules_pass1": False})
    assert repository.get_execution(clean["db"], halted["run_id"])["status"] == repository.STATUS_HALTED


def test_a_step_that_cannot_run_is_refused(clean: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(fused_gate.settings, "categorization_ml_enabled", False)
    monkeypatch.setattr(fused_gate.settings, "categorization_ml_mode", "off")
    halted = launch(clean, choose=None)

    with pytest.raises(fused_run.FusedRunError, match="ml"):
        resume(clean, halted["run_id"], steps={"ml": True})
    assert repository.get_execution(clean["db"], halted["run_id"])["status"] == repository.STATUS_HALTED


def test_a_clean_run_has_a_choice_but_no_acceptance(clean: dict[str, Path]):
    halted = launch(clean, choose=None)
    done = resume(clean, halted["run_id"])

    assert "accepted" not in _fusion(done)
    actions = [action for action, _result in history(clean, done["run_id"])]
    assert "categorization_steps_chosen" in actions and "enrichment_gaps_accepted" not in actions


def test_a_run_resumed_despite_its_ko_keeps_both_traces(with_ko: dict[str, Path]):
    halted = launch(with_ko, choose=None)
    done = resume(with_ko, halted["run_id"], steps={"rules_pass2": True})

    fusion = _fusion(done)
    assert fusion["accepted"]["ko"] == 1 and fusion["accepted"]["by"] == "sub:u1"
    assert fusion["steps"]["selection"]["rules_pass2"] is True
    actions = [action for action, _result in history(with_ko, done["run_id"])]
    assert "categorization_steps_chosen" in actions and "enrichment_gaps_accepted" in actions


def test_an_unchecked_q1_does_not_give_its_history_to_the_categorization(clean: dict[str, Path]):
    without = resume(clean, launch(clean, choose=None)["run_id"], steps={})
    with_q1 = resume(clean, launch(clean, choose=None)["run_id"], steps={"q1": True})

    assert "synthese_od_q1" not in without["transform_metrics"]["execution_manifest"]["inputs"]
    assert "synthese_od_q1" in with_q1["transform_metrics"]["execution_manifest"]["inputs"]


def test_a_run_is_resumed_only_once(clean: dict[str, Path]):
    halted = launch(clean, choose=None)
    resume(clean, halted["run_id"])

    with pytest.raises(fused_run.FusedRunError):
        resume(clean, halted["run_id"])


# ---- le module de la porte ----


def test_the_gate_names_its_reason():
    assert fused_gate.reason({"status_counts": {"ko": 0, "ok": 3}}) == "choice"
    assert fused_gate.reason({"status_counts": {"ko": 2}}) == "ko"
    assert fused_gate.reason({}) == "choice"


def test_a_selection_is_checked_against_what_the_gate_allows():
    gate = {"available": DEFAULT.as_dict() | {"rules_pass2": True}}

    assert fused_gate.selection(gate, None) == DEFAULT
    assert fused_gate.selection(gate, {"rules_pass2": True}).rules_pass2 is True
    with pytest.raises(fused_run.FusedRunError, match="q1"):
        fused_gate.selection(gate, {"q1": True})


# ---- la page d'audit lit ce que la reprise a écrit ----


def test_the_audit_route_serves_a_run_with_chosen_steps(clean: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """Le résumé de campagne est validé par un modèle strict : il doit connaître les étapes choisies et les filtres."""
    from types import SimpleNamespace

    from app.api import executions
    from app.api.schemas import ExecutionAudit

    done = resume(clean, launch(clean, choose=None)["run_id"], steps={"rules_pass2": True, "q1": True})
    monkeypatch.setattr(executions, "ensure_in_scope", lambda *args, **kwargs: None)
    ctx = SimpleNamespace(db_path=clean["db"], controls_root=clean["controls"], untracked_dir=clean["untracked"])

    audit = ExecutionAudit(**executions.get_audit(done["run_id"], ctx, scope=None)).model_dump()

    summary = audit["campaign_summary"]
    assert summary["step_selection"]["q1"] is True and summary["step_selection"]["ai"] is False
    assert [step["key"] for step in summary["filters"]["filters"]] == ["not_fdi", "blank_key"]
    pass2 = next(step for step in summary["steps"] if step["id"] == "rules_pass2")
    assert pass2["details"]["selected"] is True and "proposed" in pass2["details"]


# ---- un contrôle « à vérifier » dont la colonne sert à une règle de catégorisation redevient bloquant ----

CHECKS = [
    {"key": "operator_name_missing", "columns": ["Operator_Name"], "status": "pending", "n_rows": 4},
    {"key": "validator_name_missing", "columns": ["Validator_Name"], "status": "pending", "n_rows": 0},
    {"key": "four_eyes", "columns": ["Operator_ID", "Validator_ID"], "status": "pending", "n_rows": 2},
    {"key": "pci_missing", "columns": ["PCI_Classification"], "status": "ko", "n_rows": 0},
]


def _result(checks: list[dict]) -> dict:
    return {"status_counts": {"ok": 10, "pending": 6}, "transform_metrics": {"coherence_checks": checks}}


def _rule(conditions) -> dict:
    return {"rule_id": 1, "macro_category": "M", "submacro_category": "S", "conditions": conditions}


def test_a_check_to_review_stays_so_when_no_rule_reads_its_column():
    gate = fused_gate.gate(_result(CHECKS), (), {"categorization_rules": [_rule([{"column": "Journal", "op": "eq", "value": "A"}])]})

    assert (gate["reason"], gate["escalated"]) == ("choice", [])


def test_a_check_to_review_blocks_when_a_rule_reads_its_column():
    rules = [_rule([{"column": "Operator_Name", "op": "eq", "value": "Jo Pe"}])]
    gate = fused_gate.gate(_result(CHECKS), (), {"categorization_rules": rules})

    assert gate["escalated"] == ["operator_name_missing"]
    assert gate["reason"] == "ko" and gate["ko"] == 0


def test_a_column_read_inside_an_expression_counts_too():
    expression = {
        "expression_version": 1,
        "expression": {
            "type": "binary",
            "position": 0,
            "op": "=",
            "left": {"type": "call", "position": 0, "name": "upper", "args": [{"type": "column", "position": 0, "value": "Validator_ID"}]},
            "right": {"type": "literal", "position": 0, "value": "X"},
        },
    }
    gate = fused_gate.gate(_result(CHECKS), (), {"categorization_rules": [_rule(expression)]})

    assert gate["escalated"] == ["four_eyes"]


def test_a_check_without_row_or_already_blocking_is_never_escalated():
    rules = [_rule([{"column": "Validator_Name", "op": "eq", "value": "x"}, {"column": "PCI_Classification", "op": "eq", "value": "PnL"}])]

    assert fused_gate.gate(_result(CHECKS), (), {"categorization_rules": rules})["escalated"] == []


def test_a_run_without_declared_checks_or_inline_rules_has_nothing_to_escalate():
    assert fused_gate.gate({"status_counts": {"ok": 1}}, (), {})["escalated"] == []
    assert fused_gate.gate(_result(CHECKS), (), {"categorization_rules": None})["escalated"] == []


def test_an_escalated_check_is_accepted_with_its_trace(clean: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """Sans KO jugé mais avec un contrôle redevenu bloquant : continuer est une acceptation, tracée comme telle."""
    original = fused_gate.gate

    def escalating(result, frozen_sources, options):
        return original(result, frozen_sources, options) | {"reason": "ko", "escalated": ["operator_name_missing"]}

    monkeypatch.setattr(fused_gate, "gate", escalating)
    halted = launch(clean, choose=None)
    assert _fusion(halted)["gate"]["reason"] == "ko"

    done = resume(clean, halted["run_id"])

    accepted = _fusion(done)["accepted"]
    assert accepted["ko"] == 0 and accepted["escalated"] == ["operator_name_missing"]
    assert "enrichment_gaps_accepted" in [action for action, _result in history(clean, done["run_id"])]
