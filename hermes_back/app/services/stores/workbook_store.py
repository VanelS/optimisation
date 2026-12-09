"""Enregistrement et relecture des classeurs téléversés.

Toutes les fonctions **reçoivent** leur `Session` : le service n'ouvre jamais de connexion
lui-même. C'est ce qui permet aux tests d'utiliser une base en mémoire sans monkeypatch
(GEMINI.md, DIP).
"""
from __future__ import annotations
import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.workbook import WorkbookFile
from app.services.readers import excel_reader
from app.services.readers.excel_reader import ExcelLimits, ParsedWorkbook
def save(
    db: Session,
    filename: str,
    content: bytes,
    limits: ExcelLimits = excel_reader.DEFAULT_LIMITS,
) -> WorkbookFile:
    """Valide puis enregistre le classeur.

    La lecture précède l'écriture : un fichier illisible ne doit rien laisser en base.
    Lève `ExcelReadError`, que le router traduit en 422.
    """
    parsed = excel_reader.read(content, limits)
    enregistre = WorkbookFile(
        id=str(uuid.uuid4()),
        filename=filename,
        size_bytes=len(content),
        content=content,
        sheet_names=[f.nom for f in parsed.feuilles],
    )
    db.add(enregistre)
    db.commit()
    db.refresh(enregistre)
    return enregistre
def list_all(db: Session) -> list[WorkbookFile]:
    """Du plus récent au plus ancien — c'est l'ordre attendu par le sélecteur de l'IHM."""
    stmt = select(WorkbookFile).order_by(WorkbookFile.uploaded_at.desc(), WorkbookFile.id.desc())
    return list(db.execute(stmt).scalars())
def get(db: Session, workbook_id: str) -> WorkbookFile | None:
    return db.get(WorkbookFile, workbook_id)
def parse(db: Session, workbook_id: str) -> ParsedWorkbook | None:
    """Relit le classeur depuis la base. `None` si l'identifiant est inconnu."""
    enregistre = get(db, workbook_id)
    return excel_reader.read(enregistre.content) if enregistre else None
def detection(db: Session, workbook_id: str) -> dict[str, str] | None:
    """Plage détectée par feuille — équivalent calculé de la table `DETECTION` du jeu de démo."""
    parsed = parse(db, workbook_id)
    if parsed is None:
        return None
    plages = {f.nom: excel_reader.detect_range(f.rows) for f in parsed.feuilles}
    return {nom: p for nom, p in plages.items() if p is not None}
def delete(db: Session, workbook_id: str) -> bool:
    """@returns `True` si un classeur a été supprimé, `False` s'il n'existait pas."""
    enregistre = get(db, workbook_id)
    if enregistre is None:
        return False
    db.delete(enregistre)
    db.commit()
    return True
