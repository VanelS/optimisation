"""Lecture réelle de classeurs .xlsx.

Le service ne prend que des **octets** et ne connaît ni le disque, ni la base, ni HTTP.
C'est ce qui le rend testable sur de vrais classeurs construits à la volée, sans fixture
binaire ni `mock.patch` (GEMINI.md, DIP).

Ce module ne sert que les classeurs réellement téléversés par les utilisateurs.
"""
from __future__ import annotations
import datetime as _dt
import re
import zipfile
from dataclasses import dataclass
from io import BytesIO
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
CellValue = int | float | str
class ExcelReadError(ValueError):
    """Classeur illisible ou hors des limites acceptées. Traduit en 422 par le router."""
@dataclass(frozen=True)
class ExcelLimits:
    """Garde-fous, injectés plutôt que codés en dur — les tests en passent de minuscules."""
    max_bytes: int = 10 * 1024 * 1024
    max_cells: int = 500_000
    max_sheets: int = 50
DEFAULT_LIMITS = ExcelLimits()
@dataclass(frozen=True)
class ParsedSheet:
    nom: str
    rows: list[list[CellValue]]
@dataclass(frozen=True)
class ParsedWorkbook:
    feuilles: list[ParsedSheet]
    @property
    def cell_count(self) -> int:
        return sum(len(r) for f in self.feuilles for r in f.rows)
def _normalise(v: object) -> CellValue:
    """Une cellule vide vaut `''`, jamais `None` — c'est le contrat du modèle TypeScript."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, _dt.datetime):
        return v.date().isoformat() if v.time() == _dt.time(0, 0) else v.isoformat(sep=" ")
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, _dt.time):
        return v.isoformat(timespec="minutes")
    if isinstance(v, (int, float)):
        return v
    return str(v)
def read(data: bytes, limits: ExcelLimits = DEFAULT_LIMITS) -> ParsedWorkbook:
    """Parse les octets d'un .xlsx. Lève `ExcelReadError` sur tout classeur inexploitable."""
    if len(data) > limits.max_bytes:
        raise ExcelReadError(f"Fichier trop volumineux : {len(data)} octets pour un maximum de {limits.max_bytes}.")
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError) as exc:
        raise ExcelReadError("Le fichier n'est pas un classeur Excel lisible.") from exc
    try:
        if len(wb.sheetnames) > limits.max_sheets:
            raise ExcelReadError(f"Classeur à {len(wb.sheetnames)} feuilles, maximum {limits.max_sheets}.")
        feuilles: list[ParsedSheet] = []
        total = 0
        for nom in wb.sheetnames:
            ws = wb[nom]
            brut = [[_normalise(c) for c in ligne] for ligne in ws.iter_rows(values_only=True)]
            largeur = max((len(r) for r in brut), default=0)
            rows = [r + [""] * (largeur - len(r)) for r in brut]
            total += sum(len(r) for r in rows)
            if total > limits.max_cells:
                raise ExcelReadError(f"Classeur trop large : plus de {limits.max_cells} cellules.")
            feuilles.append(ParsedSheet(nom=nom, rows=rows))
        return ParsedWorkbook(feuilles=feuilles)
    finally:
        wb.close()
def col_letter(index: int) -> str:
    n, s = index, ""
    while True:
        s = chr(65 + (n % 26)) + s
        n = n // 26 - 1
        if n < 0:
            return s
def col_index(lettres: str) -> int:
    """Lettre de colonne → indice 0-based, Inverse exact de `col_letter`."""
    n = 0
    for ch in lettres.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1
_PLAGE = re.compile(r"^\s*([A-Za-z]+)(\d+)\s*:\s*([A-Za-z]+)(\d+)\s*$")
def parse_range(valeur: str | None) -> tuple[int, int, int, int] | None:
    """Notation A1 → `(r1, c1, r2, c2)` en indices 0-based, bornes normalisées."""
    m = _PLAGE.match(valeur or "")
    if not m:
        return None
    c1, c2 = col_index(m.group(1)), col_index(m.group(3))
    r1, r2 = int(m.group(2)) - 1, int(m.group(4)) - 1
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)
def detect_range(rows: list[list[CellValue]]) -> str | None:
    """Repère le tableau principal d'une feuille et retourne sa plage en notation A1."""
    def vide(v: CellValue) -> bool:
        return v == "" or v is None
    def remplies(ligne: list[CellValue]) -> int:
        return sum(1 for v in ligne if not vide(v))
    entete = None
    for i, ligne in enumerate(rows):
        suivante = rows[i + 1] if i + 1 < len(rows) else []
        if remplies(ligne) >= 2 and remplies(suivante) >= 2:
            entete = i
            break
    if entete is None:
        return None
    ligne_entete = rows[entete]
    c1 = next((i for i, v in enumerate(ligne_entete) if not vide(v)), None)
    if c1 is None:
        return None
    c2 = c1
    while c2 + 1 < len(ligne_entete) and not vide(ligne_entete[c2 + 1]):
        c2 += 1
    r2 = entete
    for i in range(entete + 1, len(rows)):
        if any(not vide(v) for v in rows[i][c1 : c2 + 1]):
            r2 = i
        else:
            break
    return f"{col_letter(c1)}{entete + 1}:{col_letter(c2)}{r2 + 1}"
