"""Schéma d'un control_params.json. Module PUR.

Ce qui est validé ici est validé au BUILD, avant toute lecture de données
Deux vérifications ne peuvent structurellement pas s'y trouver
parce qu'elles exigent la donnée — l'existence des colonnes de règles et des
identity_columns après transformation — et sont faites au dry-run.
"""

import re
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app import config_control as cc
from app.main_pipeline_control.multisheet import covered_sources
from app.main_pipeline_control.optional_sources import optional_by_design

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Version = Annotated[str, StringConstraints(pattern=r"^v\d{3}$")]

EXCEL_RANGE_PATTERN = re.compile(r"^[A-Z]{1,3}\d{1,7}:[A-Z]{1,3}\d{1,7}$")
NESTED_QUANTIFIER_PATTERN = re.compile(r"\([^)]*[+*]\)[+*]")
MAX_REGEX_LENGTH = 200


class InvalidOperatorError(ValueError):
    """Un opérateur du DSL est utilisé avec une arité ou un champ incorrect."""


class Operator(StrEnum):
    """Opérateurs du DSL de règles."""

    EQ = "eq"
    NE = "ne"
    LT = "lt"
    LE = "le"
    GT = "gt"
    GE = "ge"
    BETWEEN = "between"
    BETWEEN_EXCLUSIVE = "between_exclusive"
    IN = "in"
    NOT_IN = "not_in"
    IS_NULL = "is_null"
    NOT_NULL = "not_null"
    CONTAINS = "contains"
    STARTS_WITH = "starts_with"
    MATCHES = "matches"
    COL_EQ = "col_eq"
    COL_LT = "col_lt"
    COL_GT = "col_gt"


SCALAR_OPS = frozenset({Operator.EQ, Operator.NE, Operator.LT, Operator.LE, Operator.GT, Operator.GE})
RANGE_OPS = frozenset({Operator.BETWEEN, Operator.BETWEEN_EXCLUSIVE})
LIST_OPS = frozenset({Operator.IN, Operator.NOT_IN})
VALUELESS_OPS = frozenset({Operator.IS_NULL, Operator.NOT_NULL})
TEXT_OPS = frozenset({Operator.CONTAINS, Operator.STARTS_WITH, Operator.MATCHES})
CROSS_COLUMN_OPS = frozenset({Operator.COL_EQ, Operator.COL_LT, Operator.COL_GT})


class Base(BaseModel):
    """Refuse tout champ inconnu : une faute de frappe dans une clé de JSON doit
    échouer, pas être ignorée en silence."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# Nœud 1 — ingestion
# ---------------------------------------------------------------------------
class HeaderParams(Base):
    """En-tête d'une source Excel."""

    rows: int = Field(default=1, ge=1, le=5)
    concat_separator: str = cc.DEFAULT_HEADER_SEPARATOR


class Anchor(Base):
    """Ancre d'une plage résolue : le début est fixe, la fin est une règle."""

    sheet: str
    first_data_row: int = Field(ge=1)
    first_col: str = Field(pattern=r"^[A-Z]{1,3}$")
    last_col: str = Field(pattern=r"^[A-Z]{1,3}$")


class EndRule(Base):
    """Règle de fin de bloc.

    Une plage à bornes fixes est fausse dès que le fichier change de hauteur — et
    c'est le cas normal d'un fichier mensuel.
    """

    kind: Literal["until_blank", "fixed_row"] = "until_blank"
    last_row: int | None = Field(default=None, ge=1)
    exclude_rows_matching: str | None = cc.TOTAL_ROW_PATTERN

    @model_validator(mode="after")
    def _fixed_requires_last_row(self) -> Self:
        if self.kind == "fixed_row" and self.last_row is None:
            raise ValueError("end_rule.kind='fixed_row' exige last_row")
        return self


class ResolutionParams(Base):
    """Trace de la résolution de plage par agent, et garde-fous à l'exécution."""

    mode: Literal["frozen", "each_run"] = "frozen"
    resolved_at: str | None = None
    resolved_by: str | None = None
    anchor: Anchor | None = None
    end_rule: EndRule = Field(default_factory=EndRule)
    header_signature: str | None = None
    expected_row_count: int | None = Field(default=None, ge=0)
    row_count_tolerance: float = Field(default=cc.DEFAULT_VOLUME_TOLERANCE, ge=0.0, le=1.0)
    rationale: str | None = None

    @model_validator(mode="after")
    def _frozen_requires_its_guards(self) -> Self:
        """« frozen » exige les TROIS gardes de §5.2e, pas l'une OU l'autre.

        La révision précédente acceptait « anchor ou header_signature ». Un contrôle
        avec une ancre seule passait la validation, ne vérifiait RIEN à l'exécution,
        et `degraded_mode` répondait False — l'UI l'aurait présenté comme protégé.
        """
        if self.mode != "frozen":
            return self
        missing = [
            name
            for name, value in (
                ("anchor", self.anchor),
                ("header_signature", self.header_signature),
                ("expected_row_count", self.expected_row_count),
            )
            if value is None
        ]
        if missing:
            raise ValueError(
                f"resolution.mode='frozen' exige {missing} : sans eux, aucune "
                "vérification de structure n'est possible à l'exécution, et le "
                "contrôle lirait de travers en silence."
            )
        return self

    @property
    def protected(self) -> bool:
        """Vrai quand les trois vérifications de §5.2e peuvent réellement s'exercer."""
        return (
            self.mode == "frozen" and self.anchor is not None and self.header_signature is not None and self.expected_row_count is not None
        )


class SourceParams(Base):
    """Une entrée nommée du nœud 1. Le CHEMIN n'est pas ici : il est fourni à
    l'exécution."""

    mode: Literal["xlsx", "xlsb", "csv", "dset", "bdd"] = "xlsx"
    sheet: str | None = None
    cell_range: str | None = None
    header: HeaderParams = Field(default_factory=HeaderParams)
    separator: Literal[",", ";", "\t", "|"] = ","
    encoding: Literal["utf-8", "utf-8-sig", "latin-1", "cp1252"] = "utf-8-sig"
    decimal_separator: Literal[".", ","] = "."
    instruction: str | None = None
    resolution: ResolutionParams | None = None
    connection_ref: str | None = None
    sql_ref: str | None = None
    required: bool = True

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if self.cell_range is not None and not EXCEL_RANGE_PATTERN.match(self.cell_range):
            raise ValueError(f"cell_range invalide : {self.cell_range!r}. Attendu « B4:H128 ».")
        if self.mode in ("xlsx", "xlsb"):
            if not (self.cell_range or self.instruction or self.resolution):
                raise ValueError(
                    f"une source {self.mode} exige cell_range, instruction ou resolution — les trois à null ne décrivent rien à lire."
                )
            if self.sheet is None and self.resolution is None:
                raise ValueError(f"une source {self.mode} exige sheet (ou une resolution qui le porte)")
        elif self.mode in ("csv", "dset"):
            pass  # CSV / dset ne demandent ni sheet, ni cell_range — juste un chemin à l'exécution
        elif self.connection_ref is None or self.sql_ref is None:
            raise ValueError("une source bdd exige connection_ref et sql_ref")
        return self

    @property
    def degraded_mode(self) -> bool:
        """Vrai quand aucune vérification de structure ne s'exercera à l'exécution.

        Répond sur ce qui est RÉELLEMENT vérifié, pas sur la présence d'un bloc
        `resolution` : un bloc incomplet, ou un mode `each_run`, ne protège de rien,
        et l'annoncer comme protégé est pire que ne rien annoncer.
        """
        return self.resolution is None or not self.resolution.protected


class DataIngestionParams(Base):
    """Le bloc de sources. Un contrôle en déclare une ou plusieurs."""

    sources: dict[Identifier, SourceParams] = Field(min_length=1)


# ---------------------------------------------------------------------------
# Nœud 2 — transformation
# ---------------------------------------------------------------------------
class DataTransformationParams(Base):
    """Le JSON ne porte qu'une RÉFÉRENCE, dans les deux moteurs."""

    engine: Literal["python", "sql", "none"]
    transform_ref: str | None = None
    sql_ref: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if self.engine == "python" and not self.transform_ref:
            raise ValueError("engine='python' exige transform_ref")
        if self.engine == "sql":
            if not self.sql_ref:
                raise ValueError("engine='sql' exige sql_ref")
            if self.params:
                raise ValueError("engine='sql' n'accepte pas de params : la requête est versionnée")
        if self.engine == "none" and (self.transform_ref or self.sql_ref):
            raise ValueError("engine='none' n'accepte ni transform_ref ni sql_ref")
        return self


# ---------------------------------------------------------------------------
# Nœud 3 — le juge
# ---------------------------------------------------------------------------
class Condition(Base):
    """Un prédicat élémentaire.

    `value` porte toujours un LITTÉRAL et `other_column` toujours un nom de colonne.
    La révision 1 faisait porter les deux à `value` : Pydantic ne pouvait pas
    trancher, et un contrôle où une colonne s'appelle « 1000 » devenait ambigu.
    """

    column: str
    op: Operator
    value: Any = None
    other_column: str | None = None

    @model_validator(mode="after")
    def _validate_arity(self) -> Self:
        self._check_column_not_reserved()
        if self.op in CROSS_COLUMN_OPS:
            self._check_cross_columns()
        elif self.op in VALUELESS_OPS:
            self._check_without_value()
        else:
            self._check_with_value()
        return self

    def _check_column_not_reserved(self) -> None:
        for name in (self.column, self.other_column):
            if name in cc.RESERVED_COLUMNS:
                raise InvalidOperatorError(f"colonne réservée : {name!r} est posée par HERMES et ne peut pas être la cible d'une règle.")

    def _check_cross_columns(self) -> None:
        if not self.other_column:
            raise InvalidOperatorError(f"op={self.op} exige other_column")
        if self.value is not None:
            raise InvalidOperatorError(f"op={self.op} n'accepte pas value, seulement other_column")

    def _check_without_value(self) -> None:
        if self.value is not None or self.other_column is not None:
            raise InvalidOperatorError(f"op={self.op} n'accepte ni value ni other_column")

    def _check_with_value(self) -> None:
        if self.other_column is not None:
            raise InvalidOperatorError(f"op={self.op} n'accepte pas other_column")
        if self.value is None:
            raise InvalidOperatorError(f"op={self.op} exige value")
        if self.op in RANGE_OPS:
            if not isinstance(self.value, list | tuple) or len(self.value) != 2:
                raise InvalidOperatorError(f"op={self.op} exige value = [borne_basse, borne_haute]")
            # `value` est typé Any ; sa forme de liste vient d'être vérifiée
            # juste au-dessus, mais pylint ne peut pas le déduire.
            # pylint: disable=unsubscriptable-object
            if self.value[0] > self.value[1]:
                raise InvalidOperatorError(f"op={self.op} : bornes inversées {self.value!r}")
        if self.op in LIST_OPS and not isinstance(self.value, list | tuple):
            raise InvalidOperatorError(f"op={self.op} exige value = [...]")
        if self.op in TEXT_OPS and not isinstance(self.value, str):
            raise InvalidOperatorError(f"op={self.op} exige value = une chaîne")
        if self.op is Operator.MATCHES:
            self._check_regex(str(self.value))

    @staticmethod
    def _check_regex(pattern: str) -> None:
        """Plafonne la regex. Sans plafond, une regex catastrophique bloque un
        worker du pool pendant un temps non borné, et il n'y en a que MAX_WORKERS."""
        if len(pattern) > MAX_REGEX_LENGTH:
            raise InvalidOperatorError(f"regex trop longue ({len(pattern)} > {MAX_REGEX_LENGTH} caractères)")
        if NESTED_QUANTIFIER_PATTERN.search(pattern):
            raise InvalidOperatorError(f"regex à quantification imbriquée refusée : {pattern!r} — risque de temps d'exécution non borné.")
        try:
            re.compile(pattern)
        except re.error as err:
            raise InvalidOperatorError(f"regex invalide : {pattern!r} ({err})") from err


RuleText = Annotated[str, StringConstraints(max_length=2000)]


class Rule(Base):
    """Une règle. Un seul mode de composition, pas d'imbrication en v1."""

    name: str = Field(min_length=1, max_length=120)
    status: str = Field(min_length=1, max_length=40)
    enabled: bool = True
    any_of: list[Condition] | None = None
    all_of: list[Condition] | None = None
    none_of: list[Condition] | None = None
    description: RuleText | dict[Literal["fr", "en"], RuleText] | None = None
    """Ce que fait la règle, en toutes lettres : une chaîne, ou une par langue de l'interface.
    Sans elle, le front génère une phrase à partir des conditions."""

    @model_validator(mode="after")
    def _single_mode(self) -> Self:
        modes = [m for m in (self.any_of, self.all_of, self.none_of) if m is not None]
        if len(modes) != 1:
            raise ValueError(
                f"règle {self.name!r} : exactement un de any_of / all_of / none_of. "
                "Une règle qui aurait besoin de plus de profondeur est le signe qu'il en faut deux."
            )
        if not modes[0]:
            raise ValueError(f"règle {self.name!r} : la composition est vide")
        return self

    @property
    def conditions(self) -> list[Condition]:
        """Les conditions, quel que soit le mode de composition."""
        return self.any_of or self.all_of or self.none_of or []

    @property
    def mode(self) -> Literal["any_of", "all_of", "none_of"]:
        """Le mode de composition retenu."""
        if self.any_of is not None:
            return "any_of"
        return "all_of" if self.all_of is not None else "none_of"


class ProcessControlParams(Base):
    """Le bloc du juge."""

    identity_columns: list[str] = Field(default_factory=list)
    default_status: str = cc.STATUS_OK
    rules: list[Rule] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if self.rules and not self.identity_columns:
            raise ValueError(
                "identity_columns est obligatoire dès qu'une règle existe : sans clé "
                "métier, une anomalie ne peut pas être rapprochée d'une exécution à "
                "l'autre et le suivi des dispositions est impossible."
            )
        names = [r.name for r in self.rules]
        if len(names) != len(set(names)):
            raise ValueError("deux règles portent le même nom : control_rule deviendrait ambigu")
        reserved = set(self.identity_columns) & set(cc.RESERVED_COLUMNS)
        if reserved:
            raise ValueError(f"identity_columns ne peut pas contenir de colonne réservée: {reserved}")
        return self

    @property
    def declared_statuses(self) -> tuple[str, ...]:
        """Tous les statuts possibles, personnalisés compris.

        Sert aux métriques : sans cette liste, les lignes portant un statut maison
        disparaissent de la synthèse et le total ne tombe plus juste.
        """
        seen = [self.default_status, *(r.status for r in self.rules)]
        return tuple(dict.fromkeys(seen))


# ---------------------------------------------------------------------------
# Nœud 4 — action
# ---------------------------------------------------------------------------
class ActionParams(Base):
    """Le bloc de restitution. L'Excel est écrit quoi qu'il arrive, sauf contrôles en CSV seul (nodes.CSV_ONLY_CONTROLS)."""

    action: bool = False
    create_report: bool = False
    format: Literal["pdf", "docx"] | None = None
    template_id: str | None = None
    send: bool = False
    send_target: str | None = None

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if self.create_report:
            if not self.action:
                raise ValueError("create_report=true exige action=true")
            if not self.format or not self.template_id:
                raise ValueError("create_report=true exige format et template_id")
        if self.send and not self.action:
            raise ValueError("send=true exige action=true")
        return self


# ---------------------------------------------------------------------------
# Le document
# ---------------------------------------------------------------------------
class EnrichmentRef(Base):
    """Contrôle d'enrichissement exécuté avant ce contrôle, dans le même run (`orchestrator/fused_run.py`)."""

    control_id: Identifier
    version: Version | None = None
    """Absent : la version champion de l'enrichissement au lancement, figée dans le run."""


class ControlParams(Base):
    """Un control_params.json validé.

    Le champ `version` n'existe PAS dans le document : il est dérivé du nom de
    fichier par `with_version`. Il vivait en double dans la
    révision 1, et c'était le champ interne qui partait dans MLflow — tous les runs
    d'un contrôle neuf étaient étiquetés de la version de l'exemple recopié.
    """

    control_id: Identifier
    label: str = Field(min_length=1, max_length=200)
    description: str = ""
    owner: str = ""
    created_at: str = ""
    # ── Champs enrichis (maquette §2.1) ──────────────────────────────────
    manager: str | None = None
    section_code: str | None = None
    kure_status: str | None = None
    procedure: dict[str, Any] | None = None
    periodicity: Literal["monthly", "quarterly", "semi-annual", "annual"] | None = None
    """Périodicité du contrôle — pilote le sélecteur de date dans l'UI."""
    # ── Champs planning ──────────────────────────────────────────────────
    risk_level: Literal["bas", "moyen", "élevé", "critique"] | None = None
    """Niveau de risque du contrôle."""
    planning: dict[str, Any] | None = None
    """Données de planification du contrôle (steps, dates, category)."""

    data_ingestion: DataIngestionParams
    data_transformation: DataTransformationParams
    process_control: ProcessControlParams
    action: ActionParams = Field(default_factory=ActionParams)

    reference_tables: dict[str, list[dict[str, str]]] | None = None
    """Tables de paramétrage enregistrées avec la version (feuille → lignes). Voir
    `app/services/reference_tables.py`. Absent : le paramétrage vient d'un fichier déposé."""

    enrichment: EnrichmentRef | None = None
    """Run fusionné : ce contrôle d'enrichissement tourne d'abord et fournit la source `synthese_od`. Absent : le
    contrôle lit toutes ses sources au lancement."""

    version: Version = "v001"

    @model_validator(mode="after")
    def _cross_block_consistency(self) -> Self:
        if self.data_transformation.engine == "none" and len(self.data_ingestion.sources) > 1:
            raise ValueError(
                "engine='none' est refusé avec plusieurs sources : sans transformation, "
                "il n'y a pas de règle pour décider quoi faire de la seconde."
            )
        return self

    def with_version(self, version: str) -> "ControlParams":
        """Renvoie une copie portant la version dérivée du nom de fichier."""
        return self.model_copy(update={"version": version})

    @property
    def source_names(self) -> tuple[str, ...]:
        """Les noms de sources déclarés, dans l'ordre du document."""
        return tuple(self.data_ingestion.sources)

    @property
    def required_source_names(self) -> tuple[str, ...]:
        """Les sources obligatoires, dans l'ordre du document."""
        covered = covered_sources(self.control_id, self.reference_tables) | optional_by_design(self.control_id)
        return tuple(name for name, source in self.data_ingestion.sources.items() if source.required and name not in covered)

    @property
    def optional_source_names(self) -> tuple[str, ...]:
        """Les sources facultatives, dans l'ordre du document."""
        covered = covered_sources(self.control_id, self.reference_tables) | optional_by_design(self.control_id)
        return tuple(name for name, source in self.data_ingestion.sources.items() if not source.required or name in covered)
