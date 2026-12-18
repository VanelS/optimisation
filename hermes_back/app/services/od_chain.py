"""Enchaînement enrichissement OD → catégorisation des écritures manuelles.

Au lancement de l'OD, le métier peut demander la catégorisation à la suite (``ExecutionRequest.chain``). La demande
est validée tout de suite, comme un lancement (un refus empêche l'OD de partir), puis stockée dans les métriques du run
OD (``transform_metrics.chain``, statut ``pending``). À la fin d'un OD réussi, la catégorisation démarre avec les
octets exacts de son ``synthese_od.csv``, lus comme le dépôt manuel (``;``, ``utf-8-sig``) ; deux exécutions
distinctes, liées dans les deux sens.
"""

import shutil
from pathlib import Path
from typing import Any

from loguru import logger

from app.api.schemas import ChainRequest
from app.core import control_store, repository
from app.core.database import get_connection
from app.core.utils_hash import sha256_file
from app.core.utils_io import confine
from app.main_pipeline_control.graph.builder import validate_static
from app.main_pipeline_control.orchestrator.runner import SourceMappingError, check_sources, confine_sources
from app.services.execution_manifest import CONTROL_ID as CATEGORIZATION_CONTROL_ID
from app.services.execution_manifest import MAPPING_SOURCE, prepare_execution_params
from app.services.history_store import append_event
from app.services.occurrence_service import OccurrenceService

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
        validate_static(params)
        unknown = sorted(set(chain.source_options) - set(chain.sources))
        if unknown:
            raise ChainRequestError(f"Options de lecture pour des sources non fournies : {unknown}.")
        confined = confine_sources(dict(chain.sources), inputs_root)
        missing = sorted(name for name, path in confined.items() if not Path(path).is_file())
        if missing:
            raise ChainRequestError(f"Fichiers introuvables pour la catégorisation à la suite : {missing}.")
        digests = {name: sha256_file(Path(path)) for name, path in confined.items()}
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
        # Empreintes au lancement de l'OD : un fichier remplacé depuis sous le même nom est refusé à sa fin.
        "source_sha256": digests,
        "source_options": {name: option.model_dump(exclude_none=True) for name, option in chain.source_options.items()},
    }


# ── À la fin de l'OD ────────────────────────────────────────────────────────


class ChainLaunchError(RuntimeError):
    """La catégorisation ne peut pas partir : le motif est montré sur le run OD."""


def after_run(runner: Any, run_id: str, *, inputs_root: Path, untracked_dir: Path) -> None:
    """Fin d'un run : lance la catégorisation demandée si c'est un OD réussi. Ne lève jamais.

    OD en échec : ``skipped``. OD réussi : réservation unique (``pending`` → ``launching``), copie des octets de
    ``synthese_od.csv`` sous ``inputs/chained/<run OD>/``, puis ``runner.submit`` ; ``launched`` (et ``chained_from``
    sur la catégorisation) ou ``refused`` avec son motif. Le run OD n'est jamais modifié au-delà de ``chain``.
    """
    try:
        _after_run(runner, run_id, inputs_root=inputs_root, untracked_dir=untracked_dir)
    except Exception:  # noqa: BLE001 - called from a pool callback or at startup: log, never raise
        logger.exception("enchaînement OD → catégorisation : échec inattendu pour {}", run_id)


INTERRUPTED = "Lancement interrompu par un redémarrage du serveur : lancez la catégorisation à la main."


def resume_pending(runner: Any, *, inputs_root: Path, untracked_dir: Path) -> int:
    """Au démarrage : reprend les enchaînements des OD terminés ; rend le nombre de runs OD traités.

    ``pending`` : traité comme à la fin du run (lancé, ``skipped`` ou laissé si l'OD tourne encore). ``launching`` : le
    serveur s'est arrêté pendant le lancement, on ne sait pas s'il a abouti ; refusé avec un motif plutôt que relancé.
    """
    handled = 0
    for run_id in repository.list_open_chains(runner.db_path, SOURCE_CONTROL):
        found = repository.get_execution(runner.db_path, run_id) or {}
        if found.get("status") not in (repository.STATUS_SUCCEEDED, repository.STATUS_FAILED):
            continue
        chain = (found.get("transform_metrics") or {}).get("chain") or {}
        if chain.get("status") == "launching":
            repository.set_chain(runner.db_path, run_id, {"status": "refused", "error": INTERRUPTED})
            _event(runner.db_path, found, "chain_refused", "Catégorisation à la suite non lancée", "failed", {"error": INTERRUPTED})
        else:
            after_run(runner, run_id, inputs_root=inputs_root, untracked_dir=untracked_dir)
        handled += 1
    return handled


def _after_run(runner: Any, run_id: str, *, inputs_root: Path, untracked_dir: Path) -> None:
    db_path = runner.db_path
    found = repository.get_execution(db_path, run_id)
    if found is None or found["control_id"] != SOURCE_CONTROL:
        return
    chain = (found.get("transform_metrics") or {}).get("chain")
    if not isinstance(chain, dict) or chain.get("status") != "pending":
        return
    if found["status"] == repository.STATUS_FAILED:
        repository.set_chain(db_path, run_id, {"status": "skipped"})
        return
    if found["status"] != repository.STATUS_SUCCEEDED:
        return
    reserved = repository.reserve_chain(db_path, run_id)
    if reserved is None:
        return
    try:
        submitted, digest = _launch(runner, found, reserved, inputs_root=inputs_root, untracked_dir=untracked_dir)
    except Exception as error:  # noqa: BLE001 - every refusal is shown on the OD run, never raised
        message = str(error) or type(error).__name__
        repository.set_chain(db_path, run_id, {"status": "refused", "error": message[:2000]})
        _event(db_path, found, "chain_refused", "Catégorisation à la suite non lancée", "failed", {"error": message[:2000]})
        return
    repository.set_chain(db_path, run_id, {"status": "launched", "run_id": submitted.run_id})
    repository.set_chained_from(db_path, submitted.run_id, {"run_id": run_id, "sha256": digest})
    _event(db_path, found, "chain_launched", "Catégorisation lancée à la suite", "succeeded", {"chained_run_id": submitted.run_id})
    chained = repository.get_execution(db_path, submitted.run_id)
    if chained is not None:
        _event(db_path, chained, "chained_from_od", "Synthèse issue de l'enrichissement OD", "succeeded", {"od_run_id": run_id})


def _launch(runner: Any, found: dict[str, Any], chain: dict[str, Any], *, inputs_root: Path, untracked_dir: Path) -> tuple[Any, str]:
    run_id = found["run_id"]
    synthesis = confine(untracked_dir, "runs", SOURCE_CONTROL, run_id, SYNTHESIS_FILE)
    if not synthesis.is_file():
        raise ChainLaunchError(f"L'OD n'a pas produit {SYNTHESIS_FILE} : la catégorisation n'a pas été lancée.")
    sources = dict(chain.get("sources") or {})
    confined = confine_sources(sources, inputs_root)
    missing = sorted(name for name, path in confined.items() if not Path(path).is_file())
    if missing:
        raise ChainLaunchError(f"Fichiers supprimés depuis le lancement de l'OD : {missing}.")
    expected = chain.get("source_sha256") or {}
    changed = sorted(name for name, path in confined.items() if name in expected and sha256_file(Path(path)) != expected[name])
    if changed:
        raise ChainLaunchError(f"Fichiers modifiés depuis le lancement de l'OD : {changed}.")
    directory = confine(inputs_root, "chained", run_id)
    directory.mkdir(parents=True, exist_ok=True)
    copy = directory / SYNTHESIS_FILE
    shutil.copyfile(synthesis, copy)
    digest = sha256_file(copy)
    if digest != sha256_file(synthesis):
        raise ChainLaunchError("La copie de la synthèse OD diffère de l'original.")
    reference = _reference(chain["control_id"], chain["version"])
    version = control_store.read_control(runner.controls_root, reference)
    prepared = version.params.model_copy(deep=True)
    declared = prepared.data_ingestion.sources
    declared[SYNTHESIS_SOURCE] = declared[SYNTHESIS_SOURCE].model_copy(update=SYNTHESIS_READ)
    for name, options in (chain.get("source_options") or {}).items():
        declared[name] = declared[name].model_copy(update=options)
    sources[SYNTHESIS_SOURCE] = str(copy.relative_to(inputs_root.resolve()))
    occurrences = OccurrenceService(runner.db_path, runner.controls_root)
    occurrence_id = _occurrence_for(occurrences, found)
    submitted = runner.submit(
        reference,
        sources,
        inputs_root=inputs_root,
        control_date=found.get("control_date"),
        launched_by=found.get("launched_by_name"),
        author_id=found.get("launched_by"),
        occurrence_id=occurrence_id,
        rules_source="inline",
        prepared_params=prepared,
        definition_path=version.path,
    )
    if occurrence_id is not None:
        occurrences.link_run_to_occurrence(occurrence_id, submitted.run_id, submitted.control_version)
    return submitted, digest


def _occurrence_for(occurrences: OccurrenceService, found: dict[str, Any]) -> int | None:
    """Occurrence de la catégorisation pour la période de l'OD (les occurrences sont propres à chaque contrôle).

    Comme un lancement manuel (`start_execution`) : sans période connue, celle du calendrier ou de la date de contrôle.
    """
    period_key = None
    if found.get("occurrence_id"):
        period_key = (occurrences.get_occurrence(found["occurrence_id"]) or {}).get("period_key")
    try:
        occurrence = occurrences.resolve_or_create_occurrence_for_run(
            TARGET_CONTROL, period_key=period_key, control_date=found.get("control_date")
        )
    except ValueError:
        # Période de l'OD illisible pour le calendrier de la catégorisation : celle de la date de contrôle.
        occurrence = occurrences.resolve_or_create_occurrence_for_run(TARGET_CONTROL, control_date=found.get("control_date"))
    return occurrence["id"] if occurrence else None


def _event(db_path: Path, run: dict[str, Any], action: str, description: str, result: str, metadata: dict[str, Any]) -> None:
    conn = get_connection(db_path)
    append_event(
        conn,
        control_id=str(run["control_id"]),
        action_type=action,
        description=description,
        result=result,
        system=True,
        run_id=str(run["run_id"]),
        control_version=str(run["control_version"]),
        metadata=metadata,
    )
    conn.commit()
