"""Enchaînement enrichissement OD → catégorisation des écritures manuelles.

Au lancement de l'OD, le métier peut demander la catégorisation à la suite (``ExecutionRequest.chain``). La demande
est validée tout de suite, comme un lancement (un refus empêche l'OD de partir), puis stockée dans les métriques du run
OD (``transform_metrics.chain``, statut ``pending``). À la fin d'un OD réussi, la catégorisation démarre avec les
octets exacts de son ``synthese_od.csv``, lus comme le dépôt manuel (``;``, ``utf-8-sig``) ; deux exécutions
distinctes, liées dans les deux sens.
"""

from pathlib import Path
from typing import Any

from app.api.schemas import ChainRequest
from app.core import control_store
from app.main_pipeline_control.orchestrator.runner import SourceMappingError, check_sources, confine_sources
from app.services.execution_manifest import CONTROL_ID as CATEGORIZATION_CONTROL_ID
from app.services.execution_manifest import MAPPING_SOURCE, prepare_execution_params

SOURCE_CONTROL = "od_data_generation"
TARGET_CONTROL = CATEGORIZATION_CONTROL_ID
SYNTHESIS_SOURCE = "synthese_od"
#: Nom du fichier écrit par l'OD (``nodes._write_od_outputs``) et options de lecture du dépôt manuel.
SYNTHESIS_FILE = "synthese_od.csv"
SYNTHESIS_READ = {"mode": "csv", "separator": ";", "encoding": "utf-8-sig", "resolution": None, "cell_range": None}


class ChainRequestError(ValueError):
    """Demande d'enchaînement refusée au lancement de l'OD (422)."""


def _reference(control_id: str, version: str | None) -> str:
    return f"{control_id}@{version}" if version else control_id


def validate_request(controls_root: Path, inputs_root: Path, od_control_id: str, chain: ChainRequest) -> dict[str, Any]:
    """Valide la demande comme un lancement de catégorisation ; rend le document à stocker (statut ``pending``)."""
    if od_control_id != SOURCE_CONTROL:
        raise ChainRequestError(f"La catégorisation à la suite n'est possible qu'après l'enrichissement OD ({SOURCE_CONTROL}).")
    supplied = sorted({SYNTHESIS_SOURCE, MAPPING_SOURCE} & set(chain.sources))
    if supplied:
        raise ChainRequestError(
            f"Sources à ne pas fournir pour la catégorisation à la suite : {supplied} "
            "(la synthèse vient de l'OD, les règles de l'application)."
        )
    try:
        version = control_store.read_control(controls_root, _reference(chain.control_id, chain.version))
        placeholder = {**chain.sources, SYNTHESIS_SOURCE: SYNTHESIS_FILE}
        params, sources = prepare_execution_params(version.params, placeholder, rules_source="inline")
        check_sources(params, sources)
        unknown = sorted(set(chain.source_options) - set(chain.sources))
        if unknown:
            raise ChainRequestError(f"Options de lecture pour des sources non fournies : {unknown}.")
        missing = sorted(name for name, path in confine_sources(dict(chain.sources), inputs_root).items() if not Path(path).is_file())
        if missing:
            raise ChainRequestError(f"Fichiers introuvables pour la catégorisation à la suite : {missing}.")
    except ChainRequestError:
        raise
    except control_store.ControlNotFoundError as error:
        raise ChainRequestError(f"Version de catégorisation introuvable : {error}") from None
    except (SourceMappingError, ValueError, TypeError) as error:
        raise ChainRequestError(f"Catégorisation à la suite refusée : {error}") from None
    return {
        "status": "pending",
        "control_id": chain.control_id,
        "version": version.params.version,
        "sources": dict(chain.sources),
        "source_options": {name: option.model_dump(exclude_none=True) for name, option in chain.source_options.items()},
    }
