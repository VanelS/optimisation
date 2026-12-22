"""Téléversement et consultation des classeurs réels.
⚠️ Ces routes sont déclarées `def`, pas `async def`. Elles dépendent d'une `Session`
SQLAlchemy synchrone : dans une route `async def`, chaque accès à la base bloquerait
l'event loop et dégraderait tout le service sans lever d'erreur. En `def`,
FastAPI les exécute dans un threadpool.
"""
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session
from app.api.user_profiles import admin
from app.config import settings
from app.core.database import get_db
from app.models.workbook import WorkbookFile
from app.schemas.sources import SheetRead
from app.schemas.workbooks import (
    BatchUploadRead,
    RejectedUploadRead,
    UploadedWorkbookRead,
    WorkbookSummaryRead,
)
from app.services.readers import excel_reader
from app.services.readers.excel_reader import ExcelLimits, ExcelReadError
from app.services.stores import workbook_store
router = APIRouter(
    prefix="/workbooks",
    tags=["classeurs"],
    # Écran « Chargement de données », réservé aux administrateurs dans le front.
    dependencies=[Depends(admin)],
)
EXTENSIONS_ACCEPTEES = (".xlsx", ".xlsm")
def _limits() -> ExcelLimits:
    return ExcelLimits(max_bytes=settings.upload_max_bytes)
def _taille_lisible(octets: int) -> str:
    """« 284 Ko », « 1,9 Mo » — même forme que le bandeau du template."""
    if octets < 1024:
        return f"{octets} o"
    if octets < 1024 * 1024:
        return f"{round(octets / 1024)} Ko"
    return f"{octets / (1024 * 1024):.1f}".replace(".", ",") + " Mo"
def _resume(w: WorkbookFile) -> WorkbookSummaryRead:
    return WorkbookSummaryRead(
        id=w.id,
        fichier=w.filename,
        taille=_taille_lisible(w.size_bytes),
        feuilles=list(w.sheet_names),
        uploaded_at=w.uploaded_at,
    )
@router.post("", response_model=WorkbookSummaryRead, status_code=status.HTTP_201_CREATED)
def upload_workbook(file: UploadFile = File(...), db: Session = Depends(get_db)) -> WorkbookSummaryRead:
    """Téléverse un classeur. 422 si le fichier n'est pas un .xlsx exploitable."""
    nom = file.filename or "classeur.xlsx"
    if not nom.lower().endswith(EXTENSIONS_ACCEPTEES):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Format non supporté : seuls les fichiers .xlsx et .xlsm sont acceptés ({nom}).",
        )
    if file.size and file.size > settings.upload_max_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Fichier trop volumineux : {file.size} octets pour un maximum de {settings.upload_max_bytes}.",
        )
    contenu = file.file.read()
    try:
        enregistre = workbook_store.save(db, filename=nom, content=contenu, limits=_limits())
    except ExcelReadError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return _resume(enregistre)
MAX_FICHIERS_PAR_LOT = 50
@router.post("/batch", response_model=BatchUploadRead, status_code=status.HTTP_207_MULTI_STATUS)
def upload_workbooks(files: list[UploadFile] = File(...), db: Session = Depends(get_db)) -> BatchUploadRead:
    """Téléverse plusieurs classeurs. Les fichiers valides sont conservés.
    **207 systématiquement**, y compris quand tout réussit.
    """
    if len(files) > MAX_FICHIERS_PAR_LOT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{len(files)} fichiers reçus, maximum {MAX_FICHIERS_PAR_LOT} par lot.",
        )
    acceptes: list[WorkbookSummaryRead] = []
    refuses: list[RejectedUploadRead] = []
    for fichier in files:
        nom = fichier.filename or "classeur.xlsx"
        if not nom.lower().endswith(EXTENSIONS_ACCEPTEES):
            refuses.append(RejectedUploadRead(fichier=nom, motif="Format non supporté (.xlsx, .xlsm)."))
            continue
        if fichier.size and fichier.size > settings.upload_max_bytes:
            refuses.append(RejectedUploadRead(fichier=nom, motif=f"Fichier trop volumineux ({fichier.size} octets)."))
            continue
        try:
            acceptes.append(_resume(workbook_store.save(db, nom, fichier.file.read(), _limits())))
        except ExcelReadError as exc:
            refuses.append(RejectedUploadRead(fichier=nom, motif=str(exc)))
    return BatchUploadRead(acceptes=acceptes, refuses=refuses)
@router.get("", response_model=list[WorkbookSummaryRead], status_code=status.HTTP_200_OK)
def list_workbooks(db: Session = Depends(get_db)) -> list[WorkbookSummaryRead]:
    return [_resume(w) for w in workbook_store.list_all(db)]
@router.get("/{workbook_id}", response_model=UploadedWorkbookRead, status_code=status.HTTP_200_OK)
def get_workbook(workbook_id: str, db: Session = Depends(get_db)) -> UploadedWorkbookRead:
    enregistre = workbook_store.get(db, workbook_id)
    if enregistre is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Classeur introuvable.")
    parsed = excel_reader.read(enregistre.content, _limits())
    return UploadedWorkbookRead(
        id=enregistre.id,
        fichier=enregistre.filename,
        taille=_taille_lisible(enregistre.size_bytes),
        feuilles=[SheetRead(nom=f.nom, rows=f.rows) for f in parsed.feuilles],
    )
@router.get("/{workbook_id}/detection", response_model=dict[str, str], status_code=status.HTTP_200_OK)
def get_detection(workbook_id: str, db: Session = Depends(get_db)) -> dict[str, str]:
    """Plage détectée par feuille. Une feuille sans tableau exploitable est absente."""
    plages = workbook_store.detection(db, workbook_id)
    if plages is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Classeur introuvable.")
    return plages
@router.delete("/{workbook_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workbook(workbook_id: str, db: Session = Depends(get_db)) -> None:
    if not workbook_store.delete(db, workbook_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Classeur introuvable.")
