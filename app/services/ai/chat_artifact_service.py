"""Génération locale de livrables bureautiques à partir d'une réponse du chatbot."""

from __future__ import annotations

import html
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

_WORD = re.compile(r"\b(?:word|docx|rapport)\b", re.IGNORECASE)
_PDF = re.compile(r"\bpdf\b", re.IGNORECASE)
_PPTX = re.compile(r"\b(?:pptx|powerpoint|présentation|presentation|diaporama|slides?)\b", re.IGNORECASE)
_MARKDOWN = re.compile(r"^#{1,3}\s+|^[-*]\s+|\*\*|__|`", re.MULTILINE)


def requested_formats(question: str) -> set[str]:
    formats: set[str] = set()
    if _WORD.search(question):
        formats.add("docx")
    if _PDF.search(question):
        formats.add("pdf")
    if _PPTX.search(question):
        formats.add("pptx")
    return formats


def _clean(text: str) -> str:
    return html.unescape(_MARKDOWN.sub("", text)).strip()


def _table_row(line: str) -> list[str]:
    stripped = line.strip().strip("|")
    return [_clean(cell.replace("\\|", "|")) for cell in re.split(r"(?<!\\)\|", stripped)]


def _is_table_separator(line: str, columns: int) -> bool:
    cells = _table_row(line)
    return len(cells) == columns and all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells)


def _set_cell_width(cell, width_twips: int) -> None:
    cell.width = Cm(width_twips / 567)
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_width = tc_pr.find(qn("w:tcW"))
    if tc_width is None:
        tc_width = OxmlElement("w:tcW")
        tc_pr.append(tc_width)
    tc_width.set(qn("w:w"), str(width_twips))
    tc_width.set(qn("w:type"), "dxa")


def _set_cell_margins(cell, top: int = 80, start: int = 120, bottom: int = 80, end: int = 120) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    margins = tc_pr.first_child_found_in("w:tcMar")
    if margins is None:
        margins = OxmlElement("w:tcMar")
        tc_pr.append(margins)
    for tag, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = margins.find(qn(f"w:{tag}"))
        if node is None:
            node = OxmlElement(f"w:{tag}")
            margins.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def _shade_cell(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shading = tc_pr.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        tc_pr.append(shading)
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:fill"), fill)


def _repeat_header(row) -> None:
    row_pr = row._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    row_pr.append(repeat)


def _prevent_row_split(row) -> None:
    row_pr = row._tr.get_or_add_trPr()
    row_pr.append(OxmlElement("w:cantSplit"))


def _column_widths(headers: list[str], rows: list[list[str]], total_twips: int) -> list[int]:
    weights = []
    for index, header in enumerate(headers):
        longest = max([len(header), *(len(row[index]) if index < len(row) else 0 for row in rows)])
        weights.append(min(max(longest, 8), 40))
    total_weight = sum(weights)
    minimum = min(900, total_twips // len(headers))
    widths = [max(minimum, round(total_twips * weight / total_weight)) for weight in weights]
    excess = sum(widths) - total_twips
    while excess > 0:
        widest = max(range(len(widths)), key=widths.__getitem__)
        reducible = widths[widest] - minimum
        reduction = min(excess, reducible)
        if reduction <= 0:
            break
        widths[widest] -= reduction
        excess -= reduction
    widths[-1] += total_twips - sum(widths)
    return widths


def _add_docx_table(document, headers: list[str], rows: list[list[str]]) -> None:
    column_count = len(headers)
    normalized = [(row + [""] * column_count)[:column_count] for row in rows]
    total_twips = 9026  # A4 portrait with approximately 2.5 cm margins.
    widths = _column_widths(headers, normalized, total_twips)
    table = document.add_table(rows=1, cols=column_count)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    table_element = table._tbl
    table_properties = table_element.tblPr
    layout = table_properties.find(qn("w:tblLayout"))
    if layout is None:
        layout = OxmlElement("w:tblLayout")
        table_properties.append(layout)
    layout.set(qn("w:type"), "fixed")
    table_width = table_properties.find(qn("w:tblW"))
    if table_width is not None:
        table_width.set(qn("w:w"), str(total_twips))
        table_width.set(qn("w:type"), "dxa")

    header_row = table.rows[0]
    _repeat_header(header_row)
    _prevent_row_split(header_row)
    for index, value in enumerate(headers):
        cell = header_row.cells[index]
        _set_cell_width(cell, widths[index])
        _set_cell_margins(cell)
        _shade_cell(cell, "2F3C7E")
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        paragraph = cell.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run = paragraph.add_run(value)
        run.bold = True
        run.font.name = "Arial"
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(255, 255, 255)

    for row_index, values in enumerate(normalized):
        row = table.add_row()
        _prevent_row_split(row)
        for column_index, value in enumerate(values):
            cell = row.cells[column_index]
            _set_cell_width(cell, widths[column_index])
            _set_cell_margins(cell)
            if row_index % 2:
                _shade_cell(cell, "F2F4F8")
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(0)
            run = paragraph.add_run(value)
            run.font.name = "Arial"
            run.font.size = Pt(8.5)
    document.add_paragraph()


def _atomic_save(target: Path, save) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.stem}-", suffix=target.suffix, dir=target.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        save(temp)
        if not temp.is_file() or temp.stat().st_size == 0:
            raise ValueError(f"Le fichier {target.name} est vide.")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _docx(path: Path, title: str, answer: str) -> None:
    document = Document()
    document.core_properties.title = title
    document.core_properties.author = "Hermès"
    document.styles["Normal"].font.name = "Arial"
    document.styles["Normal"].font.size = Pt(10.5)
    section = document.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(2.5)
    section.top_margin = Cm(2)
    section.bottom_margin = Cm(2)
    document.add_heading(title, 0)
    document.add_paragraph(datetime.now(UTC).date().isoformat())
    lines = answer.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if "|" in line and index + 1 < len(lines):
            headers = _table_row(line)
            if len(headers) >= 2 and _is_table_separator(lines[index + 1], len(headers)):
                rows: list[list[str]] = []
                index += 2
                while index < len(lines) and "|" in lines[index]:
                    row = _table_row(lines[index])
                    if len(row) != len(headers):
                        break
                    rows.append(row)
                    index += 1
                _add_docx_table(document, headers, rows)
                continue
        if line.startswith("### "):
            document.add_heading(_clean(line[4:]), level=3)
        elif line.startswith("## "):
            document.add_heading(_clean(line[3:]), level=2)
        elif line.startswith("# "):
            document.add_heading(_clean(line[2:]), level=1)
        elif line.startswith(("- ", "* ")):
            document.add_paragraph(_clean(line[2:]), style="List Bullet")
        else:
            document.add_paragraph(_clean(line))
        index += 1
    _atomic_save(path, document.save)
    Document(path)


def _pdf(path: Path, title: str, answer: str) -> None:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as exc:
        raise RuntimeError("La génération PDF requiert reportlab.") from exc

    styles = getSampleStyleSheet()
    table_header_style = ParagraphStyle(
        "TableHeader",
        parent=styles["BodyText"],
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10,
        textColor=colors.white,
    )
    table_cell_style = ParagraphStyle(
        "TableCell",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#1F2937"),
    )
    story = [Paragraph(html.escape(title), styles["Title"]), Spacer(1, 8 * mm)]

    def add_table(headers: list[str], rows: list[list[str]]) -> None:
        column_count = len(headers)
        normalized = [(row + [""] * column_count)[:column_count] for row in rows]
        available_width = A4[0] - 40 * mm
        widths = _column_widths(headers, normalized, 10000)
        column_widths = [available_width * width / 10000 for width in widths]
        data = [
            [Paragraph(html.escape(value), table_header_style) for value in headers],
            *[[Paragraph(html.escape(value), table_cell_style) for value in row] for row in normalized],
        ]
        table = Table(data, colWidths=column_widths, repeatRows=1, hAlign="CENTER")
        commands = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2F3C7E")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        for row_index in range(2, len(data), 2):
            commands.append(("BACKGROUND", (0, row_index), (-1, row_index), colors.HexColor("#F2F4F8")))
        table.setStyle(TableStyle(commands))
        story.extend((KeepTogether([table]), Spacer(1, 4 * mm)))

    lines = answer.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if "|" in line and index + 1 < len(lines):
            headers = _table_row(line)
            if len(headers) >= 2 and _is_table_separator(lines[index + 1], len(headers)):
                rows: list[list[str]] = []
                index += 2
                while index < len(lines) and "|" in lines[index]:
                    row = _table_row(lines[index])
                    if len(row) != len(headers):
                        break
                    rows.append(row)
                    index += 1
                add_table(headers, rows)
                continue
        if line.startswith("### "):
            style = styles["Heading3"]
        elif line.startswith("## "):
            style = styles["Heading2"]
        elif line.startswith("# "):
            style = styles["Heading1"]
        elif line.startswith(("- ", "* ")):
            story.append(Paragraph(f"• {html.escape(_clean(line[2:]))}", styles["BodyText"]))
            story.append(Spacer(1, 1 * mm))
            index += 1
            continue
        else:
            style = styles["BodyText"]
        story.extend((Paragraph(html.escape(_clean(line)), style), Spacer(1, 2 * mm)))
        index += 1

    def save(temp: Path) -> None:
        SimpleDocTemplate(
            str(temp),
            pagesize=A4,
            title=title,
            author="Hermès",
            leftMargin=20 * mm,
            rightMargin=20 * mm,
            topMargin=18 * mm,
            bottomMargin=18 * mm,
        ).build(story)

    _atomic_save(path, save)
    if path.read_bytes()[:4] != b"%PDF":
        raise ValueError("Signature PDF invalide.")


def _pptx(path: Path, title: str, answer: str) -> None:
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor as PptRGBColor
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        from pptx.util import Inches
        from pptx.util import Pt as PptPt
    except ImportError as exc:
        raise RuntimeError("La génération PowerPoint requiert python-pptx.") from exc

    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    title_slide = presentation.slides.add_slide(presentation.slide_layouts[0])
    title_slide.shapes.title.text = title
    title_slide.placeholders[1].text = "Rapport généré par Hermès"

    def add_text_slides(lines: list[str], heading: str) -> None:
        for start in range(0, len(lines), 8):
            slide = presentation.slides.add_slide(presentation.slide_layouts[1])
            slide.shapes.title.text = heading if start == 0 else f"{heading} (suite)"
            frame = slide.placeholders[1].text_frame
            frame.clear()
            for line_index, line in enumerate(lines[start : start + 8]):
                paragraph = frame.paragraphs[0] if line_index == 0 else frame.add_paragraph()
                paragraph.text = line
                paragraph.font.size = PptPt(18)

    def add_table_slide(heading: str, headers: list[str], rows: list[list[str]]) -> None:
        column_count = len(headers)
        normalized = [(row + [""] * column_count)[:column_count] for row in rows]
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = heading
        placeholder = slide.placeholders[1]
        placeholder.element.getparent().remove(placeholder.element)
        table_shape = slide.shapes.add_table(
            len(normalized) + 1,
            column_count,
            Inches(0.55),
            Inches(1.55),
            Inches(12.23),
            Inches(5.35),
        )
        table = table_shape.table
        widths = _column_widths(headers, normalized, 12230)
        for column_index, width in enumerate(widths):
            table.columns[column_index].width = Inches(12.23 * width / 12230)

        font_size = max(8, min(14, 16 - len(normalized) // 3 - max(column_count - 4, 0)))
        values = [headers, *normalized]
        for row_index, row in enumerate(values):
            for column_index, value in enumerate(row):
                cell = table.cell(row_index, column_index)
                cell.text = value
                cell.margin_left = Inches(0.08)
                cell.margin_right = Inches(0.08)
                cell.margin_top = Inches(0.04)
                cell.margin_bottom = Inches(0.04)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.fill.solid()
                cell.fill.fore_color.rgb = (
                    PptRGBColor(47, 60, 126)
                    if row_index == 0
                    else PptRGBColor(242, 244, 248)
                    if row_index % 2 == 0
                    else PptRGBColor(255, 255, 255)
                )
                paragraph = cell.text_frame.paragraphs[0]
                paragraph.alignment = PP_ALIGN.LEFT
                paragraph.font.name = "Arial"
                paragraph.font.size = PptPt(font_size)
                paragraph.font.bold = row_index == 0
                paragraph.font.color.rgb = PptRGBColor(255, 255, 255) if row_index == 0 else PptRGBColor(31, 41, 55)

    lines = answer.splitlines()
    text_lines: list[str] = []
    section_title = "Synthèse"
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if line.startswith("#"):
            cleaned_title = _clean(line)
            if cleaned_title:
                if text_lines:
                    add_text_slides(text_lines, section_title)
                    text_lines = []
                section_title = cleaned_title
            index += 1
            continue
        if "|" in line and index + 1 < len(lines):
            headers = _table_row(line)
            if len(headers) >= 2 and _is_table_separator(lines[index + 1], len(headers)):
                if text_lines:
                    add_text_slides(text_lines, section_title)
                    text_lines = []
                rows: list[list[str]] = []
                index += 2
                while index < len(lines) and "|" in lines[index]:
                    row = _table_row(lines[index])
                    if len(row) != len(headers):
                        break
                    rows.append(row)
                    index += 1
                add_table_slide(section_title, headers, rows)
                continue
        cleaned_line = _clean(line)
        if cleaned_line:
            text_lines.append(cleaned_line)
        index += 1
    if text_lines:
        add_text_slides(text_lines, section_title)
    _atomic_save(path, presentation.save)
    Presentation(path)


def generate_chat_artifacts(directory: Path, run_id: str, question: str, answer: str) -> list[Path]:
    formats = requested_formats(question)
    if not formats:
        return []
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    title = f"Rapport de contrôle {run_id}"
    generated: list[Path] = []
    builders = {"docx": _docx, "pdf": _pdf, "pptx": _pptx}
    for extension in sorted(formats):
        target = directory / f"rapport_controle_{stamp}.{extension}"
        builders[extension](target, title, answer)
        generated.append(target)
    return generated
