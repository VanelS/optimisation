"""Endpoints des descripteurs de jeux de données."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.user_profiles import admin
from app.core.database import get_db
from app.schemas.datasets import (
    DatasetApplyRun,
    DatasetConsolidationRead,
    DatasetDescriptorCreate,
    DatasetDescriptorRead,
    DatasetDescriptorUpdate,
    DatasetExtractionRead,
)
from app.services.stores import dataset_descriptors as descripteurs
from app.services.stores.dataset_descriptors import DescriptorError

# Écran « Chargement de données », réservé aux administrateurs dans le front.
router = APIRouter(prefix="/datasets", tags=["jeux de données"], dependencies=[Depends(admin)])

_INTROUVABLE = "Descripteur introuvable."


@router.post("", response_model=DatasetDescriptorRead, status_code=status.HTTP_201_CREATED)
def create_descriptor(payload: DatasetDescriptorCreate, db: Session = Depends(get_db)) -> DatasetDescriptorRead:
    try:
        return descripteurs.create(db, **payload.model_dump())
    except DescriptorError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.get("", response_model=list[DatasetDescriptorRead], status_code=status.HTTP_200_OK)
def list_descriptors(
    filename: str | None = Query(
        default=None,
        description="Ne retourner que les descripteurs applicables à ce nom de fichier.",
    ),
    db: Session = Depends(get_db),
) -> list[DatasetDescriptorRead]:
    return descripteurs.for_filename(db, filename) if filename else descripteurs.list_all(db)


@router.get("/{descriptor_id}", response_model=DatasetDescriptorRead, status_code=status.HTTP_200_OK)
def get_descriptor(descriptor_id: str, db: Session = Depends(get_db)) -> DatasetDescriptorRead:
    descripteur = descripteurs.get(db, descriptor_id)
    if descripteur is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_INTROUVABLE)
    return descripteur


@router.patch("/{descriptor_id}", response_model=DatasetDescriptorRead, status_code=status.HTTP_200_OK)
def update_descriptor(descriptor_id: str, payload: DatasetDescriptorUpdate, db: Session = Depends(get_db)) -> DatasetDescriptorRead:
    try:
        maj = descripteurs.update(db, descriptor_id, **payload.model_dump(exclude_unset=True))
    except DescriptorError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if maj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_INTROUVABLE)
    return maj


@router.delete("/{descriptor_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_descriptor(descriptor_id: str, db: Session = Depends(get_db)) -> None:
    if not descripteurs.delete(db, descriptor_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_INTROUVABLE)


@router.post("/{descriptor_id}/apply", response_model=DatasetExtractionRead, status_code=status.HTTP_200_OK)
def apply_descriptor(descriptor_id: str, payload: DatasetApplyRun, db: Session = Depends(get_db)) -> DatasetExtractionRead:
    try:
        extraction = descripteurs.apply(db, descriptor_id, payload.workbook_id)
    except DescriptorError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if extraction is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Descripteur ou classeur introuvable.")
    return extraction


@router.post("/{descriptor_id}/apply-all", response_model=DatasetConsolidationRead, status_code=status.HTTP_200_OK)
def apply_descriptor_to_all(descriptor_id: str, db: Session = Depends(get_db)) -> DatasetConsolidationRead:
    try:
        consolidation = descripteurs.apply_all(db, descriptor_id)
    except DescriptorError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if consolidation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_INTROUVABLE)
    return consolidation
