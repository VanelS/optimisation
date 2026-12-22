"""Téléversement et interrogation des bases SQLite réelles.

⚠️ Routes `def` et non `async def` : elles dépendent d'une `Session` synchrone et
matérialisent un fichier sur disque. Dans une route `async def`, chacune de ces
opérations bloquerait l'event loop sans lever d'erreur (piège n°7).
"""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.user_profiles import admin
from app.config import settings
from app.core.database import get_db
from app.models.database import DatabaseFile
from app.schemas.sources import DbColumnRead, DbTableRead, SqlColumnRead, SqlQueryRun
from app.schemas.workbooks import (
    DatabaseSummaryRead,
    UploadedDatabaseRead,
    UploadedQueryResultRead,
)
from app.services.readers.sqlite_reader import SqliteLimits, SqliteReadError
from app.services.stores import database_store

# Écran « Chargement de données », réservé aux administrateurs dans le front.
router = APIRouter(prefix="/databases", tags=["bases"], dependencies=[Depends(admin)])

EXTENSIONS_ACCEPTEES = (".sqlite", ".sqlite3", ".db")


def _limits() -> SqliteLimits:
    """Garde-fous issus de la configuration — jamais codés en dur dans le router."""
    return SqliteLimits(
        max_bytes=settings.sqlite_max_bytes,
        timeout_seconds=settings.sql_timeout_seconds,
        max_rows=settings.sql_max_rows,
    )


def _taille_lisible(octets: int) -> str:
    if octets < 1024:
        return f"{octets} o"
    if octets < 1024 * 1024:
        return f"{round(octets / 1024)} Ko"
    return f"{octets / (1024 * 1024):.1f}".replace(".", ",") + " Mo"


def _resume(d: DatabaseFile) -> DatabaseSummaryRead:
    return DatabaseSummaryRead(
        id=d.id,
        fichier=d.filename,
        taille=_taille_lisible(d.size_bytes),
        tables=list(d.table_names),
        uploaded_at=d.uploaded_at,
    )


@router.post("", response_model=DatabaseSummaryRead, status_code=status.HTTP_201_CREATED)
def upload_database(file: UploadFile = File(...), db: Session = Depends(get_db)) -> DatabaseSummaryRead:
    nom = file.filename or "base.sqlite"
    if not nom.lower().endswith(EXTENSIONS_ACCEPTEES):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Format non supporté : seuls .sqlite, .sqlite3 et .db sont acceptés ({nom}).",
        )
    # Lecture par chunks : arrêt dès que la limite SQLite est dépassée,
    # sans charger la totalité du fichier en RAM.
    max_bytes = settings.sqlite_max_bytes
    _CHUNK_SIZE = 256 * 1024  # 256 KB
    chunks: list[bytes] = []
    total_read = 0
    while True:
        chunk = file.file.read(_CHUNK_SIZE)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Fichier trop volumineux (> {total_read // (1024 * 1024)} Mo). Maximum autorisé : {max_bytes // (1024 * 1024)} Mo.",
            )
        chunks.append(chunk)
    contenu = b"".join(chunks)
    try:
        return _resume(database_store.save(db, nom, contenu, _limits()))
    except SqliteReadError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.get("", response_model=list[DatabaseSummaryRead], status_code=status.HTTP_200_OK)
def list_databases(db: Session = Depends(get_db)) -> list[DatabaseSummaryRead]:
    return [_resume(d) for d in database_store.list_all(db)]


@router.get("/{database_id}", response_model=UploadedDatabaseRead, status_code=status.HTTP_200_OK)
def get_database(database_id: str, db: Session = Depends(get_db)) -> UploadedDatabaseRead:
    enregistre = database_store.get(db, database_id)
    if enregistre is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Base introuvable.")
    try:
        schema = database_store.schema(db, database_id, _limits())
    except SqliteReadError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    return UploadedDatabaseRead(
        id=enregistre.id,
        fichier=enregistre.filename,
        taille=_taille_lisible(enregistre.size_bytes),
        tables=[
            DbTableRead(
                nom=t.nom,
                cols=[DbColumnRead(nom=c.nom, type=c.type, cle=c.cle) for c in t.cols],
                lignes=t.lignes,
            )
            for t in (schema.tables if schema else [])
        ],
    )


@router.post("/{database_id}/query", response_model=UploadedQueryResultRead, status_code=status.HTTP_200_OK)
def run_query(database_id: str, payload: SqlQueryRun, db: Session = Depends(get_db)) -> UploadedQueryResultRead:
    """Exécute une requête de **lecture**.

    Tout refus — écriture, instructions multiples, délai dépassé, erreur de syntaxe —
    ressort en 422 avec le motif exact : c'est ce que l'IHM affiche sous l'éditeur.
    """
    if database_store.get(db, database_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Base introuvable.")
    try:
        resultat = database_store.query(db, database_id, payload.sql, _limits())
    except SqliteReadError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    if resultat is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Résultat de requête inattendu (None).")
    return UploadedQueryResultRead(
        colonnes=[SqlColumnRead(nom=c.nom, type=c.type) for c in resultat.colonnes],
        lignes=resultat.lignes,
        duree_ms=resultat.duree_ms,
        tronque=resultat.tronque,
    )


@router.delete("/{database_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_database(database_id: str, db: Session = Depends(get_db)) -> None:
    if not database_store.delete(db, database_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Base introuvable.")
