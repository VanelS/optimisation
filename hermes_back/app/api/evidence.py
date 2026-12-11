"""Pièces jointes (evidences) par contrôle : `data/evidence/{control_id}/`.

Chaque contrôle dispose de son propre sous-répertoire sous `data/evidence/`.
Les fichiers sont uploadés, listés, téléchargés et supprimés via ces quatre endpoints.
Le périmètre est strictement isolé du répertoire `data/inputs/` (sources d'exécution).
"""

import errno
import logging
import mimetypes
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import AppContext, context
from app.api.schemas import EvidenceFileRead, EvidenceListResponse, EvidenceTextRead
from app.core.database import get_connection
from app.core.utils_io import InvalidIdentifierError, PathOutsideScopeError, confine, validate_identifier
from app.services import evidence_text as evidence_reader
from app.services.auth.security import get_current_user
from app.services.history_store import append_event, occurrence_id

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/controls/{control_id}/evidence",
    tags=["pièces jointes"],
    dependencies=[Depends(get_current_user)],
)

Context = Annotated[AppContext, Depends(context)]

# .eml et .txt : un courriel ou une note qui explique un résultat (NXHMD75-3142).
EVIDENCE_SUFFIXES = frozenset({".xlsx", ".xlsm", ".csv", ".pdf", ".eml", ".txt"})
MAX_EVIDENCE_MB = 25.0

# Nom de fichier sûr : mêmes règles que inputs.py (whitelist, pas de blacklist)
_SAFE_NAME = re.compile(r"^[\w\-. ()\[\]]+$")

_CONTENT_TYPE_MAP: dict[str, str] = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".csv": "text/csv",
    ".pdf": "application/pdf",
    ".eml": "message/rfc822",
    ".txt": "text/plain",
}


def _evidence_dir(ctx: AppContext, control_id: str) -> Path:
    """Résout et confine `data/evidence/{control_id}/`.

    Même schéma de protection que `control_store.control_directory()` :
    `validate_identifier` garantit la forme, `confine` garantit que le chemin
    résolu reste sous la racine evidence même en présence de liens symboliques.
    """
    try:
        validate_identifier(control_id, field="control_id")
        return confine(ctx.evidence_root, control_id)
    except InvalidIdentifierError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except PathOutsideScopeError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


def _resolve_filename(evidence_dir: Path, filename: str) -> Path:
    """Valide `filename` (regex + confinement) et renvoie le chemin absolu.

    Applique deux couches de défense contre la traversée de chemin :
    1. Expression régulière whitelist : exclut `/`, `..`, caractères de contrôle.
    2. `confine` : vérifie que le chemin RÉSOLU reste sous `evidence_dir`.

    Le nom est normalisé (suffixe en minuscules, stem seul validé) et c'est le nom
    NORMALISÉ qui est passé à `confine` — ainsi le nom validé correspond toujours
    exactement au nom stocké sur disque (pas de dérive trailing-dot sous Windows).
    """
    p = Path(filename)
    stem = p.stem
    suffix = p.suffix.lower()

    # stem vide (e.g. ".xlsx") ou contenant des caractères dangereux
    if not stem or not _SAFE_NAME.match(stem):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Le nom de fichier contient des caractères non autorisés.",
        )
    if suffix not in EVIDENCE_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Extension {suffix!r} non acceptée. Formats : {', '.join(sorted(EVIDENCE_SUFFIXES))}.",
        )
    # Normalise : stem + suffixe minuscule → nom canonique utilisé en stockage
    safe_name = stem + suffix
    try:
        return confine(evidence_dir, safe_name)
    except PathOutsideScopeError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


def _describe(path: Path) -> dict[str, Any]:
    """Nom, taille, date de modification et type de contenu."""
    stat = path.stat()
    suffix = path.suffix.lower().lstrip(".")
    return {
        "name": path.name,
        "size": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec="seconds"),
        "content_type": suffix,
    }


@router.get("", response_model=EvidenceListResponse, status_code=status.HTTP_200_OK)
def list_evidence(ctx: Context, control_id: str) -> dict[str, Any]:
    """Liste les pièces jointes d'un contrôle, du plus récent au plus ancien."""
    evidence_dir = _evidence_dir(ctx, control_id)
    if not evidence_dir.is_dir():
        return {"files": [], "total_size": 0}
    files = sorted(
        (_describe(p) for p in evidence_dir.iterdir() if p.is_file() and p.suffix.lower() in EVIDENCE_SUFFIXES),
        key=lambda e: str(e["modified_at"]),
        reverse=True,
    )
    total_size = sum(f["size"] for f in files)
    return {"files": files, "total_size": total_size}


@router.post("", response_model=EvidenceFileRead, status_code=status.HTTP_201_CREATED)
async def upload_evidence(
    ctx: Context, control_id: str, file: Annotated[UploadFile, File()], current_user: Annotated[dict, Depends(get_current_user)]
) -> dict[str, Any]:
    """Upload multipart d'une pièce jointe dans `data/evidence/{control_id}/`.

    Vérifications : extension acceptée, nom sûr, taille ≤ 25 Mo.
    En cas de doublon, le fichier est renommé avec un suffixe numérique.
    """
    filename = (file.filename or "").strip()
    if not filename:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nom de fichier manquant.")

    suffix = Path(filename).suffix.lower()
    if suffix not in EVIDENCE_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Extension {suffix!r} non acceptée. Formats : {', '.join(sorted(EVIDENCE_SUFFIXES))}.",
        )

    stem = Path(filename).stem
    if not _SAFE_NAME.match(stem):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Le nom de fichier contient des caractères non autorisés.",
        )

    max_bytes = int(MAX_EVIDENCE_MB * 1024 * 1024)
    _CHUNK_SIZE = 256 * 1024  # 256 KB

    evidence_dir = _evidence_dir(ctx, control_id)
    evidence_dir.mkdir(parents=True, exist_ok=True)

    # Normalise the filename (lowercase suffix) to match _resolve_filename behaviour.
    safe_filename = stem + suffix

    # --- Stream directly to a temp file (avoids holding the full file in RAM) ---
    tmp_fd, tmp_path = tempfile.mkstemp(dir=evidence_dir, prefix=".tmp_upload_")
    total_written = 0
    try:
        with os.fdopen(tmp_fd, "wb") as tmp_file:
            while True:
                chunk = await file.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=f"Fichier trop volumineux (> {MAX_EVIDENCE_MB} Mo). Maximum : {MAX_EVIDENCE_MB} Mo.",
                    )
                tmp_file.write(chunk)
    except Exception:
        # Clean up the temp file on any error (size exceeded, I/O error, etc.)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    # --- Atomically claim a unique destination (TOCTOU-safe via O_CREAT|O_EXCL) ---
    dest: Path | None = None
    for attempt in range(1000):
        candidate = evidence_dir / safe_filename if attempt == 0 else evidence_dir / f"{stem}_{attempt}{suffix}"
        try:
            fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            dest = candidate
            break
        except FileExistsError:
            continue
    if dest is None:
        os.unlink(tmp_path)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Impossible de trouver un nom de fichier disponible après 1000 tentatives.",
        )

    # --- Move temp file to final destination atomically ---
    try:
        os.replace(tmp_path, str(dest))
    except OSError as exc:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        if exc.errno == errno.ENOSPC:
            logger.error("Espace disque insuffisant lors de l'upload de %s (contrôle %s)", filename, control_id)
            raise HTTPException(
                status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                detail="Espace disque insuffisant sur le serveur. Contactez l'administrateur.",
            ) from exc
        raise

    logger.info("Pièce jointe uploadée : %s → %s (%d octets)", control_id, dest.name, total_written)
    result = _describe(dest)
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="evidence_uploaded",
        description="Pièce jointe ajoutée",
        result="succeeded",
        user=current_user,
        operation_id=occurrence_id(control_id, "evidence", dest.name, "uploaded"),
        metadata={"filename": dest.name, "size": result["size"]},
    )
    conn.commit()
    return result


@router.get("/{filename}/text", response_model=EvidenceTextRead, status_code=status.HTTP_200_OK)
def evidence_text(ctx: Context, control_id: str, filename: str) -> dict[str, Any]:
    """Le texte d'une pièce jointe, pour la donner en contexte à l'assistant.

    Coupé à `MAX_CHARS` caractères (`truncated` le signale). Un document illisible est
    une erreur, jamais un texte vide : l'utilisateur doit savoir qu'il n'a pas été lu.
    """
    path = _resolve_filename(_evidence_dir(ctx, control_id), filename)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Fichier introuvable : {filename!r}.")
    try:
        text = evidence_reader.extract(path).strip()
    except Exception as exc:  # noqa: BLE001 — classeur ou PDF corrompu, protégé, etc.
        logger.warning("Pièce jointe illisible : %s / %s (%s)", control_id, path.name, exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Le contenu de {path.name} ne peut pas être lu."
        ) from exc
    limit = evidence_reader.MAX_CHARS
    return {"name": path.name, "text": text[:limit], "truncated": len(text) > limit}


@router.get("/{filename}", status_code=status.HTTP_200_OK)
def download_evidence(
    ctx: Context, control_id: str, filename: str, current_user: Annotated[dict, Depends(get_current_user)]
) -> FileResponse:
    """Télécharge une pièce jointe par son nom exact."""
    evidence_dir = _evidence_dir(ctx, control_id)
    path = _resolve_filename(evidence_dir, filename)

    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Fichier introuvable : {filename!r}.")

    suffix = path.suffix.lower()
    media_type = _CONTENT_TYPE_MAP.get(suffix) or mimetypes.types_map.get(suffix, "application/octet-stream")
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="evidence_downloaded",
        description="Pièce jointe fournie",
        result="succeeded",
        user=current_user,
        operation_id=occurrence_id(control_id, "evidence", path.name, "downloaded"),
        metadata={"filename": path.name},
    )
    conn.commit()
    return FileResponse(path=path, media_type=media_type, filename=path.name)


@router.delete("/{filename}", status_code=status.HTTP_204_NO_CONTENT)
def delete_evidence(ctx: Context, control_id: str, filename: str, current_user: Annotated[dict, Depends(get_current_user)]) -> None:
    """Supprime une pièce jointe par son nom exact."""
    evidence_dir = _evidence_dir(ctx, control_id)
    path = _resolve_filename(evidence_dir, filename)

    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Fichier introuvable : {filename!r}.")

    path.unlink()
    logger.info("Pièce jointe supprimée : %s → %s", control_id, filename)
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="evidence_deleted",
        description="Pièce jointe supprimée",
        result="succeeded",
        user=current_user,
        operation_id=occurrence_id(control_id, "evidence", path.name, "deleted"),
        metadata={"filename": path.name},
    )
    conn.commit()
