"""Exporteur du SUN_Template.xlsx — implémente IReportExporter."""

from __future__ import annotations

from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.domain.ports import IReportExporter

SUN_COLUMNS = [
    "Section",
    "Service",
    "Entité comptable",
    "Resp. opérationnel",
    "Resp. pôle",
    "Resp. section",
    "Code anomalie",
    "Type anomalie",
    "Description anomalie",
    "Commentaire",
]
ANOMALY_TYPE_LABELS = {
    "STRUCTURE": "Anomalie structurelle",
    "SERVICE": "Anomalie service",
    "UNIT_MGR": "Anomalie Unit Manager",
    "SEC_MGR": "Anomalie Section Manager",
}
HEADER_FILL_COLOR = "1F4E79"
HEADER_FONT_COLOR = "FFFFFF"
ROW_FILL_ODD = "FFFFFF"
ANOMALY_TYPE_COLORS = {
    "STRUCTURE": "FFF2CC",
    "SERVICE": "FCE4D6",
    "UNIT_MGR": "F4CCCC",
    "SEC_MGR": "E6D5F5",
}


class SunExporter(IReportExporter):
    # app"""Génère le SUN_Template.xlsx formaté pour les tickets ServiceNow.  # app"""

    def __init__(self, export_path: Path | None = None) -> None:
        if export_path is None:
            from app.config import settings

            export_path = settings.tmp_exports_path
        self._export_path = export_path

    def export(self, anomalies: list[dict], run_id: str) -> Path:
        self._export_path.mkdir(parents=True, exist_ok=True)
        output = self._export_path / f"{run_id}_sun_template.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Anomalies SUN"

        # En-tête
        header_font = Font(bold=True, color=HEADER_FONT_COLOR, size=11)
        header_fill = PatternFill("solid", fgColor=HEADER_FILL_COLOR)
        header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 30
        for col_idx, col_name in enumerate(SUN_COLUMNS, start=1):
            cell = ws.cell(row=1, column=col_idx, value=col_name)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align
            cell.border = self._thin_border()
        ws.freeze_panes = "A2"

        # Données
        for row_idx, anom in enumerate(anomalies, start=2):
            atype = anom.get("anomaly_type", "")
            row_fill = PatternFill("solid", fgColor=ANOMALY_TYPE_COLORS.get(atype, ROW_FILL_ODD))
            row_data = [
                anom.get("section"),
                anom.get("service"),
                anom.get("accounting_entity"),
                anom.get("unit_manager"),
                None,
                anom.get("section_manager"),
                anom.get("anomaly_code"),
                ANOMALY_TYPE_LABELS.get(atype, atype),
                anom.get("description"),
                None,
            ]
            for col_idx, value in enumerate(row_data, start=1):
                cell = ws.cell(row=row_idx, column=col_idx, value=value)
                cell.fill = row_fill
                cell.border = self._thin_border()
                cell.alignment = Alignment(vertical="center", wrap_text=(col_idx == len(SUN_COLUMNS) - 1))
            ws.row_dimensions[row_idx].height = 18

        # Colonne Commentaire
        comment_col = len(SUN_COLUMNS)
        ws.column_dimensions[get_column_letter(comment_col)].width = 40
        for row_idx in range(2, len(anomalies) + 2):
            ws.cell(row=row_idx, column=comment_col).fill = PatternFill("solid", fgColor="FFFFFF")

        self._auto_width(ws)
        if anomalies:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(SUN_COLUMNS))}{len(anomalies) + 1}"

        # Onglet métadonnées
        ws_meta = wb.create_sheet(title="Métadonnées")
        ws_meta["A1"], ws_meta["B1"] = "Run ID", run_id
        ws_meta["A2"], ws_meta["B2"] = "Nb anomalies", len(anomalies)
        ws_meta["A3"], ws_meta["B3"] = "Généré par", "Fin'sAIght — Contrôle UC-012"
        for cell in ["A1", "A2", "A3"]:
            ws_meta[cell].font = Font(bold=True)

        wb.save(output)
        return output

    @staticmethod
    def _auto_width(ws, min_width: int = 12) -> None:
        for col_cells in ws.columns:
            max_len = min_width
            col_letter = get_column_letter(col_cells[0].column)
            for cell in col_cells:
                if cell.value:
                    max_len = max(max_len, min(len(str(cell.value)), 60))
            ws.column_dimensions[col_letter].width = max_len + 2

    @staticmethod
    def _thin_border() -> Border:
        thin = Side(style="thin", color="CCCCCC")
        return Border(left=thin, right=thin, top=thin, bottom=thin)
