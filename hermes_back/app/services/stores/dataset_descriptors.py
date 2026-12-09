"""Descripteurs de jeux de données : enregistrer une règle d'extraction, la rejouer."""
from __future__ import annotations
import fnmatch
import uuid
from dataclasses import dataclass
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.dataset_descriptor import DatasetDescriptor
from app.services.readers import excel_reader
from app.services.readers.excel_reader import CellValue
from app.services.stores import workbook_store
SOURCES = ("excel", "db")
class DescriptorError(ValueError):
    """Descripteur invalide ou inapplicable. Traduit en 422 par le router."""
@dataclass(frozen=True)
class SourceContribution:
    filename: str
    rows: int
@dataclass(frozen=True)
class Consolidation:
    descriptor_id: str
    name: str
    cols: list[dict]
    mapping: dict[str, str]
    rows: list[list[CellValue]]
    sources: list[SourceContribution]
@dataclass(frozen=True)
class Extraction:
    descriptor_id: str
    name: str
    source_file: str
    cols: list[dict]
    mapping: dict[str, str]
    rows: list[list[CellValue]]
def matches(pattern: str, filename: str) -> bool:
    return fnmatch.fnmatchcase(filename.lower(), pattern.lower())
def for_filename(db: Session, filename: str) -> list[DatasetDescriptor]:
    return [d for d in list_all(db) if matches(d.filename_pattern, filename)]
def _valider(source: str, sheet_name: str | None, cell_range: str | None, sql: str | None) -> None:
    if source not in SOURCES:
        raise DescriptorError(f"Source inconnue : {source!r}. Attendu {SOURCES}.")
    if source == "excel":
        if not sheet_name:
            raise DescriptorError("Un descripteur Excel doit nommer sa feuille.")
        if not cell_range:
            raise DescriptorError("Un descripteur Excel doit porter une plage de cellules.")
        if excel_reader.parse_range(cell_range) is None:
            raise DescriptorError(f"Plage de cellules illisible : {cell_range!r}.")
    elif not sql:
        raise DescriptorError("Un descripteur de base doit porter une requête SQL.")
def create(
    db: Session,
    *,
    name: str,
    source: str,
    filename_pattern: str,
    cols: list[dict],
    mapping: dict[str, str],
    sheet_name: str | None = None,
    cell_range: str | None = None,
    sql: str | None = None,
) -> DatasetDescriptor:
    _valider(source, sheet_name, cell_range, sql)
    if _par_nom(db, name) is not None:
        raise DescriptorError(f"Le nom « {name} » est déjà utilisé.")
    descripteur = DatasetDescriptor(
        id=str(uuid.uuid4()),
        name=name,
        source=source,
        filename_pattern=filename_pattern,
        sheet_name=sheet_name,
        cell_range=cell_range,
        sql=sql,
        cols=cols,
        mapping=mapping,
    )
    db.add(descripteur)
    db.commit()
    db.refresh(descripteur)
    return descripteur
def list_all(db: Session) -> list[DatasetDescriptor]:
    stmt = select(DatasetDescriptor).order_by(DatasetDescriptor.created_at.desc(), DatasetDescriptor.id.desc())
    return list(db.execute(stmt).scalars())
def get(db: Session, descriptor_id: str) -> DatasetDescriptor | None:
    return db.get(DatasetDescriptor, descriptor_id)
def get_by_name(db: Session, name: str) -> DatasetDescriptor | None:
    return _par_nom(db, name)
def _par_nom(db: Session, name: str) -> DatasetDescriptor | None:
    return db.execute(select(DatasetDescriptor).where(DatasetDescriptor.name == name)).scalar_one_or_none()
def update(db: Session, descriptor_id: str, **champs) -> DatasetDescriptor | None:
    descripteur = get(db, descriptor_id)
    if descripteur is None:
        return None
    modifiables = {"name", "filename_pattern", "sheet_name", "cell_range", "sql", "cols", "mapping"}
    champs = {k: v for k, v in champs.items() if k in modifiables and v is not None}
    if "name" in champs:
        existant = _par_nom(db, champs["name"])
        if existant is not None and existant.id != descriptor_id:
            raise DescriptorError(f"Le nom « {champs['name']} » est déjà utilisé.")
    fusion = {
        "sheet_name": champs.get("sheet_name", descripteur.sheet_name),
        "cell_range": champs.get("cell_range", descripteur.cell_range),
        "sql": champs.get("sql", descripteur.sql),
    }
    _valider(descripteur.source, **fusion)
    for cle, valeur in champs.items():
        setattr(descripteur, cle, valeur)
    db.commit()
    db.refresh(descripteur)
    return descripteur
def delete(db: Session, descriptor_id: str) -> bool:
    descripteur = get(db, descriptor_id)
    if descripteur is None:
        return False
    db.delete(descripteur)
    db.commit()
    return True
def _entete_lue(feuille, bornes: tuple[int, int, int, int]) -> list[str]:
    r1, c1, _, c2 = bornes
    ligne = feuille.rows[r1] if r1 < len(feuille.rows) else []
    lus: list[str] = []
    for c in range(c1, c2 + 1):
        v = ligne[c] if c < len(ligne) else ""
        lus.append(str(v) if v not in ("", None) else excel_reader.col_letter(c))
    return lus
def _verifier_entete(descripteur: DatasetDescriptor, feuille, bornes, filename: str) -> None:
    attendus = [c.get("name") for c in descripteur.cols]
    if not attendus:
        return
    lus = _entete_lue(feuille, bornes)
    if lus == attendus:
        return
    ecarts = [f"colonne {i + 1} : « {a} » attendu, « {lu} » trouvé" for i, (a, lu) in enumerate(zip(attendus, lus)) if a != lu]
    if len(lus) != len(attendus):
        ecarts.append(f"{len(attendus)} colonnes attendues, {len(lus)} trouvées")
    raise DescriptorError(
        f"L'en-tête de « {filename} » ne correspond plus au descripteur « {descripteur.name} » — " + " ; ".join(ecarts) + "."
    )
def apply(db: Session, descriptor_id: str, workbook_id: str) -> Extraction | None:
    descripteur = get(db, descriptor_id)
    enregistre = workbook_store.get(db, workbook_id)
    if descripteur is None or enregistre is None:
        return None
    if descripteur.source != "excel":
        raise DescriptorError("Seuls les descripteurs Excel s'appliquent à un classeur.")
    if not matches(descripteur.filename_pattern, enregistre.filename):
        raise DescriptorError(f"Le fichier « {enregistre.filename} » ne correspond pas au motif « {descripteur.filename_pattern} ».")
    parse = excel_reader.read(enregistre.content)
    feuille = next((f for f in parse.feuilles if f.nom == descripteur.sheet_name), None)
    if feuille is None:
        raise DescriptorError(f"La feuille « {descripteur.sheet_name} » est absente de « {enregistre.filename} ».")
    bornes = excel_reader.parse_range(descripteur.cell_range)
    if bornes is None:
        raise DescriptorError(f"Plage illisible : {descripteur.cell_range!r}.")
    _verifier_entete(descripteur, feuille, bornes, enregistre.filename)
    r1, c1, r2, c2 = bornes
    rows: list[list[CellValue]] = []
    for r in range(r1 + 1, min(r2, len(feuille.rows) - 1) + 1):
        ligne = feuille.rows[r]
        rows.append([ligne[c] if c < len(ligne) else "" for c in range(c1, c2 + 1)])
    return Extraction(
        descriptor_id=descripteur.id,
        name=descripteur.name,
        source_file=enregistre.filename,
        cols=list(descripteur.cols),
        mapping=dict(descripteur.mapping),
        rows=rows,
    )
def apply_all(db: Session, descriptor_id: str) -> Consolidation | None:
    descripteur = get(db, descriptor_id)
    if descripteur is None:
        return None
    correspondants = [w for w in reversed(workbook_store.list_all(db)) if matches(descripteur.filename_pattern, w.filename)]
    rows: list[list[CellValue]] = []
    sources: list[SourceContribution] = []
    for classeur in correspondants:
        extraction = apply(db, descriptor_id, classeur.id)
        if extraction is None:
            continue
        rows.extend(extraction.rows)
        sources.append(SourceContribution(filename=classeur.filename, rows=len(extraction.rows)))
    return Consolidation(
        descriptor_id=descripteur.id,
        name=descripteur.name,
        cols=list(descripteur.cols),
        mapping=dict(descripteur.mapping),
        rows=rows,
        sources=sources,
    )
