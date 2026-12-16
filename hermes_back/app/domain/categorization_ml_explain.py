"""Explication d'une prédiction du modèle ML de catégorisation, par colonne de l'écriture.

* LightGBM : valeurs SHAP exactes de ses arbres (TreeSHAP), calculées par LightGBM lui-même
  (``Booster.predict(..., pred_contrib=True)``) : aucune dépendance supplémentaire. Elles s'expriment dans l'unité
  du score brut du modèle (avant normalisation entre classes) : valeur de base + somme des contributions = score brut.
* Arbre de décision (format ``hermes-categorization-json-v1``) : contributions le long du chemin suivi dans chaque
  arbre (méthode de Saabas) ; valeur de base + somme des contributions = probabilité lue dans la feuille.

Les indicateurs internes (une colonne par valeur fréquente, un groupe « valeur rare », un terme du commentaire) sont
regroupés par colonne d'origine : la somme est conservée. Module pur, synchrone, sans accès disque.

Une contribution décrit ce qui a pesé dans le calcul du modèle, pas la cause comptable de la catégorie.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.domain.categorization_ml import COMMENT, Model
from app.domain.categorization_ml_lgbm import LgbmModel

RARE_VALUE = "(valeur rare)"
_TOP_TERMS = 3


@dataclass(frozen=True)
class Contribution:
    """Poids d'une colonne de l'écriture ; ``terms`` détaille les termes du commentaire les plus influents."""

    column: str
    value: str
    weight: float
    terms: tuple[tuple[str, float, bool], ...] = ()  # (terme, poids, présent dans le commentaire)


@dataclass(frozen=True)
class Section:
    """Une décomposition additive : ``base + sum(contributions) == output``."""

    title: str
    unit: str
    base: float
    output: float
    contributions: tuple[Contribution, ...]


@dataclass(frozen=True)
class Explanation:
    model_kind: str
    status: str
    candidates: tuple[dict[str, Any], ...]
    score_kind: str
    unknown_features: tuple[str, ...]
    sections: tuple[Section, ...]


def _cells(row: dict[str, Any], features: tuple[str, ...]) -> dict[str, str]:
    return {key: str(row.get(key) or "") for key in features}


def _group(weights: np.ndarray, names: list[tuple[str, str]], present: np.ndarray, cells: dict[str, str]) -> tuple[Contribution, ...]:
    """Somme des contributions par colonne d'origine, triées par influence décroissante."""
    totals: dict[str, float] = defaultdict(float)
    terms: list[tuple[str, float, bool]] = []
    for index, weight in enumerate(weights):
        column, label = names[index]
        if not column:
            continue
        totals[column] += float(weight)
        if column == COMMENT and weight:
            terms.append((label, float(weight), bool(present[index])))
    terms.sort(key=lambda item: (-abs(item[1]), item[0]))
    contributions = [
        Contribution(column, cells.get(column, ""), weight, tuple(terms[:_TOP_TERMS]) if column == COMMENT else ())
        for column, weight in totals.items()
    ]
    return tuple(sorted(contributions, key=lambda item: (-abs(item.weight), item.column)))


# ---------------------------------------------------------------------------
# LightGBM
# ---------------------------------------------------------------------------
def _lgbm_names(model: LgbmModel) -> list[tuple[str, str]]:
    transform = model.transform
    names: list[tuple[str, str]] = []
    for position, column in enumerate(transform.columns):
        names.extend((column, value) for value in transform.categories[position])
        if transform.infrequent[position]:
            names.append((column, RARE_VALUE))
    inverse = {index: term for term, index in transform.vocabulary.items()}
    names.extend((COMMENT, inverse[index]) for index in range(len(transform.vocabulary)))
    names.extend(("", "") for _ in range(transform.width - len(names)))  # colonne neutre d'un transform vide
    return names


def _lgbm_contributions(model: LgbmModel, dense: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Contributions SHAP (classes × (features + base)) et scores bruts (classes) d'une ligne."""
    classes = len(model.classes)
    width = model.transform.width
    raw_contrib = np.asarray(model.booster.predict(dense, pred_contrib=True, num_threads=1), dtype=np.float64)
    raw_score = np.asarray(model.booster.predict(dense, raw_score=True, num_threads=1), dtype=np.float64)
    if classes == 2:  # objectif binaire : une seule sortie, le score de la seconde classe
        positive = raw_contrib.reshape(width + 1)
        return np.vstack([-positive, positive]), np.array([-float(raw_score.reshape(-1)[0]), float(raw_score.reshape(-1)[0])])
    return raw_contrib.reshape(classes, width + 1), raw_score.reshape(classes)


def explain_lgbm(model: LgbmModel, row: dict[str, Any], imposed_macro: str | None = None) -> Explanation:
    prediction = model.predict([row], top_k=3, imposed_macro=imposed_macro)[0]
    candidates = tuple(dict(item) for item in prediction["candidates"])
    common = {
        "model_kind": "LightGBM",
        "status": prediction["status"],
        "candidates": candidates,
        "score_kind": prediction["score_kind"],
        "unknown_features": tuple(prediction["unknown_features"]),
    }
    if not candidates:
        return Explanation(**common, sections=())
    dense = model.transform.apply([row]).toarray()
    contributions, raw = _lgbm_contributions(model, dense)
    names = _lgbm_names(model)
    present = dense[0] != 0
    cells = _cells(row, model.transform.features)
    classes = [tuple(pair) for pair in model.classes]
    first = classes.index((candidates[0]["macro"], candidates[0]["submacro"]))
    sections = [
        Section(
            f"{candidates[0]['macro']} / {candidates[0]['submacro']}",
            "score brut du modèle",
            float(contributions[first, -1]),
            float(raw[first]),
            _group(contributions[first, :-1], names, present, cells),
        )
    ]
    if len(candidates) > 1:
        second = classes.index((candidates[1]["macro"], candidates[1]["submacro"]))
        # L'ordre entre deux classes ne dépend que de l'écart de leurs scores bruts : il se décompose de même.
        difference = contributions[first] - contributions[second]
        sections.append(
            Section(
                f"écart avec {candidates[1]['macro']} / {candidates[1]['submacro']}",
                "écart de score brut",
                float(difference[-1]),
                float(raw[first] - raw[second]),
                _group(difference[:-1], names, present, cells),
            )
        )
    return Explanation(**common, sections=tuple(sections))


# ---------------------------------------------------------------------------
# Arbre de décision
# ---------------------------------------------------------------------------
def _tree_names(model: Model) -> list[tuple[str, str]]:
    transform = model.transform
    names: list[tuple[str, str]] = []
    for column, categories in zip(transform.columns, transform.categories, strict=True):
        names.extend((column, value) for value in categories)
    inverse = {index: term for term, index in transform.vocabulary.items()}
    names.extend((COMMENT, inverse[index]) for index in range(len(transform.vocabulary)))
    names.extend(("", "") for _ in range(transform.width - len(names)))
    return names


def _path_section(
    tree: dict[str, Any], vector: np.ndarray, label: str, title: str, names: list[tuple[str, str]], cells: dict[str, str]
) -> Section:
    position = list(tree["classes"]).index(label)
    weights = np.zeros(len(names), dtype=np.float64)
    node = 0
    while tree["left"][node] != -1:
        feature = tree["feature"][node]
        child = tree["left"][node] if vector[feature] <= tree["threshold"][node] else tree["right"][node]
        weights[feature] += tree["scores"][child][position] - tree["scores"][node][position]
        node = child
    return Section(
        title,
        "probabilité lue dans l'arbre",
        float(tree["scores"][0][position]),
        float(tree["scores"][node][position]),
        _group(weights, names, vector != 0, cells),
    )


def explain_tree(model: Model, row: dict[str, Any], imposed_macro: str | None = None) -> Explanation:
    prediction = model.predict([row], top_k=3, imposed_macro=imposed_macro)[0]
    candidates = tuple(dict(item) for item in prediction["candidates"])
    common = {
        "model_kind": "arbre de décision",
        "status": prediction["status"],
        "candidates": candidates,
        "score_kind": prediction["score_kind"],
        "unknown_features": tuple(prediction["unknown_features"]),
    }
    if not candidates:
        return Explanation(**common, sections=())
    vector = model.transform.apply([row]).astype(np.float32).toarray()[0]
    names = _tree_names(model)
    cells = _cells(row, model.transform.features)
    macro, submacro = candidates[0]["macro"], candidates[0]["submacro"]
    sections = []
    if imposed_macro is None:
        sections.append(_path_section(model.macro_tree, vector, macro, f"choix de la macro {macro}", names, cells))
    sections.append(_path_section(model.sub_trees[macro], vector, submacro, f"choix de la sous-macro {submacro}", names, cells))
    return Explanation(**common, sections=tuple(sections))


def explain(model: Model | LgbmModel, row: dict[str, Any], imposed_macro: str | None = None) -> Explanation:
    """Explication de la première proposition du modèle pour ``row`` (valeurs des features, texte ou None)."""
    if isinstance(model, LgbmModel):
        return explain_lgbm(model, row, imposed_macro)
    if isinstance(model, Model):
        return explain_tree(model, row, imposed_macro)
    raise TypeError("Unsupported categorization model")
