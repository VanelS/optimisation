"""Read-only, synchronous historical validation; no engine, logging or source writes."""
from __future__ import annotations
import csv
import hashlib
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
import pandas as pd
from pyxlsb import open_workbook
SOURCE_ROW = "_validation_source_row"
MC = "STATS Recategorization MC"
SMC = "STATS Recategorization SMC"
DEFINITIVE = ("Macro_Category_Definitive", "Submacro_Category_Definitive")
REQUIRED_COLUMNS = ("Key", "Department", MC, SMC, *DEFINITIVE)
SENTINELS = frozenset(("", "missing", "0x17", "\x17", "nan", "none"))
# The dimensions deliberately have different exclusive historical classes.
CLASS_METRICS = {
    "Macro": {
        "Full Auto": "Full Auto",
        "Auto Corrected Manual": "Auto Corrected Manual",
        "Auto Corrected Manual & CCC": "Auto Corrected Manual & CCC",
        "Auto Corrected CCC": "Auto Corrected CCC",
        "Full Corrected CCC": "Full CCC",
    },
    "Sous-macro": {
        "Full Auto": "Full Auto",
        "Full Corrected Manual": "Full Manu",
        "Full Corrected CCC": "Full CCC",
        "Auto Corrected Manual": "Auto Corrected Manual",
        "Manual Corrected CCC": "Manual Corrected CCC",
    },
}
STATS_INDICATORS = {
    2: "Ecritures",
    3: "FDI",
    4: "Full Auto",
    5: "Full Manu",
    6: "Full CCC",
    7: "Corrected",
    8: "Manual Corrected CCC",
    9: "Auto Corrected",
    10: "Auto Corrected Manual",
    11: "Auto Corrected Manual & CCC",
    12: "Auto Corrected CCC",
    13: "CCC Asked",
    14: "CCC final / Asked",
    15: "Missing final historique",
    16: "FDI check",
    17: "CCC final",
}
STATS_LABELS = {
    2: "Nb. Manual Entries",
    3: "Nb. Manual Entries FDI",
    4: "Nb. Categorization Full Auto",
    5: "Nb. Categorization Full Manu",
    6: "Nb. Categorization Full CCC",
    7: "Nb. Categorization Corrected",
    8: "Nb. Manual Corrected CCC",
    9: "Nb. Auto Corrected",
    10: "Nb. Auto Corrected Manual",
    11: "Nb. Auto Corrected Manual & CCC",
    12: "Nb. Auto Corrected CCC",
    13: "Nb. CCC Asked",
    15: "Nb missing remaining",
    16: "Nb. Manual Entries FDI",
    17: "Nb. CCC Asked",
}
PLAN_COUNTS = {
    "Ecritures": (94473, 94473),
    "FDI": (16711, 16711),
    "Not FDI": (77762, 77762),
    "Full Auto": (7002, 7002),
    "Full Manu": (0, 4243),
    "Full CCC": (6, 4565),
    "Corrected": (9703, 901),
    "Manual Corrected CCC": (0, 2),
    "Auto Corrected": (9703, 899),
    "Auto Corrected Manual": (5142, 899),
    "Auto Corrected Manual & CCC": (2, 0),
    "Auto Corrected CCC": (4559, 0),
    "CCC final": (4567, 4567),
    "CCC Asked": (7612, 7612),
    "Missing final historique": (0, 0),
    "non Full Auto": (9709, 9709),
}
class ValidationHistoryError(ValueError):
    """Invalid input or historical invariant, without individual business data."""
def verify_source(path: str | Path, expected_sha256: str) -> dict:
    """Verify an explicitly selected file against its required SHA-256."""
    source = Path(path)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValidationHistoryError("Expected SHA-256 must contain 64 hexadecimal characters")
    if not source.is_file():
        raise ValidationHistoryError("Source path must identify an existing file")
    with source.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected_sha256.lower():
        raise ValidationHistoryError("Source SHA-256 changed; validation refused")
    return {"path": str(source.resolve()), "sha256": actual, "size_bytes": source.stat().st_size}
def _csv_separator(header: str) -> str:
    try:
        return csv.Sniffer().sniff(header, delimiters=";,\t|").delimiter
    except csv.Error:
        raise ValidationHistoryError("Cannot detect CSV separator from the header") from None
def read_od_csv(path: str | Path, expected_sha256: str) -> pd.DataFrame:
    """Read strings without NA inference; source row is record ordinal + 2, not DataFrame index."""
    verify_source(path, expected_sha256)
    try:
        with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
            separator = _csv_separator(stream.readline())
            stream.seek(0)
            headers = next(csv.reader(stream, delimiter=separator))
            if len(headers) != len(set(headers)) or SOURCE_ROW in headers:
                raise ValidationHistoryError("Duplicate or reserved CSV headers")
            stream.seek(0)
            frame = pd.read_csv(stream, sep=separator, dtype=str, keep_default_na=False, na_filter=False, skip_blank_lines=False)
    except (UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError, csv.Error):
        raise ValidationHistoryError("Cannot parse OD CSV") from None
    _require_columns(frame, REQUIRED_COLUMNS)
    frame[SOURCE_ROW] = range(2, len(frame) + 2)
    verify_source(path, expected_sha256)
    return frame
def _require_columns(frame: pd.DataFrame, columns: tuple) -> None:
    if not frame.columns.is_unique or any(column not in frame for column in columns):
        raise ValidationHistoryError("Required validation columns are missing or duplicated")
def _text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()
def prepare_comparable(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return independent comparable/exclusion copies; reject unapproved anomalies."""
    _require_columns(frame, (*REQUIRED_COLUMNS, SOURCE_ROW))
    result = frame.copy(deep=True)
    result["Key"] = result["Key"].fillna("").astype(str)
    empty_key = _text(result["Key"]).eq("")
    if result.loc[~empty_key, "Key"].duplicated().any():
        raise ValidationHistoryError("Duplicate nonempty Key; one-to-one identity required")
    mc, smc = _text(result[MC]), _text(result[SMC])
    if (mc.eq("0x17") ^ smc.eq("0x17")).any():
        raise ValidationHistoryError("Asymmetric 0x17 historical classes")
    double_error = mc.eq("0x17") & smc.eq("0x17")
    excluded = empty_key | double_error
    exclusions = result.loc[excluded].copy()
    # Empty-key rows take precedence so the two exclusion populations are disjoint.
    exclusions["reason"] = empty_key.loc[excluded].map({True: "empty_key", False: "double_0x17"})
    comparable = result.loc[~excluded].copy()
    _validate_classes(comparable)
    return comparable, exclusions
def _validate_classes(frame: pd.DataFrame) -> None:
    fdi = _text(frame["Department"]).eq("FDI")
    for dimension, column, definitive in zip(CLASS_METRICS, (MC, SMC), DEFINITIVE, strict=True):
        classes = _text(frame[column])
        if not classes.isin((*CLASS_METRICS[dimension], "Not FDI")).all():
            raise ValidationHistoryError(f"Unknown historical class in {dimension}")
        if not classes.ne("Not FDI").equals(fdi):
            raise ValidationHistoryError(f"Department / Not FDI mismatch in {dimension}")
        if _text(frame.loc[fdi, definitive]).str.lower().isin(SENTINELS).any():
            raise ValidationHistoryError(f"Invalid FDI definitive sentinel in {dimension}")
def _number(value: object, *, count: bool) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValidationHistoryError("Missing or nonnumeric STATS cached value")
    if count and (value < 0 or value != int(value)):
        raise ValidationHistoryError("STATS count must be a nonnegative integer")
    return int(value) if count else float(value)
def read_stats_reference(path: str | Path, expected_sha256: str) -> pd.DataFrame:
    """Read STATS G/I and F/H caches at rows 2:17 using pyxlsb, never evaluate formulas."""
    verify_source(path, expected_sha256)
    records = []
    with open_workbook(str(path)) as workbook, workbook.get_sheet("STATS") as sheet:
        for row in sheet.rows():
            source_row = row[0].r + 1
            if source_row > 17:
                break
            if source_row not in STATS_INDICATORS:
                continue
            cells = {cell.c: cell.v for cell in row}
            expected_label = STATS_LABELS.get(source_row)
            if expected_label and expected_label not in [cells.get(column) for column in range(1, 5)]:
                raise ValidationHistoryError("STATS layout or aggregate label changed")
            for dimension, value_column, auxiliary_column in (("Macro", 6, 5), ("Sous-macro", 8, 7)):
                value = _number(cells.get(value_column), count=source_row != 14)
                auxiliary = cells.get(auxiliary_column)
                if source_row not in (2, 13, 14):
                    auxiliary = _number(auxiliary, count=False)
                elif auxiliary is not None:
                    raise ValidationHistoryError("Unexpected STATS auxiliary cache")
                records.append(
                    {
                        "dimension": dimension,
                        "stats_row": source_row,
                        "indicator": STATS_INDICATORS[source_row],
                        "reference_value": value,
                        "reference_auxiliary": auxiliary,
                    }
                )
    reference = pd.DataFrame(records)
    _validate_reference(reference)
    verify_source(path, expected_sha256)
    return reference
def _validate_reference(reference: pd.DataFrame) -> None:
    _require_columns(reference, ("dimension", "stats_row", "indicator", "reference_value", "reference_auxiliary"))
    expected = {(dimension, row, indicator) for dimension in CLASS_METRICS for row, indicator in STATS_INDICATORS.items()}
    actual = set(reference[["dimension", "stats_row", "indicator"]].itertuples(index=False, name=None))
    if len(reference) != len(expected) or actual != expected:
        raise ValidationHistoryError("STATS must contain exactly both dimensions at rows 2:17")
    for row in reference.itertuples(index=False):
        _number(row.reference_value, count=row.stats_row != 14)
        if row.stats_row not in (2, 13, 14):
            _number(row.reference_auxiliary, count=False)
        elif not pd.isna(row.reference_auxiliary):
            raise ValidationHistoryError("Unexpected STATS auxiliary cache")
def _dimension_counts(frame: pd.DataFrame, dimension: str, asked: int) -> dict[str, int]:
    column = MC if dimension == "Macro" else SMC
    classes = _text(frame[column]).value_counts()
    counts = dict.fromkeys((*STATS_INDICATORS.values(), "Not FDI", "non Full Auto"), 0)
    for historical_class, metric in CLASS_METRICS[dimension].items():
        counts[metric] = int(classes.get(historical_class, 0))
    counts["Ecritures"] = len(frame)
    counts["Not FDI"] = int(classes.get("Not FDI", 0))
    counts["FDI"] = len(frame) - counts["Not FDI"]
    counts["FDI check"] = counts["FDI"]
    counts["Auto Corrected"] = sum(counts[key] for key in ("Auto Corrected Manual", "Auto Corrected Manual & CCC", "Auto Corrected CCC"))
    counts["Corrected"] = counts["Manual Corrected CCC"] + counts["Auto Corrected"]
    counts["CCC final"] = sum(
        counts[key] for key in ("Full CCC", "Manual Corrected CCC", "Auto Corrected Manual & CCC", "Auto Corrected CCC")
    )
    counts["CCC Asked"] = asked  # Only the aggregate cache establishes requests, never individual classes.
    counts["non Full Auto"] = counts["FDI"] - counts["Full Auto"]
    if sum(counts[key] for key in ("Full Auto", "Full Manu", "Full CCC", "Corrected", "Missing final historique")) != counts["FDI"]:
        raise ValidationHistoryError("Historical exclusive populations do not sum to FDI")
    if dimension == "Sous-macro":
        counts["DATR final SMC"] = counts["Full Manu"] + counts["Auto Corrected Manual"]
    return counts
def _denominator(indicator: str, counts: dict[str, int]) -> int | None:
    if indicator == "FDI":
        return counts["Ecritures"]
    if indicator in ("Manual Corrected CCC", "Auto Corrected"):
        return counts["Corrected"]
    if indicator in ("Auto Corrected Manual", "Auto Corrected Manual & CCC", "Auto Corrected CCC"):
        return counts["Auto Corrected"]
    if indicator == "CCC final / Asked":
        return counts["CCC Asked"]
    if indicator in ("Ecritures", "CCC Asked", "CCC final"):
        return None
    return counts["FDI"]
def _ratio(numerator: int, denominator: int | None) -> float | None:
    return numerator / denominator if denominator else None
def _display_percentage(ratio: float | None) -> int | None:
    if ratio is None:
        return None
    return int((Decimal(str(ratio)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
def compute_history(comparable: pd.DataFrame, stats_reference: pd.DataFrame) -> pd.DataFrame:
    """Recompute counts and denominator-aware fractions; CCC Asked comes only from STATS."""
    validated, exclusions = prepare_comparable(comparable)
    if not exclusions.empty:
        raise ValidationHistoryError("compute_history requires an already comparable population")
    _validate_reference(stats_reference)
    records = []
    for dimension in CLASS_METRICS:
        reference = stats_reference.loc[stats_reference.dimension.eq(dimension)].set_index("indicator")
        asked = int(reference.loc["CCC Asked", "reference_value"])
        counts = _dimension_counts(validated, dimension, asked)
        for indicator, count in counts.items():
            denominator = _denominator(indicator, counts)
            numerator = counts["CCC final"] if indicator == "CCC final / Asked" else count
            ratio = _ratio(numerator, denominator)
            if indicator == "FDI check":
                ratio = _ratio(counts["Missing final historique"], counts["FDI"])
            value = ratio if indicator == "CCC final / Asked" else count
            auxiliary = counts["CCC final"] - asked if indicator == "CCC final" else ratio
            if indicator in ("Ecritures", "CCC Asked", "CCC final / Asked"):
                auxiliary = None
            records.append(
                {
                    "dimension": dimension,
                    "indicator": indicator,
                    "value": value,
                    "denominator": denominator,
                    "percentage": ratio,
                    "display_percentage": _display_percentage(ratio),
                    "auxiliary": auxiliary,
                }
            )
    return pd.DataFrame(records)
def reconcile_history(comparable: pd.DataFrame, stats_reference: pd.DataFrame) -> pd.DataFrame:
    """Return all 32 STATS comparisons, with exact count deltas and cache tolerance 1e-12."""
    history = compute_history(comparable, stats_reference)
    result = stats_reference.merge(history, on=["dimension", "indicator"], validate="one_to_one", how="left")
    result["value_delta"] = result["value"] - result["reference_value"]
    result["auxiliary_delta"] = result["auxiliary"] - result["reference_auxiliary"]
    value_match = result["value_delta"].eq(0) | (result.stats_row.eq(14) & result.value_delta.abs().le(1e-12))
    auxiliary_match = result.auxiliary_delta.abs().le(1e-12) | (result.auxiliary.isna() & result.reference_auxiliary.isna())
    # Undefined zero-denominator percentages must not be silently called a match.
    result["matches"] = value_match & auxiliary_match
    return result
def assert_plan_history(history: pd.DataFrame, exclusions: pd.DataFrame) -> dict:
    """Require every frozen plan count and the disjoint 8 + 1 exclusions."""
    _require_columns(history, ("dimension", "indicator", "value"))
    _require_columns(exclusions, ("reason",))
    if history.duplicated(["dimension", "indicator"]).any():
        raise ValidationHistoryError("Duplicate historical metric")
    values = history.set_index(["dimension", "indicator"])["value"]
    for indicator, expected_counts in PLAN_COUNTS.items():
        for dimension, expected in zip(CLASS_METRICS, expected_counts, strict=True):
            if values.get((dimension, indicator)) != expected:
                raise ValidationHistoryError(f"Frozen plan count mismatch: {dimension} / {indicator}")
    if values.get(("Sous-macro", "DATR final SMC")) != 5142:
        raise ValidationHistoryError("Frozen DATR final SMC count mismatch")
    exclusion_counts = exclusions.reason.value_counts().to_dict()
    if exclusion_counts != {"empty_key": 8, "double_0x17": 1}:
        raise ValidationHistoryError("Frozen plan exclusions mismatch")
    return {"comparable": 94473, "FDI": 16711, "Not FDI": 77762, "exclusions": exclusion_counts}

