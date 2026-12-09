"""Extraction de texte depuis un PDF (bytes → str).

Même principe que excel_reader.py : ne prend que des octets,
ne connaît ni le disque ni HTTP.
"""
from io import BytesIO
import pdfplumber
class PdfReadError(ValueError):
    """PDF illisible. Traduit en 422 par le router."""
MAX_PDF_MB = 10.0
def extract_text(data: bytes) -> str:
    """Extrait le texte de toutes les pages du PDF."""
    if len(data) > MAX_PDF_MB * 1_048_576:
        raise PdfReadError(f"PDF trop volumineux (max {MAX_PDF_MB} MB)")
    try:
        with pdfplumber.open(BytesIO(data)) as pdf:
            pages = [page.extract_text() or "" for page in pdf.pages]
        sep = chr(10) + chr(10)
        text = sep.join(pages).strip()
        if not text:
            raise PdfReadError("PDF ne contient pas de texte extractible (image scannée ?)")
        return text
    except PdfReadError:
        raise
    except Exception as exc:
        raise PdfReadError(f"Impossible de lire le PDF : {exc}") from exc
