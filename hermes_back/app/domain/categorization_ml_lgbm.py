"""Offline LightGBM trainer and data-only runtime for the categorization ML step.

The model is a flat multiclass booster over (macro, submacro) couples. Inputs are the
structured columns (one-hot, rare values pooled) plus word uni/bigram tf-idf of the
accounting entry comment. The artifact is one JSON envelope (format
``hermes-categorization-lgbm-v1``) holding the transform, the booster in LightGBM's native
text format, the taxonomy and a manifest; never pickle/joblib.

Training and loading are synchronous and CPU/disk bound: never call them from the event
loop. Inference is single-threaded (``num_threads=1``) and runs wherever the caller runs.
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import sklearn
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import OneHotEncoder

from app.domain.categorization_ml import COMMENT, MAX_IDF, TOKEN_PATTERN, Model, load_model, metrics
from app.domain.categorization_ml import FORMAT as TREE_FORMAT
from app.domain.categorization_ml_data import (
    FEATURES,
    MAX_BYTES,
    MAX_ROWS,
    MAX_TEXT,
    Snapshot,
    canonical,
    digest,
    parse_json,
    read_bounded,
    split_snapshot,
    taxonomy_pairs,
)

FORMAT = "hermes-categorization-lgbm-v1"
LGBM_MAX_BYTES = 64 * 1024 * 1024
# Largest artifact any supported format may reach; each loader then applies its own bound.
MAX_ARTIFACT_BYTES = max(LGBM_MAX_BYTES, MAX_BYTES)
STRUCT_COLUMNS = tuple(key for key in FEATURES if key != COMMENT)
MAX_CLASSES = 512
MAX_VOCABULARY = 4000
MIN_FREQUENCY = 3
EQUIVALENCE_TOLERANCE = 1e-9
THRESHOLDS = (0.5, 0.7, 0.8, 0.9, 0.95)
BOOSTER_PARAMS: dict[str, Any] = {
    "n_estimators": 120,
    "learning_rate": 0.1,
    "num_leaves": 15,
    "min_child_samples": 5,
    "colsample_bytree": 0.5,
    "subsample": 0.8,
    "subsample_freq": 1,
    "reg_lambda": 1.0,
}
TEXT_PARAMS: dict[str, Any] = {"ngram_range": [1, 2], "min_df": 3, "sublinear_tf": True, "max_features": MAX_VOCABULARY}
TRANSFORM_KEYS = {"columns", "categories", "infrequent", "vocabulary", "idf", "features"}
PAYLOAD_KEYS = {"transform", "classes", "booster", "taxonomy", "manifest"}


def normalize_comment(text: str) -> str:
    """Accents stripped, lowercase, digit runs replaced by ``#``, whitespace collapsed."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\d+", "#", " ".join(ascii_text.split()))


def _terms(comment: str) -> list[str]:
    tokens = re.findall(TOKEN_PATTERN, comment)
    return tokens + [f"{left} {right}" for left, right in pairwise(tokens)]


def _cells(row: dict[str, Any], features: tuple[str, ...]) -> dict[str, str]:
    values = {}
    for key in features:
        value = row.get(key)
        if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT or "\x00" in value):
            raise ValueError("Features must be bounded strings or null")
        values[key] = value or ""
    return values


@dataclass
class LgbmTransform:
    """Data-only feature transform: one-hot columns (frequent values, then a pooled rare bucket) then tf-idf terms."""

    columns: tuple[str, ...]
    categories: list[list[str]]
    infrequent: list[list[str]]
    vocabulary: dict[str, int]
    idf: list[float]
    features: tuple[str, ...]

    @cached_property
    def _frequent_index(self) -> list[dict[str, int]]:
        return [{value: position for position, value in enumerate(values)} for values in self.categories]

    @cached_property
    def _rare_values(self) -> list[frozenset[str]]:
        return [frozenset(values) for values in self.infrequent]

    @cached_property
    def _offsets(self) -> list[int]:
        offsets, total = [], 0
        for frequent, rare in zip(self.categories, self.infrequent, strict=True):
            offsets.append(total)
            total += len(frequent) + (1 if rare else 0)
        return offsets

    @cached_property
    def _structured_width(self) -> int:
        return sum(len(frequent) + (1 if rare else 0) for frequent, rare in zip(self.categories, self.infrequent, strict=True))

    @property
    def width(self) -> int:
        return max(1, self._structured_width + len(self.vocabulary))

    def to_json(self) -> dict[str, Any]:
        return {
            "columns": list(self.columns),
            "categories": self.categories,
            "infrequent": self.infrequent,
            "vocabulary": self.vocabulary,
            "idf": self.idf,
            "features": list(self.features),
        }

    def unknown_features(self, row: dict[str, Any]) -> list[str]:
        cells = _cells(row, self.features)
        unknown = [
            column
            for position, column in enumerate(self.columns)
            if cells[column] not in self._frequent_index[position] and cells[column] not in self._rare_values[position]
        ]
        if self.vocabulary and not any(term in self.vocabulary for term in _terms(normalize_comment(cells.get(COMMENT, "")))):
            unknown.append(COMMENT)
        return unknown

    def apply(self, rows: list[dict[str, Any]]) -> csr_matrix:
        if not rows or len(rows) > MAX_ROWS:
            raise ValueError("Expected 1..20000 inference rows")
        offset_text = self._structured_width
        data: list[float] = []
        indices: list[int] = []
        indptr = [0]
        for raw in rows:
            cells = _cells(raw, self.features)
            for position, column in enumerate(self.columns):
                value = cells[column]
                found = self._frequent_index[position].get(value)
                if found is not None:
                    indices.append(self._offsets[position] + found)
                elif value in self._rare_values[position]:
                    indices.append(self._offsets[position] + len(self.categories[position]))
                else:
                    continue
                data.append(1.0)
            if self.vocabulary:
                counts = Counter(term for term in _terms(normalize_comment(cells.get(COMMENT, ""))) if term in self.vocabulary)
                weights = {
                    self.vocabulary[term]: (1.0 + math.log(count)) * self.idf[self.vocabulary[term]] for term, count in counts.items()
                }
                norm = math.sqrt(sum(value * value for value in weights.values()))
                if not math.isfinite(norm):
                    raise ValueError("Nonfinite transform norm")
                for index, value in sorted(weights.items()):
                    indices.append(offset_text + index)
                    data.append(value / norm if norm else 0.0)
            indptr.append(len(data))
        matrix = csr_matrix((data, indices, indptr), shape=(len(rows), self.width), dtype=np.float64)
        if not np.isfinite(matrix.data).all():
            raise ValueError("Nonfinite transform matrix")
        return matrix


def fit_lgbm_transform(rows: list[dict[str, Any]], features: tuple[str, ...]) -> tuple[LgbmTransform, csr_matrix]:
    """Fit on training rows only, then require the JSON transform to reproduce the sklearn matrix."""
    if not features or set(features) - set(FEATURES) or len(features) != len(set(features)) or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError("Invalid transform configuration")
    cells = [_cells(row, features) for row in rows]
    columns = tuple(key for key in STRUCT_COLUMNS if key in features)
    matrices = []
    categories: list[list[str]] = []
    infrequent: list[list[str]] = []
    if columns:
        encoder = OneHotEncoder(handle_unknown="ignore", min_frequency=MIN_FREQUENCY, sparse_output=True, dtype=np.float64)
        matrices.append(encoder.fit_transform([[row[key] for key in columns] for row in cells]))
        pooled = encoder.infrequent_categories_
        for position, values in enumerate(encoder.categories_):
            rare = {str(value) for value in pooled[position]} if pooled[position] is not None else set()
            categories.append([str(value) for value in values if str(value) not in rare])
            infrequent.append(sorted(rare))
    vocabulary: dict[str, int] = {}
    idf: list[float] = []
    if COMMENT in features:
        vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            min_df=TEXT_PARAMS["min_df"],
            sublinear_tf=True,
            max_features=MAX_VOCABULARY,
            token_pattern=TOKEN_PATTERN,
            dtype=np.float64,
        )
        try:
            matrices.append(vectorizer.fit_transform([normalize_comment(row[COMMENT]) for row in cells]))
        except ValueError:
            pass  # No term survives min_df: the comment brings no usable signal.
        else:
            vocabulary = {term: int(index) for term, index in vectorizer.vocabulary_.items()}
            idf = vectorizer.idf_.tolist()
    if not matrices:
        raise ValueError("No usable features")
    transform = LgbmTransform(columns, categories, infrequent, vocabulary, idf, features)
    matrix = hstack(matrices, format="csr")
    difference = matrix - transform.apply(rows)
    if difference.nnz and np.max(np.abs(difference.data)) > EQUIVALENCE_TOLERANCE:
        raise ValueError("JSON transform equivalence failed")
    return transform, matrix


def _outputs(classes: int) -> int:
    """Booster outputs per iteration: LightGBM uses a single binary objective for exactly two classes."""
    return 1 if classes == 2 else classes


def _libraries() -> dict[str, str]:
    return {"lightgbm": lgb.__version__, "numpy": np.__version__, "sklearn": sklearn.__version__}


@dataclass
class LgbmModel:
    transform: LgbmTransform
    classes: list[tuple[str, str]]
    booster: lgb.Booster
    taxonomy: dict[str, Any]
    manifest: dict[str, Any]

    @cached_property
    def _allowed_mask(self) -> np.ndarray:
        allowed = set(taxonomy_pairs(self.taxonomy)[1])
        return np.array([pair in allowed for pair in self.classes], dtype=bool)

    @cached_property
    def _macros(self) -> np.ndarray:
        return np.array([macro for macro, _ in self.classes], dtype=object)

    def predict(self, rows: list[dict[str, Any]], top_k: int = 3, imposed_macro: str | None = None) -> list[dict[str, Any]]:
        if not isinstance(top_k, int) or isinstance(top_k, bool) or not 1 <= top_k <= 20:
            raise ValueError("top_k must be 1..20")
        matrix = self.transform.apply(rows)
        try:
            raw = self.booster.predict(matrix, num_threads=1)
        except lgb.basic.LightGBMError as exc:
            raise ValueError("LightGBM prediction failed") from exc
        probabilities = np.asarray(raw, dtype=np.float64)
        if len(self.classes) == 2:  # binary objective: one column holding P(second class)
            probabilities = np.column_stack([1.0 - probabilities, probabilities])
        probabilities = probabilities.reshape(len(rows), len(self.classes))
        if not np.isfinite(probabilities).all():
            raise ValueError("Nonfinite prediction")
        mask = self._allowed_mask if imposed_macro is None else self._allowed_mask & (self._macros == imposed_macro)
        scores = np.where(mask, probabilities, 0.0)
        if imposed_macro is not None:
            total = scores.sum(axis=1, keepdims=True)
            scores = np.divide(scores, total, out=np.zeros_like(scores), where=total > 0)
        results = []
        for index, row in enumerate(rows):
            order = np.argsort(-scores[index], kind="stable")[:top_k]  # classes are sorted: ties resolve by (macro, submacro)
            candidates = [
                {"macro": self.classes[k][0], "submacro": self.classes[k][1], "score": float(scores[index, k])}
                for k in order
                if scores[index, k] > 0
            ]
            results.append(
                {
                    "status": "suggested" if candidates else "abstained",
                    "candidates": candidates,
                    "unknown_features": self.transform.unknown_features(row),
                    "score_kind": "uncalibrated_conditional" if imposed_macro is not None else "uncalibrated_joint",
                    "unsupported_couples": self.manifest["unsupported_couples"],
                }
            )
        return results

    def to_json(self) -> dict[str, Any]:
        payload = {
            "transform": self.transform.to_json(),
            "classes": [list(pair) for pair in self.classes],
            "booster": self.booster.model_to_string(),
            "taxonomy": self.taxonomy,
            "manifest": self.manifest,
        }
        return {"format": FORMAT, "sha256": digest(payload), "payload": payload}


def fit_lgbm(snapshot: Snapshot, indices: tuple[int, ...], seed: int = 17, n_jobs: int = 1) -> LgbmModel:
    if not indices or len(indices) != len(set(indices)) or any(type(i) is not int or not 0 <= i < len(snapshot.examples) for i in indices):
        raise ValueError("Invalid training indices")
    learned = sorted({snapshot.examples[i].label for i in indices})
    if len(learned) < 2:
        raise ValueError("At least two couples are required to train a multiclass model")
    rows = [snapshot.examples[i].features for i in indices]
    transform, matrix = fit_lgbm_transform(rows, snapshot.features)
    position = {pair: k for k, pair in enumerate(learned)}
    labels = np.array([position[snapshot.examples[i].label] for i in indices])
    classifier = lgb.LGBMClassifier(
        random_state=seed,
        n_jobs=n_jobs,
        deterministic=True,
        force_row_wise=True,
        verbose=-1,
        **BOOSTER_PARAMS,
    )
    classifier.fit(matrix, labels)
    booster = classifier.booster_
    if booster.num_feature() != transform.width or booster.num_model_per_iteration() != _outputs(len(learned)):
        raise ValueError("Booster shape does not match the transform or classes")
    learned_set = set(learned)
    manifest = {
        "libraries": _libraries(),
        "snapshot_sha256": snapshot.sha256,
        "taxonomy_sha256": digest(snapshot.taxonomy),
        "seed": seed,
        "params": {
            **BOOSTER_PARAMS,
            "objective": "binary" if len(learned) == 2 else "multiclass",
            "text": TEXT_PARAMS,
            "min_frequency": MIN_FREQUENCY,
            "num_threads": 1,
        },
        "unsupported_couples": [list(pair) for pair in taxonomy_pairs(snapshot.taxonomy)[1] if pair not in learned_set],
    }
    return LgbmModel(transform, learned, booster, snapshot.taxonomy, manifest)


def _threshold_sweep(truth: list[tuple[str, str]], predictions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    top = [row["candidates"][0] if row["candidates"] else None for row in predictions]
    sweep = []
    for threshold in THRESHOLDS:
        accepted = [(t, c) for t, c in zip(truth, top, strict=True) if c is not None and c["score"] >= threshold]
        correct = sum((c["macro"], c["submacro"]) == t for t, c in accepted)
        sweep.append(
            {
                "threshold": threshold,
                "coverage": len(accepted) / len(truth),
                "accepted": len(accepted),
                "precision": correct / len(accepted) if accepted else None,
                "errors": len(accepted) - correct,
            }
        )
    return sweep


def _comment_split(snapshot: Snapshot, development: tuple[int, ...], test: tuple[int, ...], correct: list[bool]) -> dict[str, Any]:
    seen = {normalize_comment(snapshot.examples[i].features.get(COMMENT, "")) for i in development}
    novel = [normalize_comment(snapshot.examples[i].features.get(COMMENT, "")) not in seen for i in test]

    def accuracy(flag: bool) -> float | None:
        hits = [ok for ok, is_novel in zip(correct, novel, strict=True) if is_novel is flag]
        return sum(hits) / len(hits) if hits else None

    return {
        "novel_share": sum(novel) / len(test),
        "accuracy_seen_comment": accuracy(False),
        "accuracy_novel_comment": accuracy(True),
        "rows_novel_comment": sum(novel),
    }


def train_lgbm(snapshot: Snapshot, seed: int = 17, n_jobs: int = 1) -> tuple[LgbmModel, dict[str, Any]]:
    """Fit on the development partition with the frozen hyperparameters; test features are read only afterwards."""
    partition = split_snapshot(snapshot, seed)
    started = time.perf_counter()
    model = fit_lgbm(snapshot, partition.development, seed, n_jobs)
    fit_seconds = time.perf_counter() - started
    test_rows = [snapshot.examples[i].features for i in partition.test]
    started = time.perf_counter()
    predictions = model.predict(test_rows)
    predict_seconds = time.perf_counter() - started
    truth = [snapshot.examples[i].label for i in partition.test]
    correct = [
        bool(row["candidates"]) and (row["candidates"][0]["macro"], row["candidates"][0]["submacro"]) == label
        for row, label in zip(predictions, truth, strict=True)
    ]
    learned = set(model.classes)
    report = {
        "algorithm": "lgbm",
        "snapshot_sha256": snapshot.sha256,
        "partition": {
            "protocol": partition.protocol,
            "development_rows": len(partition.development),
            "test_rows": len(partition.test),
            "embargo_rows": len(partition.embargo),
        },
        "params": model.manifest["params"],
        "tuning": "none: frozen hyperparameters",
        "timing_seconds": {"fit": round(fit_seconds, 2), "predict_test": round(predict_seconds, 2)},
        "test": metrics(snapshot, partition.test, predictions),
        "threshold_sweep": _threshold_sweep(truth, predictions),
        "comments": _comment_split(snapshot, partition.development, partition.test, correct),
        "test_rows_with_unlearned_couple": sum(label not in learned for label in truth),
        "unsupported_couples": model.manifest["unsupported_couples"],
        "exclusions": list(snapshot.excluded),
        "technical_duplicates": snapshot.duplicates,
        "limits": [
            "Scores uncalibrated: a threshold is empirical and must be revalidated on data not used to choose the model",
            "Accuracy drops sharply on comments never seen in training",
            "Couples never learned cannot be predicted and are left to the next step",
            "Model fitted on the development partition only; the test partition is not used for fitting",
        ],
    }
    model.manifest["report_sha256"] = digest(report)
    return model, report


def _validate_transform(raw: Any) -> LgbmTransform:
    if not isinstance(raw, dict) or set(raw) != TRANSFORM_KEYS:
        raise ValueError("Invalid transform schema")
    features, columns, categories, infrequent, vocabulary, idf = (
        raw[key] for key in ("features", "columns", "categories", "infrequent", "vocabulary", "idf")
    )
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
        or set(columns) - set(STRUCT_COLUMNS)
        or set(columns) - set(features)
        or len(set(columns)) != len(columns)
    ):
        raise ValueError("Invalid categorical columns")
    if (
        not isinstance(categories, list)
        or not isinstance(infrequent, list)
        or len(categories) != len(columns)
        or len(infrequent) != len(columns)
    ):
        raise ValueError("Invalid categories")
    for frequent, rare in zip(categories, infrequent, strict=True):
        if (
            not isinstance(frequent, list)
            or not isinstance(rare, list)
            or any(not isinstance(value, str) or len(value) > MAX_TEXT for value in frequent + rare)
            or len(set(frequent + rare)) != len(frequent) + len(rare)
            or not frequent + rare
        ):
            raise ValueError("Invalid category vocabulary")
    if (
        not isinstance(vocabulary, dict)
        or len(vocabulary) > MAX_VOCABULARY
        or any(not isinstance(term, str) or len(term) > MAX_TEXT or type(index) is not int for term, index in vocabulary.items())
        or set(vocabulary.values()) != set(range(len(vocabulary)))
        or (vocabulary and COMMENT not in features)
    ):
        raise ValueError("Invalid text vocabulary")
    if (
        not isinstance(idf, list)
        or len(idf) != len(vocabulary)
        or any(type(value) not in {int, float} or not math.isfinite(value) or not 1 <= value <= MAX_IDF for value in idf)
    ):
        raise ValueError("Invalid IDF")
    return LgbmTransform(tuple(columns), categories, infrequent, vocabulary, idf, tuple(features))


def load_lgbm(path: str | Path, root: str | Path, taxonomy: dict[str, Any], max_bytes: int = LGBM_MAX_BYTES) -> LgbmModel:
    """Only load data-only artifacts emitted by this trainer, never pickle/joblib.

    Checksum detects corruption, not authenticity. Caller must trust the root and control artifact
    provenance. Library equality is deliberately fail-closed.
    """
    envelope = parse_json(read_bounded(path, root, max_bytes), max_bytes)
    if not isinstance(envelope, dict) or set(envelope) != {"format", "sha256", "payload"} or envelope["format"] != FORMAT:
        raise ValueError("Incompatible artifact format")
    payload = envelope["payload"]
    if not isinstance(payload, dict) or set(payload) != PAYLOAD_KEYS or digest(payload) != envelope["sha256"]:
        raise ValueError("Invalid artifact checksum/schema")
    taxonomy_pairs(taxonomy)
    if payload["taxonomy"] != taxonomy:
        raise ValueError("Incompatible effective taxonomy")
    manifest = payload["manifest"]
    if not isinstance(manifest, dict) or manifest.get("libraries") != _libraries() or manifest.get("taxonomy_sha256") != digest(taxonomy):
        raise ValueError("Incompatible libraries or taxonomy fingerprint")
    transform = _validate_transform(payload["transform"])
    raw_classes = payload["classes"]
    if (
        not isinstance(raw_classes, list)
        or not 2 <= len(raw_classes) <= MAX_CLASSES
        or any(not isinstance(pair, list) or len(pair) != 2 or any(not isinstance(part, str) for part in pair) for pair in raw_classes)
    ):
        raise ValueError("Invalid classes")
    classes = [(pair[0], pair[1]) for pair in raw_classes]
    allowed = set(taxonomy_pairs(taxonomy)[1])
    if classes != sorted(set(classes)) or set(classes) - allowed:
        raise ValueError("Unknown/dynamic or unsorted class")
    if manifest.get("unsupported_couples") != [list(pair) for pair in sorted(allowed - set(classes))]:
        raise ValueError("Invalid unsupported class coverage")
    if not isinstance(payload["booster"], str):
        raise TypeError("Invalid booster")
    try:
        booster = lgb.Booster(model_str=payload["booster"])
    except lgb.basic.LightGBMError as exc:
        raise ValueError("Invalid booster") from exc
    if booster.num_feature() != transform.width or booster.num_model_per_iteration() != _outputs(len(classes)):
        raise ValueError("Booster width or class count does not match the transform")
    return LgbmModel(transform, classes, booster, taxonomy, manifest)


def save_lgbm(model: LgbmModel, path: str | Path, root: str | Path, max_bytes: int = LGBM_MAX_BYTES) -> int:
    """Offline export, exclusive creation; no registry/promotion or overwrite. Returns the artifact size."""
    base = Path(root).resolve(strict=True)
    target = Path(path)
    if not target.is_absolute():
        target = base / target
    target = target.resolve()
    if not target.is_relative_to(base) or not target.parent.is_dir():
        raise ValueError("Output must be inside existing root")
    content = canonical(model.to_json()).encode("utf-8")
    if len(content) > max_bytes:
        raise ValueError("Artifact exceeds byte limit")
    with target.open("xb") as stream:
        stream.write(content)
    return len(content)


def load_artifact(path: str | Path, root: str | Path, taxonomy: dict[str, Any]) -> Model | LgbmModel:
    """Load a decision-tree or LightGBM artifact, chosen from the envelope ``format``; any other format is refused."""
    envelope = parse_json(read_bounded(path, root, MAX_ARTIFACT_BYTES), MAX_ARTIFACT_BYTES)
    artifact_format = envelope.get("format") if isinstance(envelope, dict) else None
    if artifact_format == FORMAT:
        return load_lgbm(path, root, taxonomy)
    if artifact_format == TREE_FORMAT:
        return load_model(path, root, taxonomy)
    raise ValueError("Incompatible artifact format")

