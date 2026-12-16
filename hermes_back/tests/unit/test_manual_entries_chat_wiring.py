"""Branchement des outils des écritures manuelles : résolution du run, boucle d'outil, routage du chat."""

import datetime as dt
import uuid
from types import SimpleNamespace

import pandas as pd
import pytest

from app.api import ai_sql
from app.config import Settings
from app.core.scope import Scope
from app.models.chat_conversation import ChatMessage
from app.schemas.ai import ChatRequest, ChatRequestV2
from app.services.ai import chat_service
from app.services.ai import manual_entries_chat_source as source
from app.services.ai.chat_service import ChatService
from app.services.ai.manual_entries_chat_tools import CATEGORIZATION_CONTROL_ID, OD_CONTROL_ID, EntriesToolContext, ToolInputError
from app.services.categorization_evaluation_source import EvaluationSourceUnavailable

MANAGER = Scope(all=True, user_sub=None, user_name=None)
CONTROLLER = Scope(all=False, user_sub="alice", user_name="Alice")
CONV_ID = str(uuid.uuid4())


def _frame(*macros: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Key": [f"{position}|1" for position in range(len(macros))],
            "Document_Nb": [str(position) for position in range(len(macros))],
            "Writing_Ledger_Row_Nb": ["1"] * len(macros),
            "Amount BaseCcy M€": [1.0] * len(macros),
            "macro_category": list(macros),
            "submacro_category": list(macros),
        }
    )


def _run(run_id: str, control_date: str | None, **overrides) -> dict:
    return {"run_id": run_id, "control_id": CATEGORIZATION_CONTROL_ID, "status": "succeeded", "control_date": control_date, **overrides}


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Exécutions en mémoire et parquets jugés sur disque ; le périmètre du contrôleur se limite à ``visible``."""
    runs: dict[str, dict] = {}
    state = SimpleNamespace(
        runs=runs, visible=set(), ctx=SimpleNamespace(db_path=tmp_path / "db.sqlite", untracked_dir=tmp_path, controls_root=tmp_path)
    )

    def add(run: dict, frame: pd.DataFrame | None = None, *, visible: bool = True) -> dict:
        runs[run["run_id"]] = run
        if visible:
            state.visible.add(run["run_id"])
        if frame is not None:
            directory = tmp_path / "runs" / run["control_id"] / run["run_id"]
            directory.mkdir(parents=True)
            frame.to_parquet(directory / f"{run['control_id']}_processed_20250101_000000.parquet", index=False)
        return run

    def list_executions(path, *, control_id=None, status=None, limit=50, **kwargs):
        # Même ordre que le dépôt : du plus récent au plus ancien (ici, ordre d'insertion inversé).
        found = [run for run in reversed(list(runs.values())) if run["control_id"] == control_id and run["status"] == status]
        return found[:limit]

    monkeypatch.setattr(source.repository, "get_execution", lambda path, run_id: runs.get(run_id))
    monkeypatch.setattr(source.repository, "list_executions", list_executions)
    monkeypatch.setattr(source, "is_run_in_scope", lambda run, scope, *a, **k: scope.all or run["run_id"] in state.visible)
    state.add = add
    return state


# --- résolution du run ------------------------------------------------------


def test_the_judged_parquet_of_an_authorized_run_becomes_the_tool_dataset(store):
    store.add(_run("run-q3", "2025-09-30"), _frame("Fees", "Missing"))

    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    assert context is not None
    assert (context.run_id, context.control_id, context.control_date) == ("run-q3", CATEGORIZATION_CONTROL_ID, "2025-09-30")
    assert list(context.df["macro_category"]) == ["Fees", "Missing"]
    assert context.validation is not None and context.comparison is not None


def test_an_od_run_gets_the_tools_without_validation_follow_up(store):
    store.add(_run("run-od", "2025-09-30", control_id=OD_CONTROL_ID), _frame("x"))

    context = source.build_entries_tool_context(store.ctx, "run-od", MANAGER)

    assert context is not None and context.validation is None


@pytest.mark.parametrize(
    ("run", "with_data", "visible"),
    [
        (_run("run-other", "2025-09-30", control_id="section_setting"), True, True),
        (_run("run-failed", "2025-09-30", status="failed"), True, True),
        (_run("run-hidden", "2025-09-30"), True, False),
        (_run("run-purged", "2025-09-30"), False, True),
    ],
)
def test_tools_do_not_apply_outside_an_authorized_successful_run_with_data(store, run, with_data, visible):
    store.add(run, _frame("Fees") if with_data else None, visible=visible)

    assert source.build_entries_tool_context(store.ctx, run["run_id"], CONTROLLER) is None
    assert source.build_entries_tool_context(store.ctx, "run-unknown", CONTROLLER) is None


def test_the_rules_frozen_by_the_run_are_given_to_the_tools(store):
    rules = [{"rule_id": 12, "macro_category": "Fees", "submacro_category": "Brokerage", "conditions": []}, "ignoré"]
    manifest = {"rules_source": "mapping", "effective_rules": rules, "capture_root": "captures/x"}
    store.add(_run("run-q3", "2025-09-30", transform_metrics={"execution_manifest": manifest}), _frame("Fees"))
    store.add(_run("run-old", "2025-06-30", transform_metrics={"fdi_rows": 3}), _frame("Fees"))
    store.add(_run("run-od", "2025-09-30", control_id=OD_CONTROL_ID, transform_metrics={"execution_manifest": manifest}), _frame("x"))

    captured = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)
    without_capture = source.build_entries_tool_context(store.ctx, "run-old", CONTROLLER)
    od_run = source.build_entries_tool_context(store.ctx, "run-od", CONTROLLER)

    assert captured.rules == (rules[0],) and captured.rules_source == "mapping"
    assert without_capture.rules is None and without_capture.rules_source is None
    assert od_run.rules is None


def test_comparison_defaults_to_the_latest_run_of_the_previous_period(store):
    store.add(_run("run-q1", "2025-03-31"), _frame("Q1"))
    store.add(_run("run-q2-old", "2025-06-30"), _frame("Q2-old"))
    store.add(_run("run-q2", "2025-06-30"), _frame("Q2"))
    store.add(_run("run-q3-bis", "2025-09-30"), _frame("same period"))
    store.add(_run("run-q4", "2025-12-31"), _frame("later"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    meta, frame = context.comparison({})

    assert meta == {"run_id": "run-q2", "control_date": "2025-06-30"}
    assert list(frame["macro_category"]) == ["Q2"]


def test_comparison_by_period_or_run_identifier(store):
    store.add(_run("run-q1", "2025-03-31"), _frame("Q1"))
    store.add(_run("run-q2", "2025-06-30"), _frame("Q2"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    assert context.comparison({"periode": "2025-03"})[0]["run_id"] == "run-q1"
    assert context.comparison({"periode": "2025-06-30"})[0]["run_id"] == "run-q2"
    assert context.comparison({"run_id": "run-q1"})[0]["run_id"] == "run-q1"
    with pytest.raises(ToolInputError, match="Aucune exécution réussie et accessible pour la période 2024-12"):
        context.comparison({"periode": "2024-12"})
    with pytest.raises(ToolInputError, match="AAAA-MM"):
        context.comparison({"periode": "T2 2025"})


def test_comparison_never_opens_a_run_outside_the_user_scope(store):
    store.add(_run("run-q2-hidden", "2025-06-30"), _frame("secret"), visible=False)
    store.add(_run("run-od", "2025-06-30", control_id=OD_CONTROL_ID), _frame("other control"))
    store.add(_run("run-failed", "2025-06-30", status="failed"), _frame("failed"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    # Hors périmètre, autre contrôle, en échec, inconnue, elle-même ou identifiant invalide : même réponse.
    for run_id in ("run-q2-hidden", "run-od", "run-failed", "run-unknown", "run-q3", "../../etc"):
        with pytest.raises(ToolInputError, match="introuvable ou hors périmètre"):
            context.comparison({"run_id": run_id})
    with pytest.raises(ToolInputError, match="Aucune exécution réussie et accessible d'une période antérieure"):
        context.comparison({})
    with pytest.raises(ToolInputError, match="période 2025-06"):
        context.comparison({"periode": "2025-06"})
    # Le manager, lui, voit l'exécution masquée au contrôleur.
    manager = source.build_entries_tool_context(store.ctx, "run-q3", MANAGER)
    assert manager.comparison({})[0]["run_id"] == "run-q2-hidden"


def test_comparison_reports_purged_data_and_a_missing_control_date(store):
    store.add(_run("run-q2", "2025-06-30"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    store.add(_run("run-undated", None), _frame("undated"))

    with pytest.raises(ToolInputError, match="ne sont plus disponibles"):
        source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER).comparison({})
    with pytest.raises(ToolInputError, match="n'a pas de date de contrôle"):
        source.build_entries_tool_context(store.ctx, "run-undated", CONTROLLER).comparison({})


# --- suivi de validation ----------------------------------------------------


@pytest.fixture
def evaluation(store, monkeypatch):
    store.add(_run("run-q3", "2025-09-30"), _frame("Fees"))
    summary = {"total": 10, "counts": {"new": 4, "accepted": 5, "rejected": 0, "to_follow": 1}, "modified_rate": 0.2, "run_id": "run-q3"}
    states = {
        "u1": {"workflow_state": "validee", "decided_by": "bob", "decided_by_name": "Bob Durand"},
        "u2": {"workflow_state": "validee", "decided_by": "bob", "decided_by_name": "Bob Durand"},
        "u3": {"workflow_state": "validee", "decided_by": "carol", "decided_by_name": None},
        "u4": {"workflow_state": "proposee_ccc", "decided_by": None, "decided_by_name": None},
    }
    monkeypatch.setattr(source.evaluation_source, "select_mode", lambda found, root, run_id: SimpleNamespace(reference={"kind": "ref"}))
    monkeypatch.setattr(source.evaluations, "summary", lambda db, root, reference, run_id, found: summary)
    monkeypatch.setattr(source.workflow_store, "get_states", lambda db, run_id: states)
    monkeypatch.setattr(source.workflow_store, "get_analysis", lambda db, run_id: {"run_id": run_id, "status": "ouverte"})
    return store


def test_a_manager_sees_the_validation_follow_up_per_validator(evaluation):
    data = source.build_entries_tool_context(evaluation.ctx, "run-q3", MANAGER).validation()

    assert data["available"] is True
    assert (data["total"], data["counts"]["accepted"], data["modified_rate"]) == (10, 5, 0.2)
    assert data["analysis"]["status"] == "ouverte"
    assert data["by_actor"] == [{"name": "Bob Durand", "count": 2}, {"name": "carol", "count": 1}]


def test_a_controller_gets_the_counts_without_names(evaluation):
    data = source.build_entries_tool_context(evaluation.ctx, "run-q3", CONTROLLER).validation()

    assert data["available"] is True and data["total"] == 10
    assert data["by_actor"] is None


def test_validation_follow_up_is_reported_unavailable_without_an_evaluation_source(evaluation, monkeypatch):
    def unavailable(found, root, run_id):
        raise EvaluationSourceUnavailable("evaluation source unavailable")

    monkeypatch.setattr(source.evaluation_source, "select_mode", unavailable)

    data = source.build_entries_tool_context(evaluation.ctx, "run-q3", MANAGER).validation()

    assert data["available"] is False and "absente ou incomplète" in data["reason"]


# --- actions des utilisateurs sur une écriture (lot 3) ----------------------


_HEADER = {"execution_manifest": {"inputs": {"synthese_od": {"source_params": {"header": {"rows": 1}}}}}}


@pytest.fixture
def actions(store, monkeypatch):
    frame = _frame("Fees", "Valuation")
    frame["_source_name"] = ["synthese_od", "synthese_od"]
    frame["_source_sheet"] = ["OD", "OD"]
    frame["_source_row"] = [2, 3]
    store.add(_run("run-q3", "2025-09-30", transform_metrics=_HEADER), frame)
    store.calls = []
    evaluation = {
        "row_uid": "u2",
        "status": "to_follow",
        "business_macro": "Valuation",
        "business_submacro": "Reserve",
        "author": "alice",
        "validated_by": None,
        "operator_id": "jope",
        "operator_name": "Jeanne Operatrice",
        "effective_macro": "Valuation",
        "effective_submacro": "Reserve",
        "categories_modified": True,
    }

    def find_occurrence(db, root, reference, run_id, **position):
        store.calls.append(position)
        return evaluation if position["record_ordinal"] == 2 else None

    events = [{"kind": "proposition_ccc", "actor": "alice", "actor_name": "Alice Martin", "actor_profile": "ccc", "detail": {}}]
    monkeypatch.setattr(source.evaluation_source, "select_mode", lambda found, root, run_id: SimpleNamespace(reference={"kind": "ref"}))
    monkeypatch.setattr(source.evaluations, "find_occurrence", find_occurrence)
    monkeypatch.setattr(source.workflow_store, "list_events", lambda db, run_id, row_uid: events)
    monkeypatch.setattr(source.workflow_store, "get_state", lambda db, run_id, row_uid: {"workflow_state": "proposee_ccc"})
    return store


def _actions_of(store, scope, position):
    context = source.build_entries_tool_context(store.ctx, "run-q3", scope)
    return context.actions(context.df.iloc[position])


def test_an_entry_is_matched_to_its_evaluation_by_its_source_position(actions):
    data = _actions_of(actions, MANAGER, 1)

    assert actions.calls == [{"source_name": "synthese_od", "source_sheet": "OD", "record_ordinal": 2, "found": actions.runs["run-q3"]}]
    assert data["available"] is True and data["workflow_state"] == "proposee_ccc"
    assert data["evaluation"]["business_submacro"] == "Reserve"
    assert data["evaluation"]["author"] == "alice" and data["events"][0]["actor_name"] == "Alice Martin"


def test_operator_identity_never_leaves_the_evaluation(actions):
    data = _actions_of(actions, MANAGER, 1)

    assert "operator_id" not in data["evaluation"] and "operator_name" not in data["evaluation"]


def test_a_controller_gets_the_actions_without_names(actions):
    data = _actions_of(actions, CONTROLLER, 1)

    assert data["names_visible"] is False
    assert "author" not in data["evaluation"]
    assert "actor" not in data["events"][0] and "actor_name" not in data["events"][0]


def test_an_entry_outside_the_evaluation_population_is_said(actions):
    data = _actions_of(actions, MANAGER, 0)

    assert data["available"] is False and "population" in data["reason"]


def test_actions_are_unavailable_without_a_source_position(store, monkeypatch):
    store.add(_run("run-q3", "2025-09-30", transform_metrics=_HEADER), _frame("Fees"))
    monkeypatch.setattr(source.evaluation_source, "select_mode", lambda found, root, run_id: SimpleNamespace(reference={"kind": "ref"}))

    data = source.build_entries_tool_context(store.ctx, "run-q3", MANAGER).actions(_frame("Fees").iloc[0])

    assert data["available"] is False and "position" in data["reason"]


# --- classification à la demande (lot 4) ------------------------------------


@pytest.fixture
def arbitration(store, monkeypatch):
    from app.services.ai import categorization_arbitration_service as service_module

    frame = _frame("Missing", "Fees")
    frame["rule_macro"] = ["Missing", "Fees"]
    frame["rule_sub_macro"] = ["Missing", "Missing"]
    frame["Accounting_Entry_Comment"] = ["FRAIS COURTAGE OCT", "DROITS DE GARDE"]
    frame["Operator_Name"] = ["Jeanne Operatrice", "Jeanne Operatrice"]
    rules = [{"rule_id": 1, "macro_category": "Fees", "submacro_category": "Brokerage", "conditions": []}]
    store.add(
        _run("run-q3", "2025-09-30", transform_metrics={"execution_manifest": {"effective_rules": rules, "rules_source": "inline"}}), frame
    )
    store.services = []

    class FakeService:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.entries = None
            store.services.append(self)

        def arbitrate_all(self, entries, llm_model=None, mode="full", **kwargs):
            self.entries, self.mode = entries, mode
            return [
                service_module.ArbitrationResult(
                    row_id=entry["row_id"], macro_category="Fees", submacro_category="Custody", confidence=0.7, rationale="garde"
                )
                for entry in reversed(entries)  # l'ordre de retour ne doit pas compter
            ]

    monkeypatch.setattr(service_module, "CategorizationArbitrationService", FakeService)
    return store


def test_on_demand_classification_uses_the_pipeline_arbitration_with_the_run_rules(arbitration):
    context = source.build_entries_tool_context(arbitration.ctx, "run-q3", MANAGER)

    proposals = context.categorize(context.df, "full")

    service = arbitration.services[0]
    assert service.kwargs["effective_rules"] == [
        {"rule_id": 1, "macro_category": "Fees", "submacro_category": "Brokerage", "conditions": []}
    ]
    assert service.mode == "full"
    assert [entry["row_id"] for entry in service.entries] == [0, 1]
    assert service.entries[0]["Accounting_Entry_Comment"] == "FRAIS COURTAGE OCT"
    assert (service.entries[1]["macro_candidate"], service.entries[1]["submacro_candidate"]) == ("Fees", "Missing")
    assert all("Operator_Name" not in entry and "Jeanne Operatrice" not in str(entry) for entry in service.entries)
    assert [proposal["submacro"] for proposal in proposals] == ["Custody", "Custody"]
    assert proposals[0]["rationale"] == "garde" and proposals[0]["technical_failure"] is False


def test_submacro_completion_imposes_the_current_macro(arbitration):
    context = source.build_entries_tool_context(arbitration.ctx, "run-q3", MANAGER)

    context.categorize(context.df.iloc[[1]], "submacro_only")

    entry = arbitration.services[0].entries[0]
    assert entry["imposed_macro"] == "Fees" and "macro_candidate" not in entry


def test_an_unavailable_knowledge_base_becomes_a_readable_tool_error(arbitration, monkeypatch):
    from app.services.ai import categorization_arbitration_service as service_module

    class Broken:
        def __init__(self, **kwargs):
            raise FileNotFoundError("/secret/accounting_event_glossary.json")

    monkeypatch.setattr(service_module, "CategorizationArbitrationService", Broken)
    context = source.build_entries_tool_context(arbitration.ctx, "run-q3", MANAGER)

    with pytest.raises(ToolInputError, match="indisponible") as error:
        context.categorize(context.df, "full")
    assert "secret" not in str(error.value)


def test_an_od_run_has_no_on_demand_classification(store):
    store.add({**_run("run-od", "2025-09-30"), "control_id": OD_CONTROL_ID}, _frame("Fees"))

    assert source.build_entries_tool_context(store.ctx, "run-od", MANAGER).categorize is None


# --- explication SHAP d'une prédiction ML (lot 5) ---------------------------


@pytest.fixture
def ml(store, monkeypatch):
    from app import config
    from app.domain import categorization_ml_explain
    from app.services import categorization_ml_bundle as bundle

    frame = _frame("Fees", "Fees")
    frame["PCI"] = ["601000", "601100"]
    frame["Accounting_Entry_Comment"] = ["frais de courtage", None]
    frame["Operator_Name"] = ["Jeanne Operatrice"] * 2
    frame["categorization_source"] = ["ML", "ML"]
    frame["macro_resolved_by"] = ["ML", "RULES_1"]
    frame["submacro_resolved_by"] = ["ML", "ML"]
    rules = [{"rule_id": 1, "macro_category": "Fees", "submacro_category": "Brokerage", "conditions": []}]
    metrics = {"execution_manifest": {"effective_rules": rules}, "campaign_summary": {"ml": {"model_id": "abcdef123456"}}}
    store.add(_run("run-q3", "2025-09-30", transform_metrics=metrics), frame)
    store.loaded, store.explained = [], []
    monkeypatch.setattr(config.settings, "categorization_ml_mode", "decide")
    monkeypatch.setattr(config.settings, "categorization_ml_bundle_path", "/models/bundle.json")
    monkeypatch.setattr(config.settings, "categorization_ml_bundle_sha256", "")
    monkeypatch.setattr(config.settings, "categorization_ml_use_bundle_taxonomy", False)
    monkeypatch.setattr(bundle, "file_sha256", lambda path: "abcdef123456" + "0" * 52)

    def load_bundle(path, taxonomy, expected, *, use_bundle_taxonomy=False):
        store.loaded.append((path, taxonomy, use_bundle_taxonomy))
        return "modèle"

    def explain(model, row, imposed_macro=None):
        store.explained.append((model, row, imposed_macro))
        return "explication"

    monkeypatch.setattr(bundle, "load_bundle", load_bundle)
    monkeypatch.setattr(categorization_ml_explain, "explain", explain)
    return store


def _explain_row(store, position):
    context = source.build_entries_tool_context(store.ctx, "run-q3", MANAGER)
    return context.explain_ml(context.df.iloc[position])


def test_the_deployed_model_explains_an_entry_with_the_run_taxonomy(ml):
    data = _explain_row(ml, 0)

    assert data == {
        "available": True,
        "model_id": "abcdef123456",
        "run_model_id": "abcdef123456",
        "imposed_macro": None,
        "explanation": "explication",
    }
    path, taxonomy, use_bundle = ml.loaded[0]
    assert path == "/models/bundle.json" and use_bundle is False
    assert taxonomy["macro_submacro_mapping"] == {"Fees": ["Brokerage"]}
    _, features, _ = ml.explained[0]
    assert features["PCI"] == "601000" and features["Accounting_Entry_Comment"] == "frais de courtage"
    assert "Operator_Name" not in features


def test_a_submacro_completed_by_ml_is_explained_with_its_imposed_macro(ml):
    data = _explain_row(ml, 1)

    assert data["imposed_macro"] == "Fees"
    assert ml.explained[0][1]["Accounting_Entry_Comment"] == ""


def test_a_model_that_changed_since_the_run_is_never_used(ml, monkeypatch):
    from app.services import categorization_ml_bundle as bundle

    monkeypatch.setattr(bundle, "file_sha256", lambda path: "999999999999" + "0" * 52)

    data = _explain_row(ml, 0)

    assert data["available"] is False and "999999999999" in data["reason"] and "abcdef123456" in data["reason"]
    assert ml.explained == []


def test_an_ml_entry_whose_model_was_not_recorded_is_not_explained(store, ml):
    frame = _frame("Fees")
    frame["categorization_source"] = ["ML"]
    frame["categorization_confidence_detail"] = ["Confidence high: Frozen ML model unknown, uncalibrated score 0.95."]
    store.add(_run("run-old", "2025-06-30"), frame)

    context = source.build_entries_tool_context(store.ctx, "run-old", MANAGER)
    data = context.explain_ml(context.df.iloc[0])

    assert data["available"] is False and "impossible de vérifier" in data["reason"]
    assert ml.explained == []


def test_no_explanation_without_a_configured_model(ml, monkeypatch):
    from app import config

    monkeypatch.setattr(config.settings, "categorization_ml_mode", "off")

    assert _explain_row(ml, 0)["available"] is False


# --- base de connaissances (lot 2) ------------------------------------------


def test_the_knowledge_base_is_read_once_and_reread_when_a_file_changes(store, monkeypatch, tmp_path):
    import json
    import os

    directory = tmp_path / "knowledge"
    directory.mkdir()
    glossary = directory / "accounting_event_glossary.json"
    glossary.write_text(json.dumps({"source": "Codes.xlsx", "events": {"ORDSOU": {"label": "Ordre", "row": 1}}}), encoding="utf-8")
    monkeypatch.setattr(source, "KNOWLEDGE_DIRECTORY", directory)
    reads = []
    original = source.knowledge_files.load_knowledge
    monkeypatch.setattr(source.knowledge_files, "load_knowledge", lambda path: reads.append(path) or original(path))
    store.add(_run("run-q3", "2025-09-30"), _frame("Fees"))

    first = source.build_entries_tool_context(store.ctx, "run-q3", MANAGER).knowledge
    second = source.build_entries_tool_context(store.ctx, "run-q3", MANAGER).knowledge
    glossary.write_text(json.dumps({"source": "Codes.xlsx", "events": {"ORDSOU": {"label": "Ordre de souscription", "row": 1}}}))
    os.utime(glossary, (glossary.stat().st_atime, glossary.stat().st_mtime + 10))
    third = source.build_entries_tool_context(store.ctx, "run-q3", MANAGER).knowledge

    assert first.event("ORDSOU").label == "Ordre" and second is first and len(reads) == 2
    assert third.event("ORDSOU").label == "Ordre de souscription"
    assert "categorization_knowledge.json" in third.missing


# --- boucle d'outil du service de chat --------------------------------------


def _service(monkeypatch, replies: list[str]) -> tuple[ChatService, list[dict]]:
    service = ChatService(
        Settings(_env_file=None, use_openai_compatible=True, openai_base_url="http://llm.test/v1", hermes_llm_enabled=True)
    )
    calls: list[dict] = []

    def raw_llm_call(messages, system_prompt, token, model_id, **kwargs):
        calls.append({"messages": [dict(message) for message in messages], "system_prompt": system_prompt})
        return replies.pop(0)

    monkeypatch.setattr(service, "_raw_llm_call", raw_llm_call)
    return service, calls


def _request() -> ChatRequest:
    return ChatRequest(run_id="run-q3", model="gpt-5.6-sol", context="Résumé {du} run", question="L'écriture 1|1 existe-t-elle ?")


def _tool_context() -> EntriesToolContext:
    return EntriesToolContext(
        df=_frame("Fees", "Missing"), run_id="run-q3", control_id=CATEGORIZATION_CONTROL_ID, control_date="2025-09-30"
    )


def test_the_model_queries_the_full_dataset_before_answering(monkeypatch):
    call = '<<<TOOL_CALL>>>\n{"tool": "trouver_ecriture", "params": {"identifiant": "1|1"}}\n<<<END_TOOL_CALL>>>'
    service, calls = _service(monkeypatch, [call, "Oui, elle existe."])

    answer = service.chat_with_entry_tools(_request(), _tool_context())

    assert answer == "Oui, elle existe."
    assert len(calls) == 2
    prompt = calls[0]["system_prompt"]
    assert "Résumé {du} run" in prompt
    assert "trouver_ecriture" in prompt and "comparer_trimestres" in prompt and "Colonnes disponibles" in prompt
    assert chat_service.ACTION_START not in prompt  # les propositions d'action restent propres à section_setting
    result = calls[1]["messages"][-1]["contents"][0]["text"]
    assert "<<<TOOL_RESULT>>>" in result
    assert "1 écriture trouvée" in result and "macro_category : Missing" in result


def test_the_section_setting_tool_loop_is_unchanged(monkeypatch):
    call = '<<<TOOL_CALL>>>\n{"tool": "count", "params": {}}\n<<<END_TOOL_CALL>>>'
    service, calls = _service(monkeypatch, [call, "Deux sections."])
    sections = pd.DataFrame({"section_code": ["A", "B"], "ctrl_service_ok": [True, False]})

    answer = service._tool_loop(_request(), "", "model", sections)

    assert answer == "Deux sections."
    assert chat_service.ACTION_START in calls[0]["system_prompt"]
    assert "Nombre de sections : 2" in calls[1]["messages"][-1]["contents"][0]["text"]


def test_an_entry_question_may_chain_up_to_six_tool_calls(monkeypatch):
    call = '<<<TOOL_CALL>>>\n{"tool": "compter", "params": {}}\n<<<END_TOOL_CALL>>>'
    service, calls = _service(monkeypatch, [call] * 5 + ["Réponse après cinq outils."])

    assert service.chat_with_entry_tools(_request(), _tool_context()) == "Réponse après cinq outils."
    assert len(calls) == 6


def test_the_entry_tool_budget_is_said_when_exhausted(monkeypatch):
    call = '<<<TOOL_CALL>>>\n{"tool": "compter", "params": {}}\n<<<END_TOOL_CALL>>>'
    service, calls = _service(monkeypatch, [call] * 6)

    assert "six appels" in service.chat_with_entry_tools(_request(), _tool_context())
    assert len(calls) == 6


def test_entry_tools_stay_offline_when_the_llm_is_disabled():
    service = ChatService(Settings(_env_file=None, hermes_llm_enabled=False))

    assert "désactivé" in service.chat_with_entry_tools(_request(), _tool_context())


# --- routage de POST /api/ai/chat/v2 ----------------------------------------


def _message(role: str, content: str, sequence: int) -> ChatMessage:
    return ChatMessage(
        id=str(uuid.uuid4()),
        conversation_id=CONV_ID,
        sequence=sequence,
        role=role,
        content=content,
        model="gpt-5.6-sol" if role == "assistant" else None,
        created_at=dt.datetime.now(dt.UTC),
    )


@pytest.fixture
def chat(monkeypatch):
    conv = SimpleNamespace(id=CONV_ID, run_id="run-q3", control_id=CATEGORIZATION_CONTROL_ID, can_send_reason=None, assistant_version=None)
    used = SimpleNamespace(conv=conv, resolved=[], answered=[], context=_tool_context())
    monkeypatch.setattr(ai_sql.chat_history_store, "get_conversation", lambda *a, **k: conv)
    monkeypatch.setattr(ai_sql.chat_history_store, "get_history_for_llm", lambda *a, **k: [])
    monkeypatch.setattr(
        ai_sql.chat_history_store,
        "add_turn",
        lambda db, **kwargs: (_message("user", kwargs["user_content"], 0), _message("assistant", kwargs["assistant_content"], 1)),
    )
    monkeypatch.setattr(ai_sql, "_authorize_chat_history", lambda *a, **k: None)
    monkeypatch.setattr(ai_sql, "_authorize_chat_run", lambda *a, **k: {"run_id": "run-q3", "control_id": CATEGORIZATION_CONTROL_ID})

    def resolve(ctx, conversation, scope):
        used.resolved.append(conversation.run_id)
        return used.context

    monkeypatch.setattr(ai_sql, "_resolve_entries_tools", resolve)
    monkeypatch.setattr(
        ai_sql._chat_service, "chat_with_entry_tools", lambda req, context: used.answered.append(("outils", context)) or "avec outils"
    )
    monkeypatch.setattr(ai_sql._chat_service, "chat", lambda req: used.answered.append(("simple", None)) or "sans outil")
    monkeypatch.setattr(ai_sql, "_audit_chat_answer", lambda *a: used.answered.append(("audit", None)) or "audit")
    return used


def _post(mode: str = "contextuel"):
    body = ChatRequestV2(conversation_id=CONV_ID, model="gpt-5.6-sol", context="c", question="q", mode=mode)
    return ai_sql.chat_with_persistence(body, db=None, current_user={"sub": "u1"}, ctx=None, scope=CONTROLLER)


def test_a_contextual_turn_on_manual_entries_uses_the_tools(chat):
    response = _post()

    assert response.answer == "avec outils"
    assert chat.resolved == ["run-q3"]
    assert chat.answered == [("outils", chat.context)]


def test_a_turn_without_tool_dataset_keeps_the_plain_chat(chat):
    chat.context = None

    assert _post().answer == "sans outil"
    assert chat.answered == [("simple", None)]


def test_audit_mode_never_resolves_contextual_tools(chat):
    assert _post("audit").answer == "audit"
    assert chat.resolved == []


def test_a_section_setting_conversation_does_not_resolve_entry_tools(chat, monkeypatch):
    chat.conv.control_id = "section_setting"
    monkeypatch.setattr(ai_sql, "_resolve_ss_parquet", lambda ctx, conv: None)

    assert _post().answer == "sans outil"
    assert chat.resolved == []


def test_unreadable_run_data_falls_back_to_the_plain_chat(monkeypatch):
    def unreadable(ctx, run_id, scope):
        raise OSError("parquet corrompu")

    monkeypatch.setattr(ai_sql, "build_entries_tool_context", unreadable)
    conv = SimpleNamespace(run_id="run-q3")

    assert ai_sql._resolve_entries_tools(None, conv, CONTROLLER) is None
    assert ai_sql._resolve_entries_tools(None, SimpleNamespace(run_id=None), CONTROLLER) is None
