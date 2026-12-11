"""Texte lisible d'une pièce jointe, pour la donner en contexte à l'assistant.

Lecture seule et bornée : au plus ``MAX_CHARS`` caractères par document, pour que
plusieurs pièces tiennent dans le contexte d'une conversation.
"""

from email import policy
from email.parser import BytesParser
from pathlib import Path

MAX_CHARS = 12_000
SUFFIXES = frozenset({".txt", ".csv", ".eml", ".xlsx", ".xlsm", ".pdf"})


def extract(path: Path) -> str:
    """Le texte du document, coupé à un peu plus de ``MAX_CHARS`` (l'appelant tranche)."""
    suffix = path.suffix.lower()
    if suffix in (".txt", ".csv"):
        return _decode(_head(path))
    if suffix == ".eml":
        return _email(path)
    if suffix in (".xlsx", ".xlsm"):
        return _workbook(path)
    if suffix == ".pdf":
        return _pdf(path)
    raise ValueError(f"format non lisible : {suffix}")


def _head(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(MAX_CHARS * 4)


def _decode(raw: bytes) -> str:
    # Un CSV exporté d'Excel en français est en cp1252, pas en UTF-8.
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _email(path: Path) -> str:
    with path.open("rb") as handle:
        message = BytesParser(policy=policy.default).parse(handle)
    headers = [f"{name}: {message[name]}" for name in ("From", "To", "Cc", "Date", "Subject") if message[name]]
    body = message.get_body(preferencelist=("plain", "html"))
    return "\n".join([*headers, "", body.get_content() if body is not None else ""])


def _workbook(path: Path) -> str:
    from openpyxl import load_workbook

    lines: list[str] = []
    size = 0
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            lines.append(f"[{sheet.title}]")
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if cell is None else str(cell) for cell in row]
                if not any(cells):
                    continue
                lines.append(" | ".join(cells))
                size += len(lines[-1])
                if size > MAX_CHARS:
                    return "\n".join(lines)
    finally:
        workbook.close()
    return "\n".join(lines)


def _pdf(path: Path) -> str:
    import pdfplumber

    pages: list[str] = []
    size = 0
    with pdfplumber.open(path) as document:
        for page in document.pages:
            pages.append(page.extract_text() or "")
            size += len(pages[-1])
            if size > MAX_CHARS:
                break
    return "\n\n".join(pages)
