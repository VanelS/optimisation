"""Evidence documents read as text, so the assistant can be given them as context."""

from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from app.api import evidence
from app.services import evidence_text


@pytest.fixture
def ctx(tmp_path: Path):
    (tmp_path / "evidence" / "section_setting").mkdir(parents=True)
    return SimpleNamespace(evidence_root=tmp_path / "evidence", db_path=tmp_path / "hermes.db")


def _folder(ctx) -> Path:
    return ctx.evidence_root / "section_setting"


def test_an_email_gives_its_headers_and_its_body(ctx):
    mail = EmailMessage()
    mail["From"], mail["To"], mail["Subject"] = "lea.bernard@hermes.local", "controle@hermes.local", "Changement de manager"
    mail.set_content("La section 2F1 est reprise par Bruna Ferreira à compter du 01/12.")
    (_folder(ctx) / "manager.eml").write_bytes(mail.as_bytes())

    read = evidence.evidence_text(ctx, "section_setting", "manager.eml")

    assert read["name"] == "manager.eml" and read["truncated"] is False
    assert "Subject: Changement de manager" in read["text"]
    assert "reprise par Bruna Ferreira" in read["text"]


def test_a_workbook_gives_its_rows_sheet_by_sheet_and_a_csv_its_lines(ctx):
    with pd.ExcelWriter(_folder(ctx) / "liste.xlsx") as writer:
        pd.DataFrame({"Section": ["2F1"], "Manager": ["Bruna Ferreira"]}).to_excel(writer, sheet_name="Managers", index=False)
    (_folder(ctx) / "liste.csv").write_text("Section;Manager\n2F1;Bruna Ferreira\n", encoding="cp1252")

    workbook = evidence_text.extract(_folder(ctx) / "liste.xlsx")
    assert "[Managers]" in workbook and "2F1 | Bruna Ferreira" in workbook
    assert "2F1;Bruna Ferreira" in evidence_text.extract(_folder(ctx) / "liste.csv")


def test_a_long_document_is_cut_and_says_so(ctx):
    (_folder(ctx) / "long.txt").write_text("a" * (evidence_text.MAX_CHARS + 50), encoding="utf-8")
    read = evidence.evidence_text(ctx, "section_setting", "long.txt")
    assert (len(read["text"]), read["truncated"]) == (evidence_text.MAX_CHARS, True)


def test_a_missing_or_unreadable_document_is_an_error_not_an_empty_text(ctx):
    with pytest.raises(HTTPException) as missing:
        evidence.evidence_text(ctx, "section_setting", "absent.txt")
    assert missing.value.status_code == 404

    (_folder(ctx) / "casse.xlsx").write_bytes(b"not a workbook")
    with pytest.raises(HTTPException) as broken:
        evidence.evidence_text(ctx, "section_setting", "casse.xlsx")
    assert broken.value.status_code == 422
