"""Small synchronous offline hierarchical tree trainer and data-only JSON runtime.

Never call training/import directly from an async endpoint. This is not a model
registry, worker, campaign adapter, calibrated scorer or executable model loader.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import scipy
import sklearn
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import f1_score, recall_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import OneHotEncoder
from sklearn.tree import DecisionTreeClassifier

from app.domain.categorization_ml_data import (
    FEATURES,
    MAX_BYTES,
    MAX_ROWS,
    MAX_TEXT,
    Partition,
    Snapshot,
    assert_no_leakage,
    canonical,
    digest,
    parse_json,
    read_bounded,
    split_snapshot,
    taxonomy_pairs,
)

COMMENT = "Accounting_Entry_Comment"
FORMAT = "hermes-categorization-json-v1"
MAX_CATEGORIES = 64
MAX_TOKENS = 256
# smooth_idf=True: log((1 + n) / (1 + df)) + 1; learned tokens have df >= 1.
MAX_IDF = math.log((1 + MAX_ROWS) / 2) + 1
TOKEN_PATTERN = r"(?u)\b\w\w+\b"


def _cells(row: dict[str, Any], features: tuple[str, ...]) -> dict[str, str]:
    values = {}
    for key in features:
        value = row.get(key)
        if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT or "\x00" in value):
            raise ValueError("Features must be bounded strings or null")
        values[key] = value or ""
    return values


@dataclass
class Transform:
    columns: tuple[str, ...]
    categories: list[list[str]]
    vocabulary: dict[str, int]
    idf: list[float]
    text: bool
    features: tuple[str, ...]

    @property
    def width(self) -> int:
        return max(1, sum(len(cats) for cats in self.categories) + len(self.vocabulary))

    def to_json(self) -> dict[str, Any]:
        return {
            "columns": list(self.columns),
            "categories": self.categories,
            "vocabulary": self.vocabulary,
            "idf": self.idf,
            "text": self.text,
            "features": list(self.features),
        }

    def apply(self, rows: list[dict[str, Any]]) -> csr_matrix:
        if not rows or len(rows) > 20_000:
            raise ValueError("Expected 1..20000 inference rows")
        if any(type(value) not in {int, float} or not math.isfinite(value) or not 1 <= value <= MAX_IDF for value in self.idf):
            raise ValueError("Invalid IDF")
        data: list[float] = []
        indices: list[int] = []
        indptr = [0]
        for raw in rows:
            row = _cells(raw, self.features)
            offset = 0
            for column, categories in zip(self.columns, self.categories, strict=True):
                if row[column] in categories:
                    indices.append(offset + categories.index(row[column]))
                    data.append(1.0)
                offset += len(categories)
            if self.text:
                counts = Counter(token for token in re.findall(TOKEN_PATTERN, row.get(COMMENT, "").lower()) if token in self.vocabulary)
                weights = {self.vocabulary[token]: count * self.idf[self.vocabulary[token]] for token, count in counts.items()}
                if any(not math.isfinite(value) for value in weights.values()):
                    raise ValueError("Nonfinite transform weights")
                norm = math.sqrt(sum(value * value for value in weights.values()))
                if not math.isfinite(norm):
                    raise ValueError("Nonfinite transform norm")
                for index, value in sorted(weights.items()):
                    indices.append(offset + index)
                    data.append(value / norm if norm else 0.0)
            indptr.append(len(data))
        # sklearn tree prediction casts the sparse input to float32 internally.
        matrix = csr_matrix((data, indices, indptr), shape=(len(rows), self.width), dtype=np.float64)
        if not np.isfinite(matrix.data).all():
            raise ValueError("Nonfinite transform matrix")
        return matrix


def fit_transform(rows: list[dict[str, Any]], features: tuple[str, ...], mode: str) -> tuple[Transform, csr_matrix]:
    if (
        mode not in {"category", "tfidf"}
        or not features
        or set(features) - set(FEATURES)
        or len(features) != len(set(features))
        or not 1 <= len(rows) <= 20_000
    ):
        raise ValueError("Invalid transform configuration")
    cells = [_cells(row, features) for row in rows]
    text = mode == "tfidf" and COMMENT in features and len({row[COMMENT] for row in cells}) > 1
    # Drop constants and excessive-cardinality columns using train rows only.
    columns = tuple(key for key in features if not (text and key == COMMENT) and 1 < len({row[key] for row in cells}) <= MAX_CATEGORIES)
    categories: list[list[str]] = []
    matrices = []
    if columns:
        encoder = OneHotEncoder(handle_unknown="ignore", sparse_output=True, dtype=np.float64)
        matrices.append(encoder.fit_transform([[row[key] for key in columns] for row in cells]))
        categories = [list(category) for category in encoder.categories_]
    vocabulary: dict[str, int] = {}
    idf: list[float] = []
    if text:
        vectorizer = TfidfVectorizer(max_features=MAX_TOKENS, token_pattern=TOKEN_PATTERN, dtype=np.float64)
        comments = [row[COMMENT] for row in cells]
        if any(re.findall(TOKEN_PATTERN, comment.lower()) for comment in comments):
            matrices.append(vectorizer.fit_transform(comments))
            vocabulary = {key: int(value) for key, value in vectorizer.vocabulary_.items()}
            idf = vectorizer.idf_.tolist()
        else:
            text = False
    transform = Transform(columns, categories, vocabulary, idf, text, features)
    matrix = hstack(matrices, format="csr") if matrices else csr_matrix((len(rows), 1), dtype=np.float64)
    if not np.isfinite(matrix.data).all():
        raise ValueError("Nonfinite training transform matrix")
    difference = matrix - transform.apply(rows)
    if difference.nnz and np.max(np.abs(difference.data)) > 1e-12:
        raise ValueError("JSON transform equivalence failed")
    return transform, matrix


def export_tree(tree: DecisionTreeClassifier) -> dict[str, Any]:
    values = tree.tree_.value[:, 0, :]
    values = values / values.sum(axis=1, keepdims=True)
    return {
        "classes": tree.classes_.tolist(),
        "left": tree.tree_.children_left.tolist(),
        "right": tree.tree_.children_right.tolist(),
        "feature": tree.tree_.feature.tolist(),
        "threshold": tree.tree_.threshold.tolist(),
        "scores": values.tolist(),
    }


def tree_scores(tree: dict[str, Any], matrix: csr_matrix) -> list[list[float]]:
    results = []
    matrix = matrix.astype(np.float32)
    for index in range(matrix.shape[0]):
        node = 0
        while tree["left"][node] != -1:
            node = tree["left"][node] if matrix[index, tree["feature"][node]] <= tree["threshold"][node] else tree["right"][node]
        results.append(tree["scores"][node])
    return results


@dataclass
class Model:
    transform: Transform
    macro_tree: dict[str, Any]
    sub_trees: dict[str, dict[str, Any]]
    taxonomy: dict[str, Any]
    manifest: dict[str, Any]

    def predict(self, rows: list[dict[str, Any]], top_k: int = 3, imposed_macro: str | None = None) -> list[dict[str, Any]]:
        if not isinstance(top_k, int) or isinstance(top_k, bool) or not 1 <= top_k <= 20:
            raise ValueError("top_k must be 1..20")
        matrix = self.transform.apply(rows)
        macro_scores = tree_scores(self.macro_tree, matrix) if imposed_macro is None else []
        branches = {macro: tree_scores(tree, matrix) for macro, tree in self.sub_trees.items()}
        allowed = set(taxonomy_pairs(self.taxonomy)[1])
        results = []
        for index, row in enumerate(rows):
            candidates = []
            macro_candidates = (
                [(imposed_macro, 1.0)]
                if imposed_macro is not None
                else list(zip(self.macro_tree["classes"], macro_scores[index], strict=True))
            )
            for macro, macro_score in macro_candidates:
                if macro not in branches:
                    continue
                for sub, sub_score in zip(self.sub_trees[macro]["classes"], branches[macro][index], strict=True):
                    if (macro, sub) in allowed and macro_score * sub_score > 0:
                        candidates.append({"macro": macro, "submacro": sub, "score": macro_score * sub_score})
            candidates.sort(key=lambda item: (-item["score"], item["macro"], item["submacro"]))
            unknowns = [
                column
                for column, cats in zip(self.transform.columns, self.transform.categories, strict=True)
                if (row.get(column) or "") not in cats
            ]
            results.append(
                {
                    "status": "suggested" if candidates else "abstained",
                    "candidates": candidates[:top_k],
                    "unknown_features": unknowns,
                    "score_kind": "uncalibrated_conditional" if imposed_macro is not None else "uncalibrated_joint",
                    "unsupported_couples": self.manifest["unsupported_couples"],
                }
            )
        return results

    def to_json(self) -> dict[str, Any]:
        payload = {
            "transform": self.transform.to_json(),
            "macro_tree": self.macro_tree,
            "sub_trees": self.sub_trees,
            "taxonomy": self.taxonomy,
            "manifest": self.manifest,
        }
        return {"format": FORMAT, "sha256": digest(payload), "payload": payload}


def fit_model(snapshot: Snapshot, indices: tuple[int, ...], mode: str, params: dict[str, Any], seed: int = 17) -> Model:
    if not indices or len(indices) != len(set(indices)) or any(type(i) is not int or not 0 <= i < len(snapshot.examples) for i in indices):
        raise ValueError("Invalid training indices")
    rows = [snapshot.examples[i].features for i in indices]
    transform, matrix = fit_transform(rows, snapshot.features, mode)
    macro_labels = [snapshot.examples[i].label[0] for i in indices]
    macro = DecisionTreeClassifier(random_state=seed, **params).fit(matrix, macro_labels)
    macro_tree = export_tree(macro)
    if not np.allclose(macro.predict_proba(matrix), tree_scores(macro_tree, matrix), rtol=1e-12, atol=1e-12):
        raise ValueError("JSON macro tree equivalence failed")
    sub_trees = {}
    for label in sorted(set(macro_labels)):
        positions = [j for j, i in enumerate(indices) if snapshot.examples[i].label[0] == label]
        # A singleton document/template is not evidence for a supported branch.
        if len({snapshot.groups[indices[j]] for j in positions}) < 2:
            continue
        subs = [snapshot.examples[indices[j]].label[1] for j in positions]
        tree = DecisionTreeClassifier(random_state=seed, **params).fit(matrix[positions], subs)
        exported = export_tree(tree)
        if not np.allclose(tree.predict_proba(matrix), tree_scores(exported, matrix), rtol=1e-12, atol=1e-12):
            raise ValueError("JSON submacro tree equivalence failed")
        sub_trees[label] = exported
    learned = {(macro_label, sub) for macro_label, tree in sub_trees.items() for sub in tree["classes"]}
    manifest = {
        "libraries": {"sklearn": sklearn.__version__, "numpy": np.__version__, "scipy": scipy.__version__},
        "snapshot_sha256": snapshot.sha256,
        "taxonomy_sha256": digest(snapshot.taxonomy),
        "seed": seed,
        "mode": mode,
        "params": params,
        "unsupported_couples": [list(pair) for pair in taxonomy_pairs(snapshot.taxonomy)[1] if pair not in learned],
    }
    return Model(transform, macro_tree, sub_trees, snapshot.taxonomy, manifest)


def development_folds(
    snapshot: Snapshot, partition: Partition, seed: int = 17
) -> tuple[list[tuple[tuple[int, ...], tuple[int, ...]]], str]:
    assert_no_leakage(snapshot, partition.development, partition.test, temporal=partition.protocol.startswith("temporal"))
    dev = partition.development
    periods = sorted({snapshot.examples[i].provenance["period"] for i in dev})
    folds = []
    if partition.protocol.startswith("temporal"):
        if len(periods) < 4:
            return [], "No tuning: fewer than four development periods for three forward folds"
        for period in periods[-3:]:
            train = tuple(
                i
                for i in dev
                if snapshot.examples[i].provenance["period"] < period and snapshot.examples[i].provenance["validated_at"] < period + "-01"
            )
            valid = tuple(i for i in dev if snapshot.examples[i].provenance["period"] == period)
            overlap = {snapshot.groups[i] for i in train} & {snapshot.groups[i] for i in valid}
            train = tuple(i for i in train if snapshot.groups[i] not in overlap)
            valid = tuple(i for i in valid if snapshot.groups[i] not in overlap)
            if not train or not valid:
                return [], "No tuning: forward folds empty after template embargo"
            assert_no_leakage(snapshot, train, valid, temporal=True)
            folds.append((train, valid))
        return folds, "Three expanding temporal development folds with template embargo"
    labels = [canonical(snapshot.examples[i].label) for i in dev]
    groups = [snapshot.groups[i] for i in dev]
    if any(len({groups[j] for j, label in enumerate(labels) if label == target}) < 3 for target in set(labels)):
        return [], "No tuning: at least one couple has fewer than three development groups"
    splitter = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=seed)
    for train_pos, valid_pos in splitter.split(np.zeros(len(dev)), labels, groups):
        train = tuple(dev[j] for j in train_pos)
        valid = tuple(dev[j] for j in valid_pos)
        if {snapshot.examples[i].label for i in valid} - {snapshot.examples[i].label for i in train}:
            return [], "No tuning: a validation class is absent from fold training"
        assert_no_leakage(snapshot, train, valid)
        folds.append((train, valid))
    return folds, "Three stratified grouped development folds (single period; no temporal generalization)"


def metrics(snapshot: Snapshot, indices: tuple[int, ...], predictions: list[dict[str, Any]]) -> dict[str, Any]:
    truth = [canonical(snapshot.examples[i].label) for i in indices]
    predicted = [
        canonical((row["candidates"][0]["macro"], row["candidates"][0]["submacro"])) if row["candidates"] else "ABSTAIN"
        for row in predictions
    ]
    labels = sorted(set(truth))
    recalls = recall_score(truth, predicted, labels=labels, average=None, zero_division=0)
    macro_truth = [snapshot.examples[i].label[0] for i in indices]
    macro_predictions = [row["candidates"][0]["macro"] if row["candidates"] else "ABSTAIN" for row in predictions]
    return {
        "rows": len(indices),
        "documents": len({snapshot.examples[i].document for i in indices}),
        "groups": len({snapshot.groups[i] for i in indices}),
        "couple_accuracy": sum(a == b for a, b in zip(truth, predicted, strict=True)) / len(indices),
        "couple_macro_f1": float(f1_score(truth, predicted, labels=labels, average="macro", zero_division=0)),
        "macro_f1": float(f1_score(macro_truth, macro_predictions, labels=sorted(set(macro_truth)), average="macro", zero_division=0)),
        "top_k_recall": sum(
            any(canonical((candidate["macro"], candidate["submacro"])) == target for candidate in row["candidates"])
            for target, row in zip(truth, predictions, strict=True)
        )
        / len(indices),
        "abstention": sum(not row["candidates"] for row in predictions) / len(indices),
        "classes": [
            {
                "couple": label,
                "rows": truth.count(label),
                "documents": len({snapshot.examples[i].document for i in indices if canonical(snapshot.examples[i].label) == label}),
                "recall": float(recall),
            }
            for label, recall in zip(labels, recalls, strict=True)
        ],
    }


def train(snapshot: Snapshot, seed: int = 17) -> tuple[Model, dict[str, Any]]:
    partition = split_snapshot(snapshot, seed)
    folds, protocol = development_folds(snapshot, partition, seed)
    default: dict[str, Any] = {"max_depth": 4, "min_samples_leaf": 2, "ccp_alpha": 0.0, "class_weight": None}
    choices: list[tuple[str, dict[str, Any]]] = [("category", default)]
    if folds:
        choices = [
            (mode, {"max_depth": depth, "min_samples_leaf": leaf, "ccp_alpha": alpha, "class_weight": weight})
            for mode in ("category", "tfidf")
            for depth, leaf, alpha, weight in ((4, 2, 0.0, None), (8, 1, 0.0, "balanced"), (8, 2, 0.01, None))
        ]
    comparisons = []
    best = choices[0]
    best_score = -1.0
    for mode, params in choices:
        scores = []
        for fit, valid in folds:
            candidate = fit_model(snapshot, fit, mode, params, seed)
            predicted = candidate.predict([snapshot.examples[i].features for i in valid])
            scores.append(metrics(snapshot, valid, predicted)["couple_macro_f1"])
        score = float(np.mean(scores)) if scores else None
        comparisons.append({"mode": mode, "params": params, "fold_macro_f1": scores, "mean": score})
        if score is not None and score > best_score:
            best_score = score
            best = mode, params
    model = fit_model(snapshot, partition.development, best[0], best[1], seed)
    # Only now, after all development choices are frozen, access test features.
    test_predictions = model.predict([snapshot.examples[i].features for i in partition.test])
    residual = tuple(i for i in partition.test if snapshot.examples[i].residual is True)
    residual_predictions = [row for i, row in zip(partition.test, test_predictions, strict=True) if i in residual]
    report = {
        "snapshot_sha256": snapshot.sha256,
        "partition": {
            "protocol": partition.protocol,
            "development": list(partition.development),
            "test": list(partition.test),
            "embargo": list(partition.embargo),
            "development_ratio": len(partition.development) / len(snapshot.examples),
        },
        "cv_protocol": protocol,
        "folds": [{"train": list(fit), "validation": list(valid)} for fit, valid in folds],
        "comparisons": comparisons,
        "test": metrics(snapshot, partition.test, test_predictions),
        "residual": metrics(snapshot, residual, residual_predictions) if residual else None,
        "exclusions": list(snapshot.excluded),
        "technical_duplicates": snapshot.duplicates,
        "unsupported_couples": model.manifest["unsupported_couples"],
        "trace": [
            {
                "index": i,
                "provenance": row.provenance,
                "duplicate_provenance": list(row.duplicate_provenance),
                "label": list(row.label),
                "fingerprint": row.fingerprint,
                "group": snapshot.groups[i],
            }
            for i, row in enumerate(snapshot.examples)
        ],
        "development_support": [
            {
                "couple": list(pair),
                "rows": sum(snapshot.examples[i].label == pair for i in partition.development),
                "documents": len({snapshot.examples[i].document for i in partition.development if snapshot.examples[i].label == pair}),
            }
            for pair in taxonomy_pairs(snapshot.taxonomy)[1]
        ],
        "limits": [
            "No campaign input adapter; complete independently attested imports only",
            "No credible gain claim: no matched workflow baseline or real independent dataset",
            "Scores uncalibrated; unsupported classes may remain undetectable without a macro constraint",
            "Template fingerprints are conservative heuristics, not universal economic duplicate detection",
            "High-cardinality categorical columns dropped fold-locally; TF-IDF at most 256 tokens",
            "No feature-selection comparison: unknown prototype 16 features; fixed explicit allowlist",
            "No calibration, critical-class promotion criteria, deployment or resource isolation",
            "Single period does not establish temporal generalization; small test supports are descriptive",
            "Attestation truth must be audited externally; import cannot prove reviewer independence",
        ],
    }
    model.manifest["report_sha256"] = digest(report)
    return model, report


def _validate_tree(tree: Any, width: int) -> None:
    keys = {"classes", "left", "right", "feature", "threshold", "scores"}
    if not isinstance(tree, dict) or set(tree) != keys:
        raise ValueError("Invalid tree schema")
    classes = tree["classes"]
    if (
        not isinstance(classes, list)
        or not classes
        or len(classes) > 512
        or any(not isinstance(label, str) or len(label) > MAX_TEXT for label in classes)
        or len(set(classes)) != len(classes)
    ):
        raise ValueError("Invalid tree classes")
    if any(not isinstance(tree[key], list) for key in keys - {"classes"}):
        raise ValueError("Invalid tree arrays")
    nodes = len(tree["left"])
    if not 1 <= nodes <= 40_000 or any(len(tree[key]) != nodes for key in keys - {"classes"}):
        raise ValueError("Invalid tree dimensions")
    incoming = [0] * nodes
    for node in range(nodes):
        left, right, feature = tree["left"][node], tree["right"][node], tree["feature"][node]
        if any(type(value) is not int for value in (left, right, feature)):
            raise ValueError("Tree indices must be integers")
        if left == right == -1:
            if feature != -2:
                raise ValueError("Invalid leaf feature")
        elif not (node < left < nodes and node < right < nodes and left != right and 0 <= feature < width):
            raise ValueError("Invalid tree topology")
        else:
            incoming[left] += 1
            incoming[right] += 1
        threshold = tree["threshold"][node]
        scores = tree["scores"][node]
        if type(threshold) not in {int, float} or not math.isfinite(threshold):
            raise ValueError("Invalid threshold")
        if (
            not isinstance(scores, list)
            or len(scores) != len(classes)
            or any(type(value) not in {int, float} or not math.isfinite(value) or not 0 <= value <= 1 for value in scores)
            or not math.isclose(sum(scores), 1.0, abs_tol=1e-9)
        ):
            raise ValueError("Invalid tree scores")
    if incoming[0] != 0 or any(value != 1 for value in incoming[1:]):
        raise ValueError("Disconnected/shared tree nodes")


def load_model(path: str | Path, root: str | Path, taxonomy: dict[str, Any]) -> Model:
    """Only load data-only artifacts emitted by this trainer, never pickle/joblib.

    Checksum detects corruption, not authenticity. Caller must trust the root and
    control artifact provenance. Library equality is deliberately fail-closed.
    """
    envelope = parse_json(read_bounded(path, root))
    if not isinstance(envelope, dict) or set(envelope) != {"format", "sha256", "payload"} or envelope["format"] != FORMAT:
        raise ValueError("Incompatible artifact format")
    payload = envelope["payload"]
    if (
        not isinstance(payload, dict)
        or set(payload) != {"transform", "macro_tree", "sub_trees", "taxonomy", "manifest"}
        or digest(payload) != envelope["sha256"]
    ):
        raise ValueError("Invalid artifact checksum/schema")
    taxonomy_pairs(taxonomy)
    if payload["taxonomy"] != taxonomy:
        raise ValueError("Incompatible effective taxonomy")
    manifest = payload["manifest"]
    libraries = {"sklearn": sklearn.__version__, "numpy": np.__version__, "scipy": scipy.__version__}
    if not isinstance(manifest, dict) or manifest.get("libraries") != libraries or manifest.get("taxonomy_sha256") != digest(taxonomy):
        raise ValueError("Incompatible libraries or taxonomy fingerprint")
    raw = payload["transform"]
    if not isinstance(raw, dict) or set(raw) != {"columns", "categories", "vocabulary", "idf", "text", "features"}:
        raise ValueError("Invalid transform schema")
    features, columns, categories, vocabulary, idf = (raw[key] for key in ("features", "columns", "categories", "vocabulary", "idf"))
    if (
        not isinstance(features, list)
        or not features
        or any(not isinstance(key, str) for key in features)
        or set(features) - set(FEATURES)
        or len(set(features)) != len(features)
    ):
        raise ValueError("Invalid feature allowlist")
    if (
        not isinstance(columns, list)
        or any(not isinstance(key, str) for key in columns)
        or set(columns) - set(features)
        or len(set(columns)) != len(columns)
    ):
        raise ValueError("Invalid categorical columns")
    if not isinstance(categories, list) or len(categories) != len(columns):
        raise ValueError("Invalid categories")
    for cats in categories:
        if (
            not isinstance(cats, list)
            or not 2 <= len(cats) <= MAX_CATEGORIES
            or any(not isinstance(value, str) or len(value) > MAX_TEXT for value in cats)
            or len(set(cats)) != len(cats)
        ):
            raise ValueError("Invalid category vocabulary")
    if (
        not isinstance(vocabulary, dict)
        or len(vocabulary) > MAX_TOKENS
        or any(not isinstance(token, str) or len(token) > MAX_TEXT or type(index) is not int for token, index in vocabulary.items())
        or set(vocabulary.values()) != set(range(len(vocabulary)))
    ):
        raise ValueError("Invalid text vocabulary")
    if (
        not isinstance(idf, list)
        or len(idf) != len(vocabulary)
        or any(type(value) not in {int, float} or not math.isfinite(value) or not 1 <= value <= MAX_IDF for value in idf)
    ):
        raise ValueError("Invalid IDF")
    if (
        type(raw["text"]) is not bool
        or (raw["text"] and (COMMENT not in features or COMMENT in columns or not vocabulary))
        or (not raw["text"] and vocabulary)
    ):
        raise ValueError("Invalid text mode")
    transform = Transform(tuple(columns), categories, vocabulary, idf, raw["text"], tuple(features))
    _validate_tree(payload["macro_tree"], transform.width)
    subs = payload["sub_trees"]
    if not isinstance(subs, dict) or set(subs) - set(payload["macro_tree"]["classes"]):
        raise ValueError("Invalid hierarchical branches")
    allowed = set(taxonomy_pairs(taxonomy)[1])
    macros = set(taxonomy["macro_submacro_mapping"])
    if set(payload["macro_tree"]["classes"]) - macros:
        raise ValueError("Unknown macro tree class")
    learned = set()
    for macro, tree in subs.items():
        _validate_tree(tree, transform.width)
        for sub in tree["classes"]:
            if (macro, sub) not in allowed:
                raise ValueError("Unknown/dynamic submacro tree class")
            learned.add((macro, sub))
    if manifest.get("unsupported_couples") != [list(pair) for pair in sorted(allowed - learned)]:
        raise ValueError("Invalid unsupported class coverage")
    return Model(transform, payload["macro_tree"], subs, taxonomy, manifest)


def save_model(model: Model, path: str | Path, root: str | Path) -> None:
    """Offline export, exclusive creation; no registry/promotion or overwrite."""
    base = Path(root).resolve(strict=True)
    target = Path(path)
    if not target.is_absolute():
        target = base / target
    target = target.resolve()
    if not target.is_relative_to(base) or not target.parent.is_dir():
        raise ValueError("Output must be inside existing root")
    content = canonical(model.to_json()).encode("utf-8")
    if len(content) > MAX_BYTES:
        raise ValueError("Artifact exceeds byte limit")
    with target.open("xb") as stream:
        stream.write(content)

