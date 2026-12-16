"""Explication SHAP des prédictions ML : décomposition exacte, regroupement par colonne, deux types de modèle."""

import lightgbm as lgb
import numpy as np
import pytest
from sklearn.tree import DecisionTreeClassifier

from app.domain.categorization_ml import COMMENT, Model, export_tree, fit_transform
from app.domain.categorization_ml_explain import explain
from app.domain.categorization_ml_lgbm import LgbmModel, fit_lgbm_transform

FEATURES = ("PCI", "Section", COMMENT)
LABELS = {
    ("601000", "courtage frais broker"): ("Fees", "Brokerage"),
    ("601100", "droits de garde titres"): ("Fees", "Custody"),
    ("707000", "ajustement valorisation mtm"): ("Valuation", "MtM"),
}


def _rows() -> tuple[list[dict], list[tuple[str, str]]]:
    rows, labels = [], []
    for repeat in range(8):
        for (pci, comment), label in LABELS.items():
            rows.append({"PCI": pci, "Section": f"S{repeat % 3}", COMMENT: f"{comment} {repeat}"})
            labels.append(label)
    return rows, labels


def _taxonomy() -> dict:
    return {"revision": "r1", "macro_submacro_mapping": {"Fees": ["Brokerage", "Custody"], "Valuation": ["MtM"]}}


@pytest.fixture(scope="module")
def lgbm_model() -> LgbmModel:
    rows, labels = _rows()
    transform, matrix = fit_lgbm_transform(rows, FEATURES)
    classes = sorted(set(labels))
    booster = lgb.LGBMClassifier(n_estimators=20, num_leaves=4, min_child_samples=2, verbose=-1, random_state=1, deterministic=True)
    booster.fit(matrix, np.array([classes.index(label) for label in labels]))
    return LgbmModel(transform, classes, booster.booster_, _taxonomy(), {"unsupported_couples": []})


@pytest.fixture(scope="module")
def tree_model() -> Model:
    rows, labels = _rows()
    transform, matrix = fit_transform(rows, FEATURES, "tfidf")
    macro = export_tree(DecisionTreeClassifier(random_state=1).fit(matrix, [label[0] for label in labels]))
    fees = [index for index, label in enumerate(labels) if label[0] == "Fees"]
    sub = export_tree(DecisionTreeClassifier(random_state=1).fit(matrix[fees], [labels[index][1] for index in fees]))
    valuation = [index for index, label in enumerate(labels) if label[0] == "Valuation"]
    single = export_tree(DecisionTreeClassifier(random_state=1).fit(matrix[valuation], [labels[index][1] for index in valuation]))
    return Model(transform, macro, {"Fees": sub, "Valuation": single}, _taxonomy(), {"unsupported_couples": []})


ROW = {"PCI": "601000", "Section": "S1", COMMENT: "frais de courtage broker octobre"}


def test_lgbm_contributions_add_up_to_the_raw_score_of_the_predicted_class(lgbm_model):
    explanation = explain(lgbm_model, ROW)

    assert (explanation.candidates[0]["macro"], explanation.candidates[0]["submacro"]) == ("Fees", "Brokerage")
    section = explanation.sections[0]
    total = section.base + sum(item.weight for item in section.contributions)
    assert total == pytest.approx(section.output, abs=1e-9)
    raw = lgbm_model.booster.predict(lgbm_model.transform.apply([ROW]).toarray(), raw_score=True)[0]
    assert section.output == pytest.approx(raw[[tuple(c) for c in lgbm_model.classes].index(("Fees", "Brokerage"))])


def test_lgbm_contributions_are_grouped_by_column_with_the_entry_values(lgbm_model):
    section = explain(lgbm_model, ROW).sections[0]

    columns = {item.column: item for item in section.contributions}
    assert set(columns) <= set(FEATURES)
    assert columns["PCI"].value == "601000"
    assert max(section.contributions, key=lambda item: item.weight).weight > 0
    comment = columns.get(COMMENT)
    if comment is not None:
        assert len(comment.terms) <= 3 and all(isinstance(term, str) for term, _, _ in comment.terms)


def test_lgbm_difference_with_the_runner_up_adds_up(lgbm_model):
    explanation = explain(lgbm_model, ROW)

    versus = explanation.sections[1]
    assert versus.title.startswith("écart avec")
    assert versus.base + sum(item.weight for item in versus.contributions) == pytest.approx(versus.output, abs=1e-9)
    assert versus.output > 0  # la classe retenue a le score brut le plus haut


def test_an_imposed_macro_restricts_the_explained_class(lgbm_model):
    explanation = explain(lgbm_model, {"PCI": "601100", "Section": "S2", COMMENT: "droits de garde"}, imposed_macro="Fees")

    assert explanation.score_kind == "uncalibrated_conditional"
    assert all(candidate["macro"] == "Fees" for candidate in explanation.candidates)


def test_tree_path_contributions_add_up_to_the_leaf_probabilities(tree_model):
    explanation = explain(tree_model, ROW)

    assert [section.title for section in explanation.sections] == ["choix de la macro Fees", "choix de la sous-macro Brokerage"]
    for section in explanation.sections:
        assert section.base + sum(item.weight for item in section.contributions) == pytest.approx(section.output, abs=1e-9)
    joint = explanation.sections[0].output * explanation.sections[1].output
    assert joint == pytest.approx(explanation.candidates[0]["score"])


def test_tree_explanation_with_imposed_macro_has_only_the_submacro_tree(tree_model):
    explanation = explain(tree_model, ROW, imposed_macro="Fees")

    assert [section.title for section in explanation.sections] == ["choix de la sous-macro Brokerage"]


def test_a_two_class_model_is_explained_from_its_single_binary_output():
    rows, labels = _rows()
    kept = [index for index, label in enumerate(labels) if label != ("Fees", "Custody")]
    rows, labels = [rows[index] for index in kept], [labels[index] for index in kept]
    transform, matrix = fit_lgbm_transform(rows, FEATURES)
    classes = sorted(set(labels))
    booster = lgb.LGBMClassifier(n_estimators=10, num_leaves=4, min_child_samples=2, verbose=-1, random_state=1, deterministic=True)
    booster.fit(matrix, np.array([classes.index(label) for label in labels]))
    taxonomy = {"revision": "r1", "macro_submacro_mapping": {"Fees": ["Brokerage"], "Valuation": ["MtM"]}}
    model = LgbmModel(transform, classes, booster.booster_, taxonomy, {"unsupported_couples": []})

    explanation = explain(model, {"PCI": "707000", "Section": "S0", COMMENT: "ajustement valorisation mtm"})

    assert explanation.candidates[0]["macro"] == "Valuation"
    for section in explanation.sections:
        assert section.base + sum(item.weight for item in section.contributions) == pytest.approx(section.output, abs=1e-9)


def test_end_to_end_a_frozen_bundle_explains_an_entry_in_the_chat(lgbm_model, tmp_path, monkeypatch):
    """Du fichier de modèle déployé à la réponse de l'outil : identifiant, chargement vérifié, SHAP, mise en forme."""
    import pandas as pd

    from app import config
    from app.domain.categorization_ml_data import digest
    from app.domain.categorization_ml_lgbm import _libraries, save_lgbm
    from app.services import categorization_ml_bundle as bundle
    from app.services.ai import manual_entries_chat_source as source
    from app.services.ai.manual_entries_chat_tools import CATEGORIZATION_CONTROL_ID, EntriesToolContext, execute_tool

    manifest = {"libraries": _libraries(), "taxonomy_sha256": digest(_taxonomy()), "unsupported_couples": []}
    frozen = LgbmModel(lgbm_model.transform, lgbm_model.classes, lgbm_model.booster, _taxonomy(), manifest)
    save_lgbm(frozen, tmp_path / "bundle.json", tmp_path)
    bundle.clear_cache()
    model_id = bundle.file_sha256(tmp_path / "bundle.json")[:12]
    monkeypatch.setattr(config.settings, "categorization_ml_mode", "decide")
    monkeypatch.setattr(config.settings, "categorization_ml_bundle_path", str(tmp_path / "bundle.json"))
    monkeypatch.setattr(config.settings, "categorization_ml_bundle_sha256", "")
    df = pd.DataFrame(
        [{"Key": "1|1", "Document_Nb": "1", "Writing_Ledger_Row_Nb": "1", **ROW, "categorization_source": "ML", "macro_category": "Fees"}]
    )
    found = {"run_id": "RUN", "transform_metrics": {"campaign_summary": {"ml": {"model_id": model_id}}}}
    context = EntriesToolContext(
        df=df, run_id="RUN", control_id=CATEGORIZATION_CONTROL_ID, explain_ml=lambda row: source._explain_ml(found, None, row)
    )

    answer = execute_tool(context, {"tool": "expliquer_prediction_ml", "params": {"identifiant": "1|1"}})

    assert f"modèle {model_id} (LightGBM)" in answer
    assert "1. Fees / Brokerage" in answer and "valeurs SHAP exactes" in answer
    assert "PCI = 601000" in answer
