"""First lines of an uploaded source, to check how it will be read before launching a run.

Reads as little as possible: a CSV is decoded from its first bytes only (a source can weigh 500 MB);
an Excel sheet is read row by row and the reading stops after the preview rows. Values are returned
as text, exactly as the ingestion would see them before any typing.
"""

import csv
import io
from pathlib import Path
from typing import Any

PREVIEW_ROWS = 20
CSV_SAMPLE_BYTES = 256 * 1024
SEPARATORS = (",", ";", "\t", "|")
EXCEL_SUFFIXES = (".xlsx", ".xlsm")


class SourcePreviewError(ValueError):
    """The file cannot be previewed (unreadable, unsupported)."""


def detect_separator(sample: str) -> str | None:
    """The separator that splits the first lines into the same number of columns (≥ 2), else None."""
    lines = [line for line in sample.splitlines()[:20] if line.strip()]
    if len(lines) > 1:
        lines = lines[:-1] if not sample.endswith(("\n", "\r")) else lines  # the last line may be cut by the sample
    best: tuple[int, str] | None = None
    for separator in SEPARATORS:
        counts = {len(row) for row in csv.reader(lines, delimiter=separator)}
        if len(counts) == 1 and (width := counts.pop()) >= 2 and (best is None or width > best[0]):
            best = (width, separator)
    return best[1] if best else None


def _text(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def preview_csv(path: Path, *, separator: str | None, encoding: str, default_separator: str = ",") -> dict[str, Any]:
    with path.open("rb") as handle:
        raw = handle.read(CSV_SAMPLE_BYTES)
    try:
        sample = raw.decode(encoding)
    except UnicodeDecodeError as error:
        raise SourcePreviewError(f"Le fichier ne se lit pas en {encoding} : choisissez un autre encodage.") from error
    except LookupError as error:
        raise SourcePreviewError(f"Encodage inconnu : {encoding}.") from error
    detected = detect_separator(sample)
    used = separator or detected or default_separator
    complete = len(raw) < CSV_SAMPLE_BYTES
    lines = sample.splitlines()
    if not complete and lines:
        lines = lines[:-1]  # cut line: never shown as data
    rows = list(csv.reader(io.StringIO("\n".join(lines[: PREVIEW_ROWS + 2])), delimiter=used))
    header = [str(cell) for cell in rows[0]] if rows else []
    body = [[cell or None for cell in row] for row in rows[1 : PREVIEW_ROWS + 1]]
    return {
        "columns": header,
        "rows": body,
        "separator": used,
        "detected_separator": detected,
        "encoding": encoding,
        "truncated": len(rows) > PREVIEW_ROWS + 1 or not complete,
    }


def preview_excel(path: Path, *, sheet: str | None) -> dict[str, Any]:
    import python_calamine

    try:
        workbook = python_calamine.CalamineWorkbook.from_path(str(path))
        name = sheet if sheet in workbook.sheet_names else workbook.sheet_names[0]
        rows: list[list[str | None]] = []
        for row in workbook.get_sheet_by_name(name).iter_rows():
            rows.append([_text(cell) for cell in row])
            if len(rows) > PREVIEW_ROWS + 1:
                break
    except Exception as error:  # noqa: BLE001 — calamine raises its own types for every broken workbook
        raise SourcePreviewError(f"Impossible de lire le classeur : {error}") from error
    header = [cell or "" for cell in rows[0]] if rows else []
    return {
        "columns": header,
        "rows": rows[1 : PREVIEW_ROWS + 1],
        "sheet": name,
        "truncated": len(rows) > PREVIEW_ROWS + 1,
    }


def preview_dset(path: Path) -> dict[str, Any]:
    from app.main_pipeline_control.step1_data_ingestion.easymorph import DsetParseError, read_dset

    try:
        frame = read_dset(path)
    except DsetParseError as error:
        raise SourcePreviewError(f"Fichier .dset illisible : {error}") from error
    head = frame.head(PREVIEW_ROWS)
    return {
        "columns": [str(c) for c in frame.columns],
        "rows": [[_text(v) for v in row] for row in head.itertuples(index=False, name=None)],
        "truncated": len(frame) > PREVIEW_ROWS,
    }


def preview(path: Path, *, sheet: str | None, separator: str | None, encoding: str, default_separator: str = ",") -> dict[str, Any]:
    """Preview by file suffix (a .xlsb is stored as .csv at upload, so it previews as a CSV)."""
    suffix = path.suffix.lower()
    if suffix in EXCEL_SUFFIXES:
        return {"mode": "xlsx", **preview_excel(path, sheet=sheet)}
    if suffix == ".dset":
        return {"mode": "dset", **preview_dset(path)}
    if suffix == ".csv":
        return {"mode": "csv", **preview_csv(path, separator=separator, encoding=encoding, default_separator=default_separator)}
    raise SourcePreviewError(f"Aperçu indisponible pour les fichiers {suffix or 'sans extension'}.")
