"""Additive authenticated mapping APIs, registered on the existing controls router.

409 means the verified source/compiler context changed; 422 never publishes a
copy and may contain remaining cell diagnostics. Existing APIs are unchanged.
"""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.deps import AppContext, context
from app.config import settings
from app.core import control_store, repository
from app.core.database import get_connection
from app.core.scope import Scope, ensure_in_scope, get_scope
from app.core.utils_io import confine
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import COMPILER_VERSION
from app.services.ai.mapping_assistance import MAX_BATCH, MappingAssistance
from app.services.auth.security import get_current_user
from app.services.execution_manifest import CONTROL_ID, MAPPING_SOURCE, ExecutionCaptureError, load_captured_execution
from app.services.history_store import append_event
from app.services.mapping_correction import MAX_DIAGNOSTICS, MAX_FORMULA_LENGTH, MAX_MAPPING_BYTES, MappingCorrectionError, MappingDocument

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Context = Annotated[AppContext, Depends(context)]


class MappingContext(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    filename: str | None = Field(default=None, min_length=1, max_length=255)
    version: str | None = Field(default=None, pattern=r"^v[0-9]+$")
    run_id: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def exclusive_context(self):
        if (self.filename is None) == (self.run_id is None) or (self.run_id is not None and self.version is not None):
            raise ValueError("Indiquer filename/version ou run_id, exclusivement.")
        return self


class MappingAssistanceRequest(MappingContext):
    expected_sha256: Digest
    diagnostic_ids: list[Digest] = Field(min_length=1, max_length=MAX_BATCH)


class MappingCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    diagnostic_id: Digest
    formula: str = Field(min_length=1, max_length=MAX_FORMULA_LENGTH)


class MappingCorrectionsRequest(MappingContext):
    expected_sha256: Digest
    compiler_version: int
    confirmed: Literal[True]
    corrections: list[MappingCorrection] = Field(min_length=1, max_length=MAX_DIAGNOSTICS)


@dataclass(frozen=True)
class ResolvedMapping:
    document: MappingDocument
    version: str
    sha256: str

    def response(self) -> dict[str, Any]:
        diagnostics = self.document.diagnostics()
        return {
            "version": self.version,
            "source_sha256": self.sha256,
            "compiler_version": COMPILER_VERSION,
            "status": "invalid" if diagnostics else "valid",
            "diagnostics": diagnostics,
        }


def resolve_mapping(control_id: str, payload: MappingContext, ctx: AppContext, scope: Scope) -> ResolvedMapping:
    if control_id != CONTROL_ID:
        raise HTTPException(status_code=422, detail="Assistance reservee au mapping de categorisation.")
    if payload.filename is not None:
        filename = payload.filename
        if filename in (".", "..") or "/" in filename or "\\" in filename or ":" in filename or PureWindowsPath(filename).is_absolute():
            raise HTTPException(status_code=422, detail="Une reference simple de fichier est requise.")
    try:
        expected_capture_sha = None
        if payload.run_id is not None:
            run = repository.get_execution(ctx.db_path, payload.run_id)
            ensure_in_scope(run, scope, ctx.controls_root, db_path=ctx.db_path)
            if run is None or run["control_id"] != control_id:
                raise HTTPException(status_code=404, detail="Execution introuvable pour ce controle.")
            manifest = (run.get("transform_metrics") or {}).get("execution_manifest")
            if not isinstance(manifest, dict) or manifest.get("stage") != "compilation_failed" or manifest.get("rules_source") != "mapping":
                raise HTTPException(status_code=422, detail="Aucune capture de mapping en echec de compilation.")
            confine(ctx.untracked_dir, manifest["capture_root"])
            if manifest.get("run_id") != payload.run_id or manifest.get("control_id") != control_id:
                raise HTTPException(status_code=409, detail="Contexte de capture incoherent.")
            params, sources = load_captured_execution(manifest)
            path = Path(sources[MAPPING_SOURCE])
            source = params.data_ingestion.sources[MAPPING_SOURCE]
            version = manifest["control_version"]
            expected_capture_sha = manifest["inputs"][MAPPING_SOURCE]["sha256"]
        else:
            assert payload.filename is not None
            if (ctx.inputs_root / payload.filename).is_symlink():
                raise HTTPException(status_code=422, detail="Reference symbolique non autorisee.")
            path = confine(ctx.inputs_root, payload.filename)
            selected = control_store.read_control(ctx.controls_root, f"{control_id}@{payload.version}" if payload.version else control_id)
            source = selected.params.data_ingestion.sources[MAPPING_SOURCE]
            version = selected.version
        # Same limits as the correction itself (500 MB): the AI help must open every mapping the rules page imports.
        limit = MAX_MAPPING_BYTES.get(path.suffix.lower(), 300 * 1024 * 1024)
        with path.open("rb") as reader:
            data = reader.read(limit + 1)
        if len(data) > limit:
            raise MappingCorrectionError("Mapping trop volumineux.")
        sha = hashlib.sha256(data).hexdigest()
        if expected_capture_sha is not None and sha != expected_capture_sha:
            raise HTTPException(status_code=409, detail="Integrite du mapping capture non verifiee.")
        return ResolvedMapping(MappingDocument(data, path.suffix.lower(), source), version, sha)
    except control_store.ControlNotFoundError as error:
        raise HTTPException(status_code=404, detail="Version du controle introuvable.") from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="Mapping introuvable.") from error
    except ExecutionCaptureError as error:
        raise HTTPException(status_code=409, detail="Capture historique modifiee ou non verifiable.") from error
    except MappingCorrectionError as error:
        raise HTTPException(status_code=422, detail={"message": str(error), "diagnostics": error.diagnostics}) from error
    except (ValueError, OSError, KeyError, TypeError) as error:
        raise HTTPException(status_code=422, detail="Mapping ou contexte non lisible et non preservable.") from error


def _check_sha(resolved: ResolvedMapping, expected: str) -> None:
    if resolved.sha256 != expected:
        raise HTTPException(status_code=409, detail="La source a change. Renouveler le diagnostic.")


def _corrected_copy_name(resolved: ResolvedMapping, data: bytes) -> str:
    """Nom determine par la source et le contenu corrige : republier la meme correction reutilise la copie."""
    digest = hashlib.sha256(f"{resolved.sha256}:".encode() + data).hexdigest()[:32]
    return f"mapping-corrected-{digest}{resolved.document.suffix}"


def _describe_copy(path: Path) -> dict[str, Any]:
    info = path.stat()
    return {"name": path.name, "size": info.st_size, "modified_at": datetime.fromtimestamp(info.st_mtime, UTC).isoformat()}


def _existing_identical_copy(destination: Path, data: bytes) -> dict[str, Any] | None:
    """Retourne la copie deja publiee si elle est identique ; refuse de reutiliser un fichier different."""
    if destination.is_symlink():
        raise OSError("Existing corrected copy is a symbolic link")
    if not destination.exists():
        return None
    if destination.read_bytes() != data:
        raise OSError("Existing corrected copy differs from the requested content")
    return _describe_copy(destination)


def _publish(ctx: AppContext, resolved: ResolvedMapping, data: bytes, payload: MappingCorrectionsRequest, user: dict) -> dict[str, Any]:
    limit = (3 if resolved.document.suffix == ".xlsx" else 300) * 1024 * 1024
    if len(data) > limit:
        raise HTTPException(status_code=422, detail="La copie corrigee depasse la limite d'input.")
    name = _corrected_copy_name(resolved, data)
    destination = confine(ctx.inputs_root, name)
    existing = _existing_identical_copy(destination, data)
    if existing is not None:
        return existing
    staged = None
    conn = None
    published = False
    try:
        with tempfile.NamedTemporaryFile(dir=ctx.inputs_root, prefix=".mapping-", suffix=".tmp", delete=False) as writer:
            staged = Path(writer.name)
            writer.write(data)
            writer.flush()
            os.fsync(writer.fileno())
        # Hard linking makes a complete file visible atomically and never overwrites.
        try:
            os.link(staged, destination)
        except FileExistsError:
            concurrent = _existing_identical_copy(destination, data)
            if concurrent is None:
                raise
            return concurrent
        published = True
        conn = get_connection(ctx.db_path)
        append_event(
            conn,
            control_id=CONTROL_ID,
            run_id=payload.run_id,
            parent_run_id=payload.run_id,
            control_version=resolved.version,
            action_type="mapping_corrected",
            description="Copie du mapping corrigee et confirmee manuellement",
            result="succeeded",
            user=user,
            operation_id=name,
            metadata={
                "sha_before": resolved.sha256,
                "sha_after": hashlib.sha256(data).hexdigest(),
                "cells": [
                    diagnostic["cell"]
                    for diagnostic in resolved.document.diagnostics()
                    if diagnostic["diagnostic_id"] in {item.diagnostic_id for item in payload.corrections}
                ],
                "compiler_version": COMPILER_VERSION,
                "confirmed": True,
                "origin": "manual_confirmation",
            },
        )
        conn.commit()
        info = destination.stat()
        return {"name": name, "size": info.st_size, "modified_at": datetime.fromtimestamp(info.st_mtime, UTC).isoformat()}
    except BaseException:
        if conn is not None:
            conn.rollback()
        if published:
            destination.unlink(missing_ok=True)
        raise
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def register_mapping_routes(router: APIRouter) -> None:
    @router.post("/{control_id}/mapping-diagnostics")
    def diagnostics(control_id: str, payload: MappingContext, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
        try:
            return resolve_mapping(control_id, payload, ctx, scope).response()
        except MappingCorrectionError as error:
            raise HTTPException(status_code=422, detail={"message": str(error), "diagnostics": error.diagnostics}) from error

    @router.post("/{control_id}/mapping-assistance")
    def assistance(
        control_id: str,
        payload: MappingAssistanceRequest,
        ctx: Context,
        user: Annotated[dict, Depends(get_current_user)],
        scope: Scope = Depends(get_scope),
    ) -> dict[str, Any]:
        resolved = resolve_mapping(control_id, payload, ctx, scope)
        _check_sha(resolved, payload.expected_sha256)
        diagnostics = {item["diagnostic_id"]: item for item in resolved.document.diagnostics()}
        if len(set(payload.diagnostic_ids)) != len(payload.diagnostic_ids) or not set(payload.diagnostic_ids).issubset(diagnostics):
            raise HTTPException(status_code=422, detail="Diagnostic inconnu ou duplique.")
        response = MappingAssistance(enabled=settings.hermes_llm_enabled).explain([diagnostics[key] for key in payload.diagnostic_ids])
        conn = get_connection(ctx.db_path)
        append_event(
            conn,
            control_id=control_id,
            run_id=payload.run_id,
            parent_run_id=payload.run_id,
            control_version=resolved.version,
            action_type="mapping_assistance",
            description="Assistance IA aux diagnostics du mapping ; aucune correction appliquee",
            result="completed",
            user=user,
            metadata={
                "model": response["model"],
                "source_sha256": resolved.sha256,
                "compiler_version": COMPILER_VERSION,
                "diagnostic_ids": payload.diagnostic_ids,
                "statuses": [item["status"] for item in response["results"]],
            },
        )
        conn.commit()
        return response

    @router.post("/{control_id}/mapping-corrections", status_code=201)
    def corrections(
        control_id: str,
        payload: MappingCorrectionsRequest,
        ctx: Context,
        user: Annotated[dict, Depends(get_current_user)],
        scope: Scope = Depends(get_scope),
    ) -> dict[str, Any]:
        resolved = resolve_mapping(control_id, payload, ctx, scope)
        _check_sha(resolved, payload.expected_sha256)
        if payload.compiler_version != COMPILER_VERSION:
            raise HTTPException(status_code=409, detail="Version du compilateur modifiee.")
        try:
            data = resolved.document.correct([item.model_dump() for item in payload.corrections])
            return _publish(ctx, resolved, data, payload, user)
        except MappingCorrectionError as error:
            raise HTTPException(status_code=422, detail={"message": str(error), "diagnostics": error.diagnostics}) from error
        except OSError as error:
            raise HTTPException(status_code=503, detail="Publication de la copie impossible ; aucune copie utilisee.") from error
