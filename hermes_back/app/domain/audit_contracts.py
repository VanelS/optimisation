"""Input contracts for audit snapshots, not live execution or human state.

Model validation is performed one bounded batch at a time by audit_arrow.
Cross-table PK/FK and population completeness belong to publication.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

AuditId = Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"^\S(?:.*\S)?$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Rank = Annotated[int, Field(ge=0)]
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Dimension = Literal["macro", "sous_macro"]
StepType = Literal["regles", "historique", "ia", "ml"]


class AuditRecord(BaseModel):
    """Strict transport data; errors must be sanitized before logging/API use."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    schema_version: Literal[1] = 1
    execution_id: AuditId

    @field_validator("schema_version", mode="before")
    @classmethod
    def integer_schema_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema version requires an integer")
        return value


class ExecutionRecord(AuditRecord):
    controle_id: AuditId
    definition_version: AuditId
    definition_empreinte: Digest
    regles_empreinte: Digest | None = None
    code_version: AuditId | None = None
    capture_id: AuditId
    demarree_le: datetime
    terminee_le: datetime | None = None
    statut: AuditId
    audit_statut: Literal["complet", "incomplet"]
    remplace_execution_id: AuditId | None = None
    generation_id: AuditId
    entree_empreinte: Digest | None = None
    entrees_empreinte: Digest
    manifeste_entree_ref: AuditId
    strategies_ref: AuditId

    @field_validator("demarree_le", "terminee_le")
    @classmethod
    def utc_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is not None:
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("audit timestamps require a timezone")
            return value.astimezone(UTC)
        return value

    @model_validator(mode="after")
    def chronological(self) -> Self:
        if self.terminee_le is not None and self.terminee_le < self.demarree_le:
            raise ValueError("execution end precedes start")
        return self


class SourceLineRecord(AuditRecord):
    row_uid: Digest
    source: AuditId
    role: Literal["ecriture", "contexte"]
    fichier_capture_ref: AuditId
    feuille_reelle: AuditId | None = None
    ordinal_enregistrement: Annotated[int, Field(ge=1)]
    ligne_physique: Annotated[int, Field(ge=1)] | None = None
    type_coordonnee: Literal["excel", "enregistrement_csv", "enregistrement_dset", "enregistrement_parquet"]
    cle_metier_version: AuditId | None = None
    cle_metier_composants_json: str | None = None
    cle_metier_hash: Digest | None = None
    cle_metier_disponible: bool = False
    cle_metier_ambigue: bool = False
    admission: Literal["observee", "admise", "exclue", "contexte", "hors_perimetre", "erreur"]
    motif_exclusion: AuditId | None = None
    filtre_ref: AuditId | None = None
    valeurs_schema_version: AuditId

    @model_validator(mode="after")
    def coherent_metadata(self) -> Self:
        if self.cle_metier_disponible != (self.cle_metier_hash is not None):
            raise ValueError("business key availability disagrees with hash")
        if self.cle_metier_disponible and (self.cle_metier_version is None or self.cle_metier_composants_json is None):
            raise ValueError("available business key requires version and components")
        if self.cle_metier_ambigue and not self.cle_metier_disponible:
            raise ValueError("unavailable business key cannot be ambiguous")
        if self.admission == "exclue" and (self.motif_exclusion is None or self.filtre_ref is None):
            raise ValueError("excluded occurrence requires reason and filter reference")
        if self.admission != "exclue" and (self.motif_exclusion is not None or self.filtre_ref is not None):
            raise ValueError("nonexcluded occurrence cannot carry an exclusion")
        if self.role == "contexte" and self.admission == "admise":
            raise ValueError("context source cannot be admitted as a writing")
        if self.role == "ecriture" and self.admission == "contexte":
            raise ValueError("writing source cannot have context admission")
        if self.type_coordonnee != "excel" and self.ligne_physique is not None:
            raise ValueError("record-based coordinates cannot claim a physical line")
        if self.type_coordonnee == "excel" and self.feuille_reelle is None:
            raise ValueError("Excel occurrence requires actual worksheet")
        return self


class EvaluationRecord(AuditRecord):
    evaluation_id: AuditId
    row_uid: Digest
    etape_id: AuditId
    etape_rang: Rank
    etape_type: StepType
    strategie: AuditId
    strategie_version: AuditId
    rang: Rank
    dimension: Dimension
    statut: Literal["non_applicable", "proposee", "appliquee", "ecartee_conflit", "erreur"]
    champs_proposes: list[Dimension] = Field(default_factory=list)
    champs_attribues: list[Dimension] = Field(default_factory=list)
    macro_proposee: str | None = None
    sous_macro_proposee: str | None = None
    raison: AuditId
    contexte_ref: AuditId | None = None

    @model_validator(mode="after")
    def coherent_assignment(self) -> Self:
        for fields in (self.champs_proposes, self.champs_attribues):
            if len(fields) != len(set(fields)):
                raise ValueError("duplicate decision dimension")
        if not set(self.champs_attribues).issubset(self.champs_proposes):
            raise ValueError("assigned dimensions must have been proposed")
        if bool(self.champs_attribues) != (self.statut == "appliquee"):
            raise ValueError("only an applied evaluation can assign fields")
        for dimension, value in (("macro", self.macro_proposee), ("sous_macro", self.sous_macro_proposee)):
            if (dimension in self.champs_proposes) != (value is not None):
                raise ValueError("proposal fields disagree with proposed categories")
        if self.statut == "non_applicable" and self.champs_proposes:
            raise ValueError("nonapplicable evaluation cannot propose categories")
        return self


class RuleEvaluationRecord(AuditRecord):
    evaluation_id: AuditId
    regle_id: AuditId
    regle_version: AuditId
    regle_empreinte: Digest
    passe: AuditId
    dimension: Dimension
    condition_echouee: str | None = None
    condition_ref: AuditId | None = None
    tests_executes_json: str
    valeurs_avant_json: str | None = None
    valeurs_apres_json: str | None = None


class HistoryEvaluationRecord(AuditRecord):
    evaluation_id: AuditId
    critere: AuditId
    normalisation_version: AuditId
    cle_rapprochement: str | None = None
    snapshot_ref: AuditId | None = None
    snapshot_version: AuditId | None = None
    snapshot_empreinte: Digest | None = None
    nombre_correspondances: Rank
    ecritures_references: list[AuditId] = Field(default_factory=list)
    resolution: Literal["aucune", "unique", "ambigue", "retenue"]
    politique_selection: AuditId
    preuve_retenue_ref: AuditId | None = None


class AIEvaluationRecord(AuditRecord):
    evaluation_id: AuditId
    fournisseur: AuditId
    modele: AuditId
    modele_version: AuditId | None = None
    prompt_version: AuditId
    prompt_empreinte: Digest
    contexte_empreinte: Digest
    ressources_empreinte: Digest
    appel_passerelle_ref: AuditId | None = None
    tentative: Annotated[int, Field(ge=1)]
    lot_ref: AuditId
    seuil: Score
    confiance: Score | None = None
    explication_ref: AuditId | None = None
    issue_technique: Literal["succes", "erreur", "invalide"]
    proposition_assainie_json: str | None = None
    decision: Literal["acceptee", "rejetee", "erreur"]


class MLEvaluationRecord(AuditRecord):
    """Frozen-model decision proof: one row per evaluated dimension (macro, sous_macro)."""

    evaluation_id: AuditId
    modele_id: AuditId
    modele_empreinte: Digest | None = None
    taxonomie_empreinte: Digest | None = None
    seuil: Score
    confiance: Score | None = None
    type_score: Literal["uncalibrated_joint", "uncalibrated_conditional"]
    candidats_json: str
    decision: Literal["acceptee", "rejetee", "abstention"]


class ResultRecord(AuditRecord):
    row_uid: Digest
    macro_automatique: str | None = None
    sous_macro_automatique: str | None = None
    statut: Literal["decidee", "partielle", "non_decidee", "exclue", "erreur"]
    macro_evaluation_id: AuditId | None = None
    sous_macro_evaluation_id: AuditId | None = None
    macro_origine: AuditId | None = None
    sous_macro_origine: AuditId | None = None
    macro_etape_id: AuditId | None = None
    sous_macro_etape_id: AuditId | None = None
    confiance_ref: AuditId | None = None
    explication_ref: AuditId | None = None
    artifact_id: AuditId | None = None
    result_uid: AuditId | None = None

    @model_validator(mode="after")
    def coherent_decision(self) -> Self:
        count = sum(value is not None for value in (self.macro_automatique, self.sous_macro_automatique))
        expected = {"decidee": 2, "partielle": 1, "non_decidee": 0}
        if self.statut in expected and count != expected[self.statut]:
            raise ValueError("result status disagrees with decided dimensions")
        for value, evaluation, origin in (
            (self.macro_automatique, self.macro_evaluation_id, self.macro_origine),
            (self.sous_macro_automatique, self.sous_macro_evaluation_id, self.sous_macro_origine),
        ):
            if value is not None and origin is None:
                raise ValueError("automatic category requires explicit provenance")
            if value is None and evaluation is not None:
                raise ValueError("undecided dimension cannot reference a decision evaluation")
        return self


class LineageRecord(AuditRecord):
    lien_id: AuditId
    etape_id: AuditId
    artifact_id: AuditId
    result_uid: AuditId
    row_uid_source: Digest
    row_uid_cible: Digest | None = None
    evaluation_id: AuditId | None = None
    dimension: Dimension | None = None
    nature: Literal["contribution", "enrichissement", "candidat", "propagation_key", "historique"]

