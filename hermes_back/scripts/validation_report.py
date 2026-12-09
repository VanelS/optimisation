"""Five-sheet sensitive local workbook, with independently checked formula caches."""
from __future__ import annotations
import math
import os
import shutil
import subprocess
from pathlib import Path
import openpyxl
import pandas as pd
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
SHEETS = ["Sources", "Reconciliation Historique", "Comparaison Moteur", "Divergences", "Exclusions"]
def append_data(sheet, values) -> None:
    """Force business strings to text: source content must never become an Excel formula."""
    values = [None if not isinstance(value, (list, dict, tuple)) and pd.isna(value) else value for value in values]
    sheet.append(values)
    for column in range(1, len(values) + 1):
        cell = sheet.cell(row=sheet._current_row, column=column)
        if isinstance(cell.value, str):
            cell.data_type = "s"
def append_frame(sheet, frame: pd.DataFrame) -> None:
    append_data(sheet, list(frame.columns))
    for values in frame.itertuples(index=False, name=None):
        append_data(sheet, values)
def add_formula(sheet, coordinate: str, expression: str, expected: float, expectations: dict) -> None:
    sheet[coordinate] = expression
    sheet[coordinate].font = Font(name="Arial", color="000000")
    expectations[f"{sheet.title}!{coordinate}"] = float(expected)
def flatten_evidence(evidence: dict, prefix: str = ""):
    for key, value in evidence.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            yield from flatten_evidence(value, name)
        elif isinstance(value, list):
            import json
            yield name, json.dumps(value, ensure_ascii=True, allow_nan=False)
        else:
            yield name, value
def history_sheet(sheet, historical: pd.DataFrame, reconciliation: pd.DataFrame, expectations: dict) -> None:
    headers = [
        "Dimension",
        "Indicateur",
        "Compte lignes",
        "Cache STATS",
        "Valeur formule",
        "Ecart",
        "Denominateur",
        "%",
        "Auxiliaire",
        "Cache auxiliaire",
        "Ecart auxiliaire",
    ]
    append_data(sheet, headers)
    lookup = reconciliation.set_index(["dimension", "indicator"])
    positions = {}
    for item in historical.itertuples(index=False):
        key = (item.dimension, item.indicator)
        reference = lookup.loc[key] if key in lookup.index else None
        values = [
            item.dimension,
            item.indicator,
            item.value,
            reference.reference_value if reference is not None else None,
            None,
            None,
            item.denominator,
            None,
            None,
            reference.reference_auxiliary if reference is not None else None,
            None,
        ]
        append_data(sheet, values)
        positions[key] = sheet.max_row
    hierarchy = {
        "FDI": ["Full Auto", "Full Manu", "Full CCC", "Corrected", "Missing final historique"],
        "Corrected": ["Manual Corrected CCC", "Auto Corrected"],
        "Auto Corrected": ["Auto Corrected Manual", "Auto Corrected Manual & CCC", "Auto Corrected CCC"],
        "CCC final": ["Full CCC", "Manual Corrected CCC", "Auto Corrected Manual & CCC", "Auto Corrected CCC"],
        "non Full Auto": ["Full Manu", "Full CCC", "Corrected", "Missing final historique"],
        "DATR final SMC": ["Full Manu", "Auto Corrected Manual"],
    }
    for item in historical.itertuples(index=False):
        row = positions[(item.dimension, item.indicator)]
        def ref(name, dimension=item.dimension):
            return f"E{positions[(dimension, name)]}"
        expression = f"=C{row}"
        if item.indicator in hierarchy:
            expression = "=SUM(" + ",".join(ref(name) for name in hierarchy[item.indicator]) + ")"
        elif item.indicator == "Ecritures":
            expression = "=" + ref("FDI") + "+" + ref("Not FDI")
        elif item.indicator == "FDI check":
            expression = "=" + ref("FDI")
        elif item.indicator == "CCC final / Asked":
            expression = "=IFERROR(" + ref("CCC final") + "/" + ref("CCC Asked") + ",0)"
        add_formula(sheet, f"E{row}", expression, item.value, expectations)
        key = (item.dimension, item.indicator)
        if key in lookup.index:
            add_formula(sheet, f"F{row}", f"=E{row}-D{row}", lookup.loc[key].value_delta, expectations)
        if not pd.isna(item.percentage):
            numerator = (
                ref("CCC final")
                if item.indicator == "CCC final / Asked"
                else ref("Missing final historique")
                if item.indicator == "FDI check"
                else f"E{row}"
            )
            add_formula(sheet, f"H{row}", f"=IFERROR({numerator}/G{row},0)", item.percentage, expectations)
            sheet[f"H{row}"].number_format = "0.0%"
        if not pd.isna(item.auxiliary):
            expression = "=" + ref("CCC final") + "-" + ref("CCC Asked") if item.indicator == "CCC final" else f"=H{row}"
            add_formula(sheet, f"I{row}", expression, item.auxiliary, expectations)
            if key in lookup.index:
                add_formula(sheet, f"K{row}", f"=I{row}-J{row}", lookup.loc[key].auxiliary_delta, expectations)
def comparison_sheet(sheet, metrics: pd.DataFrame, expectations: dict) -> None:
    headers = [
        "Phase",
        "Dimension",
        "Strate",
        "Groupe",
        "Population",
        "Accords",
        "Divergences",
        "% accord",
        "Missing",
        "Conflits",
        "Replis",
        "Reconciliation",
    ]
    append_data(sheet, headers)
    for item in metrics.itertuples(index=False):
        values = [
            item.phase,
            item.dimension,
            item.stratum,
            item.group,
            item.total,
            item.agreement,
            None,
            None,
            item.missing,
            item.conflict,
            item.fallback,
            None,
        ]
        append_data(sheet, values)
        row = sheet.max_row
        add_formula(sheet, f"G{row}", f"=E{row}-F{row}", item.divergence, expectations)
        add_formula(sheet, f"H{row}", f"=IFERROR(F{row}/E{row},0)", item.agreement / item.total if item.total else 0, expectations)
        add_formula(sheet, f"L{row}", f"=F{row}+G{row}-E{row}", 0, expectations)
        sheet[f"H{row}"].number_format = "0.0%"
    for key, group in metrics.groupby(["phase", "dimension", "stratum"], sort=True):
        indices = [index + 2 for index in group.index]
        append_data(sheet, [*key, "TOTAL strate (ne pas additionner les strates)"])
        row = sheet.max_row
        for column, name in (("E", "total"), ("F", "agreement"), ("G", "divergence")):
            add_formula(
                sheet, f"{column}{row}", "=SUM(" + ",".join(f"{column}{index}" for index in indices) + ")", group[name].sum(), expectations
            )
        add_formula(sheet, f"L{row}", f"=F{row}+G{row}-E{row}", 0, expectations)
def create_report(path: Path, evidence: dict, historical, reconciliation, metrics, joined, exclusions) -> dict:
    if path.exists():
        raise FileExistsError("Exclusive report output required")
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name in SHEETS:
        workbook.create_sheet(name)
    expectations = {}
    sources = workbook["Sources"]
    append_data(sources, ["Preuve / source", "Valeur (lecture seule)"])
    for values in flatten_evidence(evidence):
        append_data(sources, values)
    append_data(
        sources,
        [
            "Limites",
            "STATS cached values only; 7612 CCC requests aggregate only. Q1 embedded history is not historical reporting reproduction. Divergence requires business review. No AI, DB, actions, promotion or deployment.",
        ],
    )
    history_sheet(workbook[SHEETS[1]], historical, reconciliation, expectations)
    comparison_sheet(workbook[SHEETS[2]], metrics, expectations)
    mask = (
        ~joined.final_pair_agreement
        | ~joined.computed_pair_agreement
        | joined.rule_conflict
        | joined.categorization_source.eq("PREEXISTING")
    )
    append_frame(workbook["Divergences"], joined.loc[mask])
    append_frame(workbook["Exclusions"], exclusions)
    for sheet in workbook:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(name="Arial", bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="183D52")
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(column)].width = 25 if column > 1 else 32
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if cell.data_type != "f":
                    cell.font = Font(name="Arial", size=10, color="0000A0" if isinstance(cell.value, (int, float)) else "000000")
    workbook.save(path)
    workbook.close()
    return expectations
def verify_formula_caches(path: Path, expectations: dict) -> dict:
    formulas = openpyxl.load_workbook(path, read_only=True, data_only=False)
    caches = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if formulas.sheetnames != SHEETS or caches.sheetnames != SHEETS:
            raise ValueError("Report sheet contract changed")
        seen, errors, missing, mismatches = set(), 0, 0, 0
        for sheet, cache in zip(formulas, caches, strict=True):
            for row, cached_row in zip(sheet.iter_rows(), cache.iter_rows(), strict=True):
                for cell, cached in zip(row, cached_row, strict=True):
                    errors += int(cached.data_type == "e")
                    if cell.data_type != "f":
                        continue
                    key = f"{sheet.title}!{cell.coordinate}"
                    seen.add(key)
                    if cached.value is None:
                        missing += 1
                    elif (
                        key not in expectations
                        or not isinstance(cached.value, (int, float))
                        or not math.isfinite(cached.value)
                        or not math.isfinite(expectations[key])
                        or not math.isclose(cached.value, expectations[key], rel_tol=1e-12, abs_tol=1e-12)
                    ):
                        mismatches += 1
        if seen != set(expectations):
            raise ValueError("Report formula inventory changed")
        return {
            "status": "verified" if not (errors or missing or mismatches) else "blocked",
            "formulas": len(seen),
            "errors": errors,
            "missing_caches": missing,
            "numeric_mismatches": mismatches,
        }
    finally:
        formulas.close()
        caches.close()
def recalculate_report(path: Path, expectations: dict) -> dict:
    failures = []
    if os.name == "nt":
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            excel = None
            book = None
            try:
                excel = win32com.client.DispatchEx("Excel.Application")
                excel.Visible = False
                excel.DisplayAlerts = False
                excel.AskToUpdateLinks = False
                excel.AutomationSecurity = 3
                book = excel.Workbooks.Open(str(path.resolve()), UpdateLinks=0, ReadOnly=False)
                excel.CalculateFullRebuild()
                book.Save()
            finally:
                try:
                    if book is not None:
                        book.Close(SaveChanges=False)
                finally:
                    try:
                        if excel is not None:
                            excel.Quit()
                    finally:
                        pythoncom.CoUninitialize()
            return {"backend": "Excel COM", **verify_formula_caches(path, expectations)}
        except (ImportError, OSError) as error:
            failures.append(type(error).__name__)
        except pythoncom.com_error as error:
            failures.append(type(error).__name__)
    candidates = [shutil.which("soffice"), shutil.which("libreoffice")]
    if os.name == "nt":
        candidates.extend(
            str(Path(os.environ.get(name, "C:/Program Files")) / "LibreOffice/program/soffice.exe")
            for name in ("ProgramFiles", "ProgramFiles(x86)")
        )
    executable = next((candidate for candidate in candidates if candidate and Path(candidate).is_file()), None)
    if executable:
        converted = path.parent / "recalculated"
        converted.mkdir(mode=0o700)
        profile = path.parent / "libreoffice_profile"
        try:
            command = [
                executable,
                "-env:UserInstallation=" + profile.resolve().as_uri(),
                "--headless",
                "--convert-to",
                "xlsx",
                "--outdir",
                str(converted),
                str(path),
            ]
            subprocess.run(command, check=True, capture_output=True, timeout=300)
            recalculated = converted / path.name
            status = verify_formula_caches(recalculated, expectations)
            if status["status"] == "verified":
                os.replace(recalculated, path)
            return {"backend": "LibreOffice", **status}
        except (OSError, subprocess.SubprocessError) as error:
            failures.append(type(error).__name__)
    return {
        "backend": None,
        "status": "blocked",
        "reason": "No working Excel COM or LibreOffice; recalculation not certified",
        "backend_failures": failures,
        **{key: value for key, value in verify_formula_caches(path, expectations).items() if key != "status"},
    }

