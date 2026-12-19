"""Run fusionné « Écritures manuelles » : enrichissement puis catégorisation dans une seule exécution.

Un contrôle qui porte le bloc `enrichment` exécute d'abord la définition d'enrichissement (le pipeline OD), dans le
même run. Si ses contrôles de cohérence ont des KO, le run s'arrête au statut `halted` ; sinon la synthèse écrite par
l'enrichissement est archivée et la catégorisation tourne dessus, sans changement. Fournir directement la source
`synthese_od` au lancement reste une catégorisation seule.

Ce module porte la logique ; `runner.py` et les routes ne font que l'appeler.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from app.core import control_store
from app.main_pipeline_control.graph.builder import InvalidDefinitionError, validate_static
from app.main_pipeline_control.models.control_params import ControlParams, SourceParams

#: Source que l'enrichissement fournit au contrôle, fichier qu'il écrit (`nodes._write_od_outputs`) et lecture de ce
#: fichier : celle du dépôt manuel de la synthèse.
SYNTHESIS_SOURCE = "synthese_od"
SYNTHESIS_FILE = "synthese_od.csv"
SYNTHESIS_READ = {"mode": "csv", "separator": ";", "encoding": "utf-8-sig", "resolution": None, "cell_range": None}
PHASE_ENRICHMENT = "enrichment"
PHASE_CATEGORIZATION = "categorization"
#: Étapes d'un run fusionné, dans l'ordre : chaque phase et, sous elle, les quatre nœuds du graphe. Chaque phase
#: s'exécute avec un rapporteur de progression préfixé (`ProgressReporter.scope`). Libellés provisoires.
STEPS: tuple[tuple[str, str], ...] = (
    (PHASE_ENRICHMENT, "Enrichissement"),
    (f"{PHASE_ENRICHMENT}/data_ingestion", "Lecture des sources"),
    (f"{PHASE_ENRICHMENT}/data_transformation", "Enrichissement des écritures"),
    (f"{PHASE_ENRICHMENT}/process_control", "Contrôles de cohérence"),
    (f"{PHASE_ENRICHMENT}/action", "Fichiers d'enrichissement"),
    (PHASE_CATEGORIZATION, "Catégorisation"),
    (f"{PHASE_CATEGORIZATION}/data_ingestion", "Lecture de la synthèse"),
    (f"{PHASE_CATEGORIZATION}/data_transformation", "Règles, Q-1, ML, IA"),
    (f"{PHASE_CATEGORIZATION}/process_control", "Contrôle"),
    (f"{PHASE_CATEGORIZATION}/action", "Restitution"),
)


class FusedRunError(ValueError):
    """Le run fusionné ne peut pas être lancé, repris ou lu : le message est montré à l'utilisateur."""


@dataclass(frozen=True)
class FusedPlan:
    """Un lancement fusionné validé : les deux définitions et les sources de chaque phase."""

    params: ControlParams
    enrichment: ControlParams
    enrichment_path: Path
    enrichment_sources: dict[str, str]
    own_sources: dict[str, str]


def is_fused(params: ControlParams, sources: Mapping[str, str]) -> bool:
    """Vrai si ce lancement enchaîne les deux phases : bloc `enrichment` présent et synthèse non fournie."""
    return params.enrichment is not None and SYNTHESIS_SOURCE not in sources


def _enrichment_version(controls_root: Path, params: ControlParams, version: str | None) -> control_store.ControlVersion:
    reference = params.enrichment
    if reference is None:
        raise FusedRunError(f"Le contrôle {params.control_id} n'a pas de bloc d'enrichissement.")
    pinned = version or reference.version
    try:
        return control_store.read_control(controls_root, f"{reference.control_id}@{pinned}" if pinned else reference.control_id)
    except (control_store.ControlNotFoundError, ValueError) as error:
        raise FusedRunError(f"Définition d'enrichissement introuvable ou invalide ({reference.control_id}) : {error}") from None


def _disjoint(params: ControlParams, enrichment: ControlParams) -> None:
    shared = sorted(set(params.source_names) & set(enrichment.source_names))
    if shared:
        raise FusedRunError(
            f"Sources déclarées à la fois par {params.control_id} et par son enrichissement {enrichment.control_id} : {shared}."
        )


def launch_sources(controls_root: Path, params: ControlParams) -> dict[str, SourceParams]:
    """Sources à demander au lancement : celles de l'enrichissement, puis celles du contrôle sans la synthèse.

    `required` reflète ce que chaque définition exige vraiment (sources couvertes ou facultatives par construction).
    """
    enrichment = _enrichment_version(controls_root, params, None).params
    _disjoint(params, enrichment)
    merged: dict[str, SourceParams] = {}
    for definition in (enrichment, params):
        required = set(definition.required_source_names)
        for name, source in definition.data_ingestion.sources.items():
            if name != SYNTHESIS_SOURCE:
                merged[name] = source.model_copy(update={"required": name in required})
    return merged


def plan(controls_root: Path, params: ControlParams, sources: dict[str, str], *, enrichment_version: str | None = None) -> FusedPlan:
    """Valide un lancement fusionné et répartit ses sources entre les deux phases.

    La version d'enrichissement est celle demandée, sinon celle du bloc, sinon le champion. Tout refus est une
    `FusedRunError` : rien n'est lancé.
    """
    version = _enrichment_version(controls_root, params, enrichment_version)
    enrichment = version.params
    _disjoint(params, enrichment)
    own_names = set(params.source_names) - {SYNTHESIS_SOURCE}
    unknown = sorted(set(sources) - set(enrichment.source_names) - own_names)
    if unknown:
        raise FusedRunError(f"Sources inconnues pour ce lancement : {unknown}.")
    missing = sorted((set(enrichment.required_source_names) | (set(params.required_source_names) - {SYNTHESIS_SOURCE})) - set(sources))
    if missing:
        raise FusedRunError(f"Sources requises manquantes : {missing}.")
    try:
        validate_static(enrichment)
        validate_static(params)
    except InvalidDefinitionError as error:
        raise FusedRunError(f"Définition invalide : {error}") from None
    return FusedPlan(
        params=params,
        enrichment=enrichment,
        enrichment_path=version.path,
        enrichment_sources={name: path for name, path in sources.items() if name in enrichment.source_names},
        own_sources={name: path for name, path in sources.items() if name in own_names},
    )
