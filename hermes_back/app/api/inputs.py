"""Catalogue des classeurs déposés dans `data/inputs/` + upload.

`POST /controls/{id}/executions` attend un NOM DE FICHIER par source, pas un upload :
les classeurs sont déposés hors bande, et `data/inputs/` est le seul répertoire que
le backend accepte de lire. Sans cette route, l'interface devrait
demander à l'utilisateur de taper ce nom de mémoire — et une faute de frappe
ressortirait en 422 après coup au lieu d'être impossible.

Upload chunked (§ ERR_CONNECTION_RESET)
---------------------------------------
Les fichiers > 50 MB sont envoyés par le front en morceaux de 5 MB via trois
endpoints dédiés : ``init`` → ``chunk`` × N → ``complete``.  Chaque requête
fait < 6 MB, ce qui contourne la limitation HAProxy ``edge`` TLS qui bufferise
l'intégralité du body en mémoire avant de le transmettre au backend.
"""

import errno
import hashlib
import io
import logging
import re
import shutil
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Annotated, Any

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel
from rapidfuzz import fuzz
from starlette.concurrency import run_in_threadpool

from app.api.deps import AppContext, context
from app.api.schemas import InputFileEntry, InputFileUploaded
from app.core import control_store
from app.core.database import get_connection
from app.core.utils_io import InvalidIdentifierError, PathOutsideScopeError
from app.services.auth.owner_identity import extract_owner_id
from app.services.auth.security import get_current_user
from app.services.history_store import append_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/inputs", tags=["entrées"], dependencies=[Depends(get_current_user)])

# — Upload chunked — registre en mémoire des uploads en cours ————————————
# Clé = upload_id (UUID), valeur = métadonnées de l'upload.
# Le nettoyage se fait à la complétion ou à l'abandon (pas de GC pour l'instant,
# les uploads abandonnés sont purgés au redémarrage du pod).
_active_uploads: dict[str, dict[str, Any]] = {}

# Taille maximale d'un chunk individuel : 6 MB (le front envoie 5 MB).
MAX_CHUNK_BYTES = 6 * 1024 * 1024
CHUNK_BYTES = 5 * 1024 * 1024
UPLOAD_NOT_FOUND_DETAIL = "Upload inconnu ou expiré. Recommencez l'upload depuis le début ; la reprise après redémarrage est indisponible."

Context = Annotated[AppContext, Depends(context)]

# Ce que sait lire l'ingestion : xlsx, xlsm, csv et dset (EasyMorph).
# Le .dset est converti à la volée par le DsetDataSource.
READABLE_SUFFIXES = frozenset({".xlsx", ".xlsm", ".xlsb", ".csv", ".dset"})

# Limite unique de 500 MB par fichier source, quel que soit le format (demande
# utilisateur du 2026-12-18 : les sources OD réelles dépassent les anciens plafonds
# de 3 MB en .xlsx/.xlsm, 100 MB en .xlsb et 300 MB en .csv/.dset).
# Attention : python-calamine charge un .xlsx/.xlsm entièrement en RAM, et un .xlsb
# est lu en RAM pour être converti en .csv ; un fichier de 500 MB demande donc
# plusieurs Go de mémoire au pod. Les .csv et .dset restent écrits en streaming.
MAX_UPLOAD_MB_EXCEL = 500
MAX_UPLOAD_MB_XLSB = 500
MAX_UPLOAD_MB_OTHER = 500
# Un .xlsb de 500 MB se décompresse en un .csv plus gros : ce plafond borne le
# fichier converti sans annuler la limite d'upload.
MAX_CONVERTED_CSV_MB = 2048
EXCEL_SUFFIXES = frozenset({".xlsx", ".xlsm", ".xlsb"})

_SAFE_NAME = re.compile(r"^[\w\-. ()\[\]]+$")


@router.get("", response_model=list[InputFileEntry], status_code=status.HTTP_200_OK)
def list_inputs(ctx: Context) -> list[dict[str, Any]]:
    """Les classeurs disponibles, du plus récent au plus ancien.

    Le tri met en tête le fichier qu'on vient de déposer, c'est-à-dire celui qu'on
    veut passer dans neuf cas sur dix.

    Aucun sous-répertoire n'est parcouru : le confinement de `POST /executions`
    n'accepte de toute façon qu'un nom simple, et lister ce qu'on ne peut pas
    sélectionner ne ferait qu'égarer.
    """
    root = ctx.inputs_root
    if not root.is_dir():
        return []
    return sorted(
        (_describe(path) for path in root.iterdir() if _is_readable(path)),
        key=lambda entry: str(entry["modified_at"]),
        reverse=True,
    )


@router.post("", response_model=InputFileUploaded, status_code=status.HTTP_201_CREATED)
async def upload_input(
    ctx: Context,
    file: Annotated[UploadFile, File()],
    current_user: Annotated[dict, Depends(get_current_user)],
    sheet: Annotated[str | None, Query(description="Feuille à extraire ; sinon recherche Detail/Détail pour les .xlsb.")] = None,
    control_id: Annotated[str | None, Query(description="Contrôle auquel rattacher explicitement l'import.")] = None,
) -> dict[str, Any]:
    """Upload multipart d'un fichier dans data/inputs/.

    Vérifications : extension, taille max, nom de fichier sûr.
    En cas de doublon, le fichier est renommé avec un suffixe numérique.

    **Fichiers `.xlsb`** : sans `sheet`, recherche de Detail/Détail (exacte puis
    fuzzy). La feuille est extraite et convertie en `.csv` — seul le `.csv`
    est conservé sur disque, la lecture d'une exécution reste donc en streaming.
    """
    await run_in_threadpool(_require_known_control, ctx, control_id)
    filename = (file.filename or "").strip()
    if not filename:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nom de fichier manquant.")

    suffix = Path(filename).suffix.lower()
    if suffix not in READABLE_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Extension {suffix!r} non acceptée. Formats : {', '.join(sorted(READABLE_SUFFIXES))}.",
        )

    stem = Path(filename).stem
    if filename != Path(filename).name or not _SAFE_NAME.fullmatch(stem):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Le nom de fichier contient des caractères non autorisés.",
        )

    # Limite de taille : 500 MB pour tous les formats (voir MAX_UPLOAD_MB_*).
    #   - .xlsb → converti en CSV, jamais chargé par calamine
    #   - .xlsx/.xlsm → chargé en RAM intégralement
    #   - .csv/.dset → streaming
    if suffix == ".xlsb":
        max_mb = MAX_UPLOAD_MB_XLSB
    elif suffix in EXCEL_SUFFIXES:
        max_mb = MAX_UPLOAD_MB_EXCEL
    else:
        max_mb = MAX_UPLOAD_MB_OTHER
    max_bytes = int(max_mb * 1024 * 1024)

    # -- Conversion .xlsb → .csv (doit tout charger en RAM) ------------------
    if suffix == ".xlsb":
        _CHUNK_SIZE = 256 * 1024  # 256 KB
        chunks: list[bytes] = []
        total_read = 0
        while True:
            chunk = await file.read(_CHUNK_SIZE)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Fichier trop volumineux (> {max_mb} MB). Maximum : {max_mb} MB pour les fichiers {suffix}.",
                )
            chunks.append(chunk)
        content = b"".join(chunks)
        if not sheet:
            sheet = await run_in_threadpool(_xlsb_first_sheet, content)
            logger.info("Feuille auto-détectée pour le .xlsb : %r", sheet)
        separator = ";" if control_id == "manual_entries_categorization" else ","
        content, stem = await run_in_threadpool(_xlsb_to_csv, content, sheet, stem, separator)
        if not _SAFE_NAME.fullmatch(stem):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nom de fichier converti non autorisé.")
        if len(content) > MAX_CONVERTED_CSV_MB * 1024 * 1024:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="CSV converti trop volumineux.")
        suffix = ".csv"
        filename = f"{stem}.csv"

        try:
            dest = await run_in_threadpool(_write_unique, ctx.inputs_root, filename, stem, suffix, content)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                logger.error("Espace disque insuffisant lors de l'upload de %s", filename)
                raise HTTPException(
                    status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                    detail="Espace disque insuffisant sur le serveur. Contactez l'administrateur.",
                ) from exc
            raise
        logger.info("Fichier uploadé : %s (%d octets)", dest.name, len(content))
        return _describe(dest)

    # -- xlsx / xlsm : lecture en RAM (calamine les charge intégralement) ------
    if suffix in EXCEL_SUFFIXES:
        _CHUNK_SIZE = 256 * 1024
        chunks = []
        total_read = 0
        while True:
            chunk = await file.read(_CHUNK_SIZE)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Fichier trop volumineux (> {max_mb} MB). Maximum : {max_mb} MB pour les fichiers {suffix}.",
                )
            chunks.append(chunk)
        content = b"".join(chunks)

        try:
            dest = await run_in_threadpool(_write_unique, ctx.inputs_root, filename, stem, suffix, content)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                logger.error("Espace disque insuffisant lors de l'upload de %s", filename)
                raise HTTPException(
                    status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                    detail="Espace disque insuffisant sur le serveur. Contactez l'administrateur.",
                ) from exc
            raise
        logger.info("Fichier uploadé : %s (%d octets)", dest.name, len(content))
        return _describe(dest)

    # -- csv / dset : streaming direct sur disque, sans buffer RAM ------------
    # Pour les gros fichiers (ex: 247 MB), on écrit chunk par chunk sur le PVC
    # sans jamais accumuler le contenu en mémoire.
    dest = await run_in_threadpool(_reserve_unique, ctx.inputs_root, filename, stem, suffix)

    _CHUNK_SIZE = 1024 * 1024  # 1 MB — compromis débit / appels syscall
    total_read = 0
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
    fout = None
    try:
        fout = await run_in_threadpool(tmp_dest.open, "wb")
        while True:
            chunk = await file.read(_CHUNK_SIZE)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                await run_in_threadpool(_discard_partial, fout, tmp_dest)
                fout = None
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Fichier trop volumineux (> {max_mb} MB). Maximum : {max_mb} MB pour les fichiers {suffix}.",
                )
            await run_in_threadpool(fout.write, chunk)
        await run_in_threadpool(_close_and_rename, fout, tmp_dest, dest)
        fout = None
    except OSError as exc:
        await run_in_threadpool(_discard_partial, fout, tmp_dest)
        if exc.errno == errno.ENOSPC:
            logger.error("Espace disque insuffisant lors de l'upload de %s", filename)
            raise HTTPException(
                status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                detail="Espace disque insuffisant sur le serveur. Contactez l'administrateur.",
            ) from exc
        raise
    logger.info("Fichier uploadé (streaming) : %s (%d octets)", dest.name, total_read)
    return await run_in_threadpool(_describe_and_record, ctx, dest, control_id, current_user)


def _write_unique(root: Path, filename: str, stem: str, suffix: str, content: bytes) -> Path:
    """Écrit `content` sous un nom libre de `root` (suffixe numérique en cas de doublon)."""
    dest = _reserve_unique(root, filename, stem, suffix)
    dest.write_bytes(content)
    return dest


def _reserve_unique(root: Path, filename: str, stem: str, suffix: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    dest = root / filename
    counter = 1
    while dest.exists():
        dest = root / f"{stem}_{counter}{suffix}"
        counter += 1
    return dest


def _discard_partial(handle: Any, tmp_dest: Path) -> None:
    if handle is not None:
        handle.close()
    tmp_dest.unlink(missing_ok=True)


def _close_and_rename(handle: Any, tmp_dest: Path, dest: Path) -> None:
    handle.close()
    tmp_dest.rename(dest)


def _describe_and_record(ctx: AppContext, dest: Path, control_id: str | None, user: dict | None) -> dict[str, Any]:
    result = _describe(dest)
    _record_import_history(ctx, result, control_id, user)
    return result


def _xlsb_first_sheet(raw: bytes) -> str:
    """Choisit Detail/Détail exactement, sinon un nom proche (score >= 70).

    Sans candidat unique et non vide, demande une feuille explicite (422).
    Les noms historiques Q-1 sont exclus de la recherche approximative.
    """
    buf = io.BytesIO(raw)
    try:
        xls = pd.ExcelFile(buf, engine="pyxlsb")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Impossible d'ouvrir le fichier .xlsb : {exc}",
        ) from exc

    try:
        sheet_names = [str(name) for name in xls.sheet_names]
        candidates = [name for name in sheet_names if name in {"Detail", "Détail", "detail", "détail"}]
        if not candidates:
            scored = []
            for name in sheet_names:
                normalized = "".join(
                    char for char in unicodedata.normalize("NFKD", name.casefold()) if not unicodedata.combining(char)
                ).strip()
                if re.search(r"q[\s_-]*1(?:\b|_)", normalized):
                    continue
                score = fuzz.ratio("detail", normalized)
                if score >= 70:
                    scored.append((name, score))
            if scored:
                best_score = max(score for _, score in scored)
                candidates = [name for name, score in scored if best_score - score < 5]
        if not candidates:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Feuille Detail/Détail introuvable (seuil fuzzy 70). Précisez sheet. Feuilles : {xls.sheet_names}.",
            )
        if len(candidates) > 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Sélection de feuille ambiguë : {candidates}. Précisez sheet.",
            )
        name = candidates[0]
        try:
            df = pd.read_excel(xls, sheet_name=name, dtype=str, nrows=1, keep_default_na=False)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Impossible de lire la feuille {name!r} du fichier .xlsb : {exc}",
            ) from exc
        if df.empty:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"La feuille {name!r} est vide (0 ligne de données). Précisez sheet.",
            )
        return name
    finally:
        xls.close()


def _xlsb_to_csv(raw: bytes, sheet: str, stem: str, separator: str = ",") -> tuple[bytes, str]:
    """Extrait une feuille d'un .xlsb et la renvoie en CSV (UTF-8 BOM).

    Utilise `pyxlsb` via pandas pour lire le classeur binaire sans le charger
    intégralement en mémoire comme le ferait python-calamine.

    Retourne ``(csv_bytes, nouveau_stem)`` — le stem est suffixé du nom de
    feuille pour garder la traçabilité.

    Raises:
        HTTPException 422 si la feuille demandée est introuvable ou vide.
    """
    buf = io.BytesIO(raw)
    try:
        xls = pd.ExcelFile(buf, engine="pyxlsb")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Impossible d'ouvrir le fichier .xlsb : {exc}",
        ) from exc

    if sheet not in xls.sheet_names:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Feuille {sheet!r} introuvable. Feuilles disponibles : {xls.sheet_names}.",
        )

    df = pd.read_excel(xls, sheet_name=sheet, dtype=str, keep_default_na=False)
    if df.empty:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"La feuille {sheet!r} est vide (0 ligne de données).",
        )

    csv_stem = f"{stem}_{sheet}"
    csv_bytes = df.to_csv(index=False, sep=separator).encode("utf-8-sig")
    logger.info(
        "Conversion .xlsb → .csv : feuille %r, %d lignes, %d colonnes",
        sheet,
        len(df),
        len(df.columns),
    )
    return csv_bytes, csv_stem


# — Upload chunked — endpoints ——————————————————————————————————————
# Le fichier est découpé en morceaux de ~5 MB par le front. Chaque morceau
# traverse HAProxy indépendamment (< 6 MB), contournant la limitation
# de buffering TLS edge qui provoquait ERR_CONNECTION_RESET sur les gros
# fichiers (247 MB).


class ChunkedUploadInit(BaseModel):
    """Corps de `POST /api/inputs/upload/init`."""

    filename: str
    total_size: int
    sheet: str | None = None
    control_id: str | None = None


class ChunkedUploadInitResponse(BaseModel):
    upload_id: str
    chunk_size: int


@router.post("/upload/init", response_model=ChunkedUploadInitResponse, status_code=status.HTTP_200_OK)
def chunked_init(ctx: Context, body: ChunkedUploadInit, current_user: Annotated[dict, Depends(get_current_user)]) -> dict[str, Any]:
    """Initialise un upload chunked. Retourne l'upload_id et la taille de chunk attendue."""
    owner_id = extract_owner_id(current_user)
    _require_known_control(ctx, body.control_id)
    filename = body.filename.strip()
    if not filename:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nom de fichier manquant.")

    suffix = Path(filename).suffix.lower()
    if suffix not in READABLE_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Extension {suffix!r} non acceptée. Formats : {', '.join(sorted(READABLE_SUFFIXES))}.",
        )

    stem = Path(filename).stem
    if filename != Path(filename).name or not _SAFE_NAME.fullmatch(stem):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Le nom de fichier contient des caractères non autorisés.",
        )

    # Vérification de la taille totale déclarée
    if suffix == ".xlsb":
        max_mb = MAX_UPLOAD_MB_XLSB
    elif suffix in EXCEL_SUFFIXES:
        max_mb = MAX_UPLOAD_MB_EXCEL
    else:
        max_mb = MAX_UPLOAD_MB_OTHER
    max_bytes = int(max_mb * 1024 * 1024)
    if body.total_size <= 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="La taille totale doit être strictement positive.")
    if body.total_size > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Fichier trop volumineux ({body.total_size / 1024 / 1024:.1f} MB). Maximum : {max_mb} MB pour les fichiers {suffix}.",
        )

    upload_id = uuid.uuid4().hex
    chunk_dir = ctx.inputs_root / ".chunks" / upload_id
    chunk_dir.mkdir(parents=True, exist_ok=True)

    _active_uploads[upload_id] = {
        "owner_id": owner_id,
        "filename": filename,
        "suffix": suffix,
        "stem": stem,
        "total_size": body.total_size,
        "sheet": body.sheet,
        "control_id": body.control_id,
        "max_bytes": max_bytes,
        "chunk_dir": chunk_dir,
        "received_chunks": set(),
        "chunk_hashes": {},
        "chunk_count": (body.total_size + CHUNK_BYTES - 1) // CHUNK_BYTES,
        "lock": Lock(),
        "total_received": 0,
        "inputs_root": ctx.inputs_root,
    }

    logger.info("Upload chunked initialisé : %s (upload_id=%s, taille=%d)", filename, upload_id, body.total_size)
    return {"upload_id": upload_id, "chunk_size": CHUNK_BYTES}


@router.post("/upload/{upload_id}/chunk", status_code=status.HTTP_200_OK)
async def chunked_upload_chunk(
    upload_id: str,
    index: Annotated[int, Query(description="Index du chunk (0-based)")],
    file: Annotated[UploadFile, File()],
    current_user: Annotated[dict, Depends(get_current_user)],
) -> dict[str, Any]:
    """Reçoit un chunk individuel. Chaque chunk fait au plus 6 MB."""
    owner_id = extract_owner_id(current_user)
    upload = _active_uploads.get(upload_id)
    if not upload or upload["owner_id"] != owner_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UPLOAD_NOT_FOUND_DETAIL)
    if not 0 <= index < upload["chunk_count"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Index de chunk hors limites.")

    # Lire le chunk et vérifier sa taille
    content = await file.read(MAX_CHUNK_BYTES + 1)
    if len(content) > MAX_CHUNK_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Chunk trop volumineux ({len(content)} octets). Maximum : {MAX_CHUNK_BYTES}.",
        )

    # Verrou et écriture disque : hors de la boucle, après la lecture asynchrone du corps.
    return await run_in_threadpool(_store_chunk, upload_id, upload, index, content)


def _store_chunk(upload_id: str, upload: dict[str, Any], index: int, content: bytes) -> dict[str, Any]:
    """Enregistre un chunk sous le verrou de l'upload (retries et finalisation sérialisés)."""
    with upload["lock"]:
        if _active_uploads.get(upload_id) is not upload:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UPLOAD_NOT_FOUND_DETAIL)
        digest = hashlib.sha256(content).hexdigest()
        if index in upload["received_chunks"]:
            if digest != upload["chunk_hashes"][index]:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Contenu différent pour un chunk déjà reçu.")
            return {"index": index, "status": "already_received"}

        expected_size = min(CHUNK_BYTES, upload["total_size"] - index * CHUNK_BYTES)
        if len(content) != expected_size:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Taille du chunk incompatible avec la taille déclarée."
            )
        total_received = upload["total_received"] + len(content)
        if total_received > min(upload["total_size"], upload["max_bytes"]):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Taille totale des chunks dépasse la limite autorisée."
            )

        chunk_path = upload["chunk_dir"] / f"{index:06d}"
        try:
            chunk_path.write_bytes(content)
        except OSError as exc:
            _cleanup_upload(upload_id)
            if exc.errno == errno.ENOSPC:
                raise HTTPException(
                    status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                    detail="Espace disque insuffisant sur le serveur.",
                ) from exc
            raise

        upload["total_received"] = total_received
        upload["received_chunks"].add(index)
        upload["chunk_hashes"][index] = digest
    logger.debug("Chunk %d reçu pour upload %s (%d octets)", index, upload_id, len(content))
    return {"index": index, "status": "received"}


@router.post("/upload/{upload_id}/complete", response_model=InputFileUploaded, status_code=status.HTTP_201_CREATED)
def chunked_complete(ctx: Context, upload_id: str, current_user: Annotated[dict, Depends(get_current_user)]) -> dict[str, Any]:
    """Reassemble les chunks et finalise l'upload. Retourne le descripteur du fichier."""
    owner_id = extract_owner_id(current_user)
    upload = _active_uploads.get(upload_id)
    if not upload or upload["owner_id"] != owner_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UPLOAD_NOT_FOUND_DETAIL)

    chunk_dir: Path = upload["chunk_dir"]
    root: Path = upload["inputs_root"]
    suffix = upload["suffix"]
    stem = upload["stem"]
    filename = upload["filename"]
    sheet = upload["sheet"]

    upload["lock"].acquire()
    tmp_dest: Path | None = None
    try:
        if _active_uploads.get(upload_id) is not upload or not chunk_dir.is_dir():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UPLOAD_NOT_FOUND_DETAIL)
        expected_indices = set(range(upload["chunk_count"]))
        chunk_files = [chunk_dir / f"{index:06d}" for index in range(upload["chunk_count"])]
        if upload["received_chunks"] != expected_indices or any(not cf.is_file() for cf in chunk_files):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Upload incomplet : indices de chunks manquants.")
        if set(chunk_dir.iterdir()) != set(chunk_files):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nombre de chunks incompatible avec la taille déclarée."
            )
        actual_size = 0
        for index, cf in enumerate(chunk_files):
            expected_size = min(CHUNK_BYTES, upload["total_size"] - index * CHUNK_BYTES)
            size = cf.stat().st_size
            if size > MAX_CHUNK_BYTES or size != expected_size:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Taille du chunk incompatible avec la taille déclarée."
                )
            actual_size += size
        if actual_size != upload["total_size"] or actual_size != upload["total_received"] or actual_size > upload["max_bytes"]:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Taille totale des chunks invalide.")
        for index, cf in enumerate(chunk_files):
            if hashlib.sha256(cf.read_bytes()).hexdigest() != upload["chunk_hashes"][index]:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Contenu d'un chunk modifié après réception.")

        # -- Reassemblage --
        root.mkdir(parents=True, exist_ok=True)

        # Pour les .xlsb, on doit tout charger en RAM pour la conversion
        if suffix == ".xlsb":
            chunks_data = []
            for cf in chunk_files:
                chunks_data.append(cf.read_bytes())
            content = b"".join(chunks_data)

            if not sheet:
                sheet = _xlsb_first_sheet(content)
                logger.info("Feuille auto-détectée pour le .xlsb : %r", sheet)
            separator = ";" if upload.get("control_id") == "manual_entries_categorization" else ","
            content, stem = _xlsb_to_csv(content, sheet, stem, separator)
            if not _SAFE_NAME.fullmatch(stem):
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nom de fichier converti non autorisé.")
            if len(content) > MAX_CONVERTED_CSV_MB * 1024 * 1024:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="CSV converti trop volumineux.")
            suffix = ".csv"
            filename = f"{stem}.csv"

            dest = root / filename
            counter = 1
            while dest.exists():
                dest = root / f"{stem}_{counter}{suffix}"
                counter += 1
            dest.write_bytes(content)

        elif suffix in EXCEL_SUFFIXES:
            # xlsx/xlsm : reassemblage en RAM (calamine les charge intégralement)
            chunks_data = []
            for cf in chunk_files:
                chunks_data.append(cf.read_bytes())
            content = b"".join(chunks_data)

            dest = root / filename
            counter = 1
            while dest.exists():
                dest = root / f"{stem}_{counter}{suffix}"
                counter += 1
            dest.write_bytes(content)

        else:
            # csv / dset : reassemblage streaming sur disque
            dest = root / filename
            counter = 1
            while dest.exists():
                dest = root / f"{stem}_{counter}{suffix}"
                counter += 1

            tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
            with tmp_dest.open("wb") as fout:
                for cf in chunk_files:
                    fout.write(cf.read_bytes())
            tmp_dest.rename(dest)

    except OSError as exc:
        _cleanup_upload(upload_id)
        if exc.errno == errno.ENOSPC:
            logger.error("Espace disque insuffisant lors de la finalisation de %s", filename)
            raise HTTPException(
                status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                detail="Espace disque insuffisant sur le serveur. Contactez l'administrateur.",
            ) from exc
        raise
    finally:
        try:
            if tmp_dest is not None:
                tmp_dest.unlink(missing_ok=True)
            _cleanup_upload(upload_id)
        finally:
            upload["lock"].release()

    logger.info("Upload chunked finalisé : %s (%d octets, %d chunks)", dest.name, dest.stat().st_size, len(chunk_files))
    result = _describe(dest)
    _record_import_history_from_upload(ctx, result, upload, current_user)
    return result


def _require_known_control(ctx: AppContext, control_id: str | None) -> None:
    """Refuse un rattachement à un contrôle inconnu : le journal ne reçoit que des faits vérifiables."""
    if not control_id:
        return
    try:
        known = bool(control_store.list_versions(ctx.controls_root, control_id))
    except (InvalidIdentifierError, PathOutsideScopeError):
        known = False
    if not known:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Contrôle inconnu pour le rattachement de l'import.")


def _record_import_history(ctx: AppContext, descriptor: dict[str, Any], control_id: str | None, user: dict | None) -> None:
    if not control_id:
        return
    _append_import_event(ctx, descriptor, control_id, user)


def _record_import_history_from_upload(ctx: AppContext, descriptor: dict[str, Any], upload: dict[str, Any], user: dict) -> None:
    _record_import_history(ctx, descriptor, upload.get("control_id"), user)


def _append_import_event(ctx: AppContext, descriptor: dict[str, Any], control_id: str, user: dict | None) -> None:
    from app.core.migrations.runner import run_migrations

    run_migrations(ctx.db_path)
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="input_imported",
        description="Fichier source importé",
        result="succeeded",
        user=user,
        operation_id=f"{control_id}:input:{descriptor['name']}:{descriptor['modified_at']}",
        metadata={"filename": descriptor["name"], "size": descriptor["size"]},
    )
    conn.commit()


def _cleanup_upload(upload_id: str) -> None:
    """Supprime les chunks temporaires et retire l'upload du registre."""
    upload = _active_uploads.pop(upload_id, None)
    if upload:
        chunk_dir: Path = upload["chunk_dir"]
        if chunk_dir.exists():
            shutil.rmtree(chunk_dir, ignore_errors=True)
        # Nettoyer le répertoire .chunks s'il est vide
        parent = chunk_dir.parent
        if parent.exists() and not any(parent.iterdir()):
            parent.rmdir()


def _is_readable(path: Path) -> bool:
    """Un fichier que l'ingestion sait ouvrir, et pas un artefact d'Excel.

    Excel écrit un `~$classeur.xlsx` verrouillé tant que le fichier est ouvert : le
    proposer ferait échouer l'exécution sur un fichier que l'utilisateur ne s'est
    jamais vu offrir.
    """
    if not path.is_file() or path.name.startswith("~$") or path.name.startswith("."):
        return False
    return path.suffix.lower() in READABLE_SUFFIXES


def _describe(path: Path) -> dict[str, Any]:
    """Nom, taille et date de dépôt. La date est en UTC, comme tout le reste (§8.1)."""
    stat = path.stat()
    return {
        "name": path.name,
        "size": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec="seconds"),
    }
