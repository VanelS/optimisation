"""Bounded in-memory correction of text mappings; never mutate an input file."""
import csv
import hashlib
import io
from typing import Any
from zipfile import BadZipFile, ZipFile
import openpyxl
import pandas as pd
from openpyxl.utils import get_column_letter
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    FORMULA_COLUMNS,
    TranspilationError,
    compile_mapping,
)
MAX_FORMULA_LENGTH = 16_000
MAX_DIAGNOSTICS = 100
MAX_ROWS = 100_000
MAX_CELLS = 1_000_000
# 500 Mo par fichier, comme les sources d'une execution ; les plafonds de lignes et de cellules restent la vraie borne.
MAX_MAPPING_BYTES = {".xlsx": 500 * 1024 * 1024, ".csv": 500 * 1024 * 1024}
# Environ dix fois la taille du fichier une fois decompresse (garde-fou contre les archives piegees).
MAX_EXPANDED_BYTES = 5000 * 1024 * 1024
class MappingCorrectionError(ValueError):
    """A mapping is not safely correctable or remains invalid."""
    def __init__(self, message: str, diagnostics: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.diagnostics = diagnostics or []
class MappingDocument:
    """One verified byte snapshot and its actual sheet/row/column coordinates."""
    def __init__(self, data: bytes, suffix: str, source: Any):
        self.data = data
        self.suffix = suffix
        self.source = source
        self.sheet = source.sheet or "Mapping_Categorization_Formula"
        if suffix not in (".csv", ".xlsx"):
            raise MappingCorrectionError("Correction disponible uniquement pour CSV et XLSX sans macros.")
        if len(data) > MAX_MAPPING_BYTES[suffix]:
            raise MappingCorrectionError("Mapping trop volumineux.")
        self.rows = self._read_rows()
        if not self.rows or len(self.rows) > MAX_ROWS or sum(len(row) for row in self.rows) > MAX_CELLS:
            raise MappingCorrectionError("Mapping vide ou limites de lignes/cellules depassees.")
        self.headers = self.rows[0]
        for name in FORMULA_COLUMNS:
            if self.headers.count(name) != 1:
                raise MappingCorrectionError(f"En-tete requis unique : {name}.")
        width = len(self.headers)
        if any(len(row) > width for row in self.rows[1:]):
            raise MappingCorrectionError("Nombre de colonnes incoherent dans le mapping.")
        self.rows = [list(row) + [None] * (width - len(row)) for row in self.rows]
        for row in self.rows[1:]:
            for name in FORMULA_COLUMNS:
                value = row[self.headers.index(name)]
                if value is not None and (not isinstance(value, str) or len(value) > MAX_FORMULA_LENGTH):
                    raise MappingCorrectionError("Les formules doivent etre du texte de longueur bornee.")
    def _check_archive(self) -> None:
        try:
            with ZipFile(io.BytesIO(self.data)) as archive:
                entries = archive.infolist()
                if len(entries) > 2000 or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES:
                    raise MappingCorrectionError("Classeur decompresse trop volumineux.")
                if any("vbaproject" in entry.filename.lower() for entry in entries):
                    raise MappingCorrectionError("Les classeurs a macros ne sont pas preservables.")
        except BadZipFile as error:
            raise MappingCorrectionError("Classeur XLSX illisible.") from error
    def _read_rows(self) -> list[list[Any]]:
        if self.suffix == ".csv":
            try:
                reader = csv.reader(io.StringIO(self.data.decode(self.source.encoding), newline=""), delimiter=self.source.separator)
                rows: list[list[Any]] = []
                cells = 0
                for row in reader:
                    cells += len(row)
                    if len(rows) >= MAX_ROWS or cells > MAX_CELLS:
                        raise MappingCorrectionError("Mapping trop volumineux en lignes/cellules.")
                    rows.append(row)
                return rows
            except (UnicodeError, csv.Error) as error:
                raise MappingCorrectionError("CSV illisible avec les parametres de la source.") from error
        self._check_archive()
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(self.data), read_only=True, data_only=False)
            try:
                sheet_name = self.source.sheet
                resolution = getattr(self.source, "resolution", None)
                if not sheet_name and resolution and resolution.anchor:
                    sheet_name = resolution.anchor.sheet
                sheet = workbook[sheet_name] if sheet_name else workbook.worksheets[0]
                self.sheet = sheet.title
                if sheet.max_row > MAX_ROWS or sheet.max_row * sheet.max_column > MAX_CELLS:
                    raise MappingCorrectionError("Dimensions du mapping trop grandes.")
                return [list(row) for row in sheet.iter_rows(values_only=True)]
            finally:
                workbook.close()
        except (ValueError, KeyError, OSError) as error:
            raise MappingCorrectionError("Classeur ou feuille du mapping illisible.") from error
    def _frame(self, rows: list[list[Any]]) -> pd.DataFrame:
        # Compiler metadata is untrusted input: omit it rather than using it as an address.
        indices = [index for index, name in enumerate(self.headers) if name not in ("_source_row", "_source_sheet")]
        return pd.DataFrame([[row[index] for index in indices] for row in rows[1:]], columns=[self.headers[index] for index in indices])
    def diagnostics(self, rows: list[list[Any]] | None = None) -> list[dict[str, Any]]:
        selected = self.rows if rows is None else rows
        try:
            compiled = compile_mapping(self._frame(selected), sheet_name=self.sheet, strict=True)
        except TranspilationError as error:
            result = []
            for item in error.diagnostics:
                dimension = item["formula_type"]
                column = self.headers.index(FORMULA_COLUMNS[0 if dimension == "macro" else 1])
                cell = f"{get_column_letter(column + 1)}{item['row']}"
                identifier = hashlib.sha256(f"{self.sheet}\0{cell}\0{dimension}".encode()).hexdigest()
                result.append(
                    {
                        **item,
                        "cell": cell,
                        "dimension": dimension,
                        "diagnostic_id": identifier,
                        "original_formula": selected[item["row"] - 1][column],
                    }
                )
            if len(result) > MAX_DIAGNOSTICS:
                raise MappingCorrectionError("Trop d'erreurs : corriger le mapping hors ligne.") from error
            return result
        if not compiled["rules"]:
            raise MappingCorrectionError("Le mapping ne contient aucune regle executable.")
        return []
    def correct(self, corrections: list[dict[str, str]]) -> bytes:
        diagnostics = {item["diagnostic_id"]: item for item in self.diagnostics()}
        identifiers = [item["diagnostic_id"] for item in corrections]
        if not identifiers or len(identifiers) != len(set(identifiers)) or not set(identifiers).issubset(diagnostics):
            raise MappingCorrectionError("Diagnostic inconnu ou duplique.")
        rows = [row.copy() for row in self.rows]
        targets = []
        for correction in corrections:
            formula = correction["formula"]
            if not formula.strip() or len(formula) > MAX_FORMULA_LENGTH:
                raise MappingCorrectionError("Une correction doit contenir une formule non vide de longueur bornee.")
            diagnostic = diagnostics[correction["diagnostic_id"]]
            column = self.headers.index(FORMULA_COLUMNS[0 if diagnostic["dimension"] == "macro" else 1])
            rows[diagnostic["row"] - 1][column] = formula
            targets.append((diagnostic["cell"], formula))
        remaining = self.diagnostics(rows)
        if remaining:
            raise MappingCorrectionError("Le mapping contient encore des formules invalides.", remaining)
        if self.suffix == ".csv":
            output = io.StringIO(newline="")
            csv.writer(output, delimiter=self.source.separator).writerows(rows)
            return output.getvalue().encode(self.source.encoding)
        workbook = openpyxl.load_workbook(io.BytesIO(self.data), data_only=False)
        try:
            for address, formula in targets:
                cell = workbook[self.sheet][address]
                cell.value = formula
                cell.data_type = "s"
            output_bytes = io.BytesIO()
            workbook.save(output_bytes)
            return output_bytes.getvalue()
        finally:
            workbook.close()
