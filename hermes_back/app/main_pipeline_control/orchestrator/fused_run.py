"""Run fusionné « Écritures manuelles » : enrichissement puis catégorisation dans une seule exécution.

Un contrôle qui porte le bloc `enrichment` exécute d'abord la définition d'enrichissement (le pipeline OD), dans le
même run. Si ses contrôles de cohérence ont des KO, le run s'arrête au statut `halted` ; sinon la synthèse écrite par
l'enrichissement est archivée et la catégorisation tourne dessus, sans changement. Fournir directement la source
`synthese_od` au lancement reste une catégorisation seule.

Ce module porte la logique ; `runner.py` et les routes ne font que l'appeler.
"""

import json
import shutil
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core import control_store, repository
from app.core.utils_hash import sha256_file
from app.core.utils_io import confine, now_iso
from app.main_pipeline_control.graph.builder import InvalidDefinitionError, validate_static
from app.main_pipeline_control.graph.state import ControlState
from app.main_pipeline_control.models.control_params import ControlParams, SourceParams
from app.main_pipeline_control.step2_data_transformation.transform.categorization_steps import Q1_SOURCE
from app.services.audit_settings import AuditResourceLimits, capture_audit_settings, load_audit_settings
from app.services.execution_manifest import CONTROL_ID as CATEGORIZATION_CONTROL_ID
from app.services.execution_manifest import capture_execution_inputs, discard_execution_capture

#: Source que l'enrichissement fournit au contrôle, fichier qu'il écrit (`nodes._write_od_outputs`) et lecture de ce
#: fichier : celle du dépôt manuel de la synthèse.
SYNTHESIS_SOURCE = "synthese_od"
SYNTHESIS_FILE = "synthese_od.csv"
SYNTHESIS_READ = {"mode": "csv", "separator": ";", "encoding": "utf-8-sig", "resolution": None, "cell_range": None}
#: Seul contrôle qui écrit cette synthèse (`nodes._write_od_outputs`) : le seul enrichissement possible.
ENRICHMENT_CONTROL_ID = "od_data_generation"
PHASE_ENRICHMENT = "enrichment"
PHASE_CATEGORIZATION = "categorization"
#: Copies des sources propres au contrôle (Q-1), figées au lancement dans le répertoire du run. Pas sous
#: `execution_captures` : la réconciliation du démarrage y supprime tout dossier qu'aucun manifeste ne référence.
FROZEN_DIR = "frozen_inputs"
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


class PhaseNotFoundError(FusedRunError):
    """La phase demandée n'existe pas pour ce run (run non fusionné, phase inconnue ou pas encore atteinte)."""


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


def _fusable(params: ControlParams) -> None:
    """Refuse un bloc `enrichment` qui ne peut pas donner un run fusionné, avant qu'un enrichissement ne tourne pour rien."""
    if params.control_id != CATEGORIZATION_CONTROL_ID:
        raise FusedRunError(f"Seul le contrôle {CATEGORIZATION_CONTROL_ID} peut porter un enrichissement ({params.control_id}).")
    reference = params.enrichment
    if reference is not None and reference.control_id != ENRICHMENT_CONTROL_ID:
        raise FusedRunError(
            f"Seul le contrôle {ENRICHMENT_CONTROL_ID} peut servir d'enrichissement : lui seul écrit {SYNTHESIS_FILE} "
            f"({reference.control_id})."
        )
    if SYNTHESIS_SOURCE not in params.data_ingestion.sources:
        raise FusedRunError(
            f"Le contrôle {params.control_id} doit déclarer la source {SYNTHESIS_SOURCE} : c'est celle que son enrichissement lui fournit."
        )


def enrichment_params(controls_root: Path, params: ControlParams, *, version: str | None = None) -> ControlParams:
    """Définition d'enrichissement d'un contrôle fusionné : la version demandée, sinon celle de son bloc, sinon le champion."""
    return _enrichment_version(controls_root, params, version).params


def check_document(controls_root: Path, document: Mapping[str, Any]) -> None:
    """Refuse d'enregistrer une version dont le bloc `enrichment` ne peut pas donner un run fusionné.

    L'enrichissement doit être le traitement OD, lisible, ses noms de sources disjoints de ceux du contrôle, et le
    contrôle doit déclarer la source `synthese_od`. Sans bloc : rien à vérifier.
    """
    if not document.get("enrichment"):
        return
    params = ControlParams.model_validate(dict(document))
    _fusable(params)
    launch_sources(controls_root, params)


def launch_sources(controls_root: Path, params: ControlParams, *, enrichment_version: str | None = None) -> dict[str, SourceParams]:
    """Sources à demander au lancement : celles de l'enrichissement, puis celles du contrôle sans la synthèse.

    `required` reflète ce que chaque définition exige vraiment (sources couvertes ou facultatives par construction).
    `enrichment_version` : version figée par un run d'origine (relance), sinon celle du bloc ou le champion.
    """
    enrichment = _enrichment_version(controls_root, params, enrichment_version).params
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
    _fusable(params)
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


# --- lancement ---------------------------------------------------------------------------------------------------------


def check_files(confined: Mapping[str, str]) -> None:
    """Refuse le lancement si un fichier source manque : avant toute copie et toute ligne en base."""
    missing = sorted(name for name, path in confined.items() if not Path(path).is_file())
    if missing:
        raise FusedRunError(f"Fichiers sources introuvables : {missing}.")


def read_options(plan: FusedPlan, options: Mapping[str, Mapping[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Options de lecture choisies au lancement pour des sources de l'enrichissement, vérifiées (avant toute copie)."""
    chosen = {name: dict(option) for name, option in (options or {}).items() if option}
    unknown = sorted(set(chosen) - set(plan.enrichment.source_names))
    if unknown:
        raise FusedRunError(f"Options de lecture pour des sources inconnues de l'enrichissement : {unknown}.")
    return chosen


def freeze_own_sources(plan: FusedPlan, confined: Mapping[str, str], run_dir: Path) -> dict[str, dict[str, str]]:
    """Fige les sources propres au contrôle : copie sous `run_dir/frozen_inputs/<source>/`, nom d'origine et empreinte.

    Un fichier remplacé pendant l'enrichissement n'a alors aucun effet sur la catégorisation.
    """
    frozen: dict[str, dict[str, str]] = {}
    for name in plan.own_sources:
        source = Path(confined[name])
        destination = run_dir / FROZEN_DIR / name / source.name
        try:
            destination.parent.mkdir(parents=True, exist_ok=False)
            shutil.copyfile(source, destination)
        except OSError as error:
            discard_frozen(run_dir)
            raise FusedRunError(f"Source {name} illisible ({source.name}) : {type(error).__name__}.") from None
        frozen[name] = {"path": str(destination), "original_reference": source.name, "sha256": sha256_file(destination)}
    return frozen


def discard_frozen(run_dir: Path) -> None:
    """Retire les copies figées d'un lancement qui n'a pas abouti, et le répertoire du run s'il est vide."""
    shutil.rmtree(run_dir / FROZEN_DIR, ignore_errors=True)
    try:
        run_dir.rmdir()
    except OSError:
        pass


def launch_state(
    plan: FusedPlan,
    frozen: dict[str, dict[str, str]],
    *,
    definition_path: Path,
    deviations: list[dict[str, Any]] | None = None,
    enrichment_read_options: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Bloc `transform_metrics.fusion` écrit à la création du run.

    `launch` porte ce que la capture différée et la reprise rejouent à l'identique (paramètres préparés, définition,
    écarts) et les options de lecture choisies au lancement pour des sources de l'enrichissement : ces données ne
    sortent pas par l'API (`public_metrics`). Elles sont écrites en texte JSON et relues par `launch_of`.
    """
    launch = {
        "run_params": plan.params.model_dump(mode="json"),
        "definition_path": str(definition_path),
        "deviations": list(deviations or []),
        "enrichment_read_options": {name: dict(option) for name, option in (enrichment_read_options or {}).items()},
    }
    return {
        "enrichment_control_id": plan.enrichment.control_id,
        "enrichment_version": plan.enrichment.version,
        "phase": PHASE_ENRICHMENT,
        "frozen_sources": frozen,
        "launch": json.dumps(launch, ensure_ascii=False),
    }


def launch_of(fusion: Mapping[str, Any] | None) -> dict[str, Any]:
    """Données de lancement d'un run fusionné (`fusion.launch`), telles qu'elles ont été écrites.

    Elles sont stockées en texte : fusionnées comme un objet dans les métriques (`json_patch`), leurs clés à `null`
    seraient retirées, et la reprise ne rejouerait plus le lancement à l'identique.
    """
    raw = (fusion or {}).get("launch")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return dict(raw) if isinstance(raw, dict) else {}


def launch_read_options(
    fusion: Mapping[str, Any] | None, stored: ControlParams
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Options de lecture du lancement d'un run fusionné : (sources du contrôle, sources de son enrichissement).

    Celles du contrôle se lisent dans les paramètres préparés au lancement, par différence avec la version
    enregistrée (`stored`) ; celles de l'enrichissement sont écrites telles quelles. Une relance les rejoue : elle
    relit ses fichiers comme le run d'origine.
    """
    launch = launch_of(fusion)
    launched = ((launch.get("run_params") or {}).get("data_ingestion") or {}).get("sources") or {}
    own: dict[str, dict[str, Any]] = {}
    for name, source in stored.data_ingestion.sources.items():
        origin = launched.get(name) or {}
        changed = {
            key: origin[key] for key in ("separator", "encoding") if origin.get(key) is not None and origin[key] != getattr(source, key)
        }
        if changed:
            own[name] = changed
    theirs = {name: dict(option) for name, option in (launch.get("enrichment_read_options") or {}).items() if option}
    return own, theirs


def audit_concurrency(params: ControlParams, own_sources: Iterable[str]) -> int | None:
    """Nombre de runs audités admis à la fois si la catégorisation de ce run sera auditée, sinon None.

    Même décision que la capture (`capture_audit_settings` sur les entrées de la phase 2), prise dès le lancement
    ou la reprise : en isolation `process`, la capacité d'audit se compte dans le serveur, avant que le manifeste
    existe.
    """
    names = (SYNTHESIS_SOURCE, *own_sources)
    settings = capture_audit_settings(params.control_id, params.version, names, load_audit_settings())
    if not settings["enabled"]:
        return None
    return AuditResourceLimits(**settings["resource_limits"]).concurrent_runs


# --- phase 1 -----------------------------------------------------------------------------------------------------------


def state(execution: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Bloc `fusion` d'une ligne d'exécution, ou None si le run n'est pas fusionné."""
    fusion = ((execution or {}).get("transform_metrics") or {}).get("fusion")
    return fusion if isinstance(fusion, dict) and fusion else None


def enrichment_pending(execution: Mapping[str, Any] | None) -> bool:
    """Vrai si la phase d'enrichissement de ce run reste à exécuter."""
    fusion = state(execution)
    if fusion is None or fusion.get("phase") != PHASE_ENRICHMENT:
        return False
    return not ((execution or {}).get("transform_metrics") or {}).get(PHASE_ENRICHMENT)


def enrichment_run(controls_root: Path, fusion: Mapping[str, Any], sources: Mapping[str, str]) -> tuple[ControlParams, dict[str, str]]:
    """Définition d'enrichissement à la version figée au lancement, et celles des sources du run qui lui reviennent."""
    reference = f"{fusion['enrichment_control_id']}@{fusion['enrichment_version']}"
    try:
        enrichment = control_store.read_control(controls_root, reference).params
    except (control_store.ControlNotFoundError, ValueError) as error:
        raise FusedRunError(f"Définition d'enrichissement introuvable ou invalide ({reference}) : {error}") from None
    # Séparateur ou encodage choisis à l'aperçu : la version stockée ne change pas, ce run lit avec ces options.
    for name, option in (launch_of(fusion).get("enrichment_read_options") or {}).items():
        if name in enrichment.data_ingestion.sources and option:
            enrichment.data_ingestion.sources[name] = enrichment.data_ingestion.sources[name].model_copy(update=dict(option))
    return enrichment, {name: path for name, path in sources.items() if name in enrichment.source_names}


def enrichment_result(final: ControlState, enrichment: ControlParams, run_dir: Path, *, duration_s: float) -> dict[str, Any]:
    """Résultat de la phase 1, écrit dans `transform_metrics.enrichment` : il décide de la porte et sert la reprise."""
    synthesis = run_dir / SYNTHESIS_FILE
    if not synthesis.is_file():
        raise FusedRunError(f"L'enrichissement {enrichment.control_id} n'a pas écrit {SYNTHESIS_FILE}.")
    counts = {str(status): int(count) for status, count in (final.get("status_counts") or {}).items()}
    return {
        "control_id": enrichment.control_id,
        "control_version": enrichment.version,
        "status_counts": counts,
        "n_rows": sum(counts.values()),
        "rules": [rule.model_dump(mode="json") for rule in enrichment.process_control.rules],
        "processed_path": str(final.get("processed_path") or ""),
        "source_shas": dict(final.get("source_shas") or {}),
        "synthesis_sha256": sha256_file(synthesis),
        "transform_metrics": dict(final.get("transform_metrics") or {}),
        "duration_s": round(duration_s, 3),
    }


def blocked(result: Mapping[str, Any]) -> bool:
    """La porte : l'enrichissement a des KO de cohérence. Les statuts `pending` ne bloquent pas."""
    return int((result.get("status_counts") or {}).get("ko") or 0) > 0


# --- phase 2 -----------------------------------------------------------------------------------------------------------


def _unchanged(path: Path, sha256: str, what: str) -> None:
    if not path.is_file() or sha256_file(path) != sha256:
        raise FusedRunError(f"{what} a changé depuis son enregistrement : la catégorisation ne peut pas partir dessus.")


def _phase_two_inputs(execution: Mapping[str, Any], untracked_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Entrées de la catégorisation d'un run fusionné, vérifiées : (chemins, noms d'origine) par source."""
    fusion = state(execution)
    result = (execution.get("transform_metrics") or {}).get(PHASE_ENRICHMENT)
    if fusion is None or not result:
        raise FusedRunError("Ce run n'a pas de résultat d'enrichissement.")
    synthesis = confine(untracked_dir, "runs", result["control_id"], str(execution["run_id"]), SYNTHESIS_FILE)
    _unchanged(synthesis, result["synthesis_sha256"], "La synthèse de l'enrichissement")
    sources = {SYNTHESIS_SOURCE: str(synthesis)}
    references = {SYNTHESIS_SOURCE: SYNTHESIS_FILE}
    for name, entry in (fusion.get("frozen_sources") or {}).items():
        _unchanged(Path(entry["path"]), entry["sha256"], f"La source figée {name}")
        sources[name] = entry["path"]
        references[name] = entry["original_reference"]
    return sources, references


def capture_categorization(
    db_path: Path,
    params: ControlParams,
    definition_path: Path,
    execution: Mapping[str, Any],
    *,
    untracked_dir: Path,
    control_date: str | None,
) -> tuple[ControlParams, dict[str, str]]:
    """Capture différée : archive la synthèse écrite par l'enrichissement et les sources figées au lancement.

    Les octets archivés sont ceux de la phase 1 (empreinte vérifiée avant et après la copie) ; la synthèse est lue
    comme un dépôt manuel (`SYNTHESIS_READ`). Le manifeste est enregistré sur la ligne d'exécution et la phase passe
    à `categorization` : la suite du run est celle d'une catégorisation lancée avec ces entrées. Rend les
    paramètres et les sources archivées.
    """
    sources, references = _phase_two_inputs(execution, untracked_dir)
    fusion = state(execution) or {}
    result = execution["transform_metrics"][PHASE_ENRICHMENT]
    run_id = str(execution["run_id"])
    prepared = params.model_copy(deep=True)
    prepared.data_ingestion.sources[SYNTHESIS_SOURCE] = prepared.data_ingestion.sources[SYNTHESIS_SOURCE].model_copy(update=SYNTHESIS_READ)
    selection = (fusion.get("steps") or {}).get("selection")
    if selection is not None:
        # Étapes choisies à la reprise : figées dans les options du run, donc rejouées à l'identique.
        prepared.data_transformation.params["steps"] = dict(selection)
        history = prepared.data_ingestion.sources.get(Q1_SOURCE)
        if not selection.get("q1") and history is not None and not history.required:
            # Q-1 décoché : son historique, facultatif, n'est ni archivé ni lu par la catégorisation.
            sources.pop(Q1_SOURCE, None)
            references.pop(Q1_SOURCE, None)
    capture = capture_execution_inputs(
        prepared,
        sources,
        run_id=run_id,
        archive_root=untracked_dir / "execution_captures",
        definition_path=definition_path,
        parent_run_id=execution.get("parent_run_id"),
        deviations=launch_of(fusion).get("deviations"),
        control_date=control_date,
        original_references=references,
    )
    try:
        if capture.manifest["inputs"][SYNTHESIS_SOURCE]["sha256"] != result["synthesis_sha256"]:
            raise FusedRunError("La synthèse de l'enrichissement a changé pendant son archivage.")
        repository.set_execution_manifest(db_path, run_id, manifest=capture.manifest)
        repository.set_run_metrics(db_path, run_id, {"fusion": {"phase": PHASE_CATEGORIZATION}})
    except BaseException:
        discard_execution_capture(capture)
        raise
    return prepared, capture.sources


# --- reprise -----------------------------------------------------------------------------------------------------------


def resume_inputs(execution: Mapping[str, Any] | None, untracked_dir: Path) -> tuple[ControlParams, dict[str, str]]:
    """Ce qu'il faut pour reprendre un run arrêté : les paramètres préparés à son lancement et ses sources.

    Refuse (`FusedRunError`, le run reste `halted`) si le run n'est pas un run fusionné arrêté, si la synthèse ou
    une source figée n'a plus l'empreinte enregistrée, ou si la définition du lancement n'existe plus. Les paramètres
    sont ceux du lancement : un nouveau champion du contrôle ou de son enrichissement n'y change rien.
    """
    fusion = state(execution)
    if execution is None or fusion is None or execution.get("status") != repository.STATUS_HALTED:
        raise FusedRunError("Seul un run arrêté à l'enrichissement peut être repris.")
    _phase_two_inputs(execution, untracked_dir)
    launch = launch_of(fusion)
    try:
        params = ControlParams.model_validate(launch["run_params"])
    except (KeyError, ValueError) as error:
        raise FusedRunError(f"Paramètres de lancement illisibles pour ce run arrêté ({type(error).__name__}).") from None
    if params.control_id != execution.get("control_id") or params.version != execution.get("control_version"):
        raise FusedRunError("Les paramètres de lancement ne correspondent pas à ce run arrêté.")
    # La capture différée archive la définition du lancement : sans elle, le run repris échouerait dans son worker.
    if not Path(str(launch.get("definition_path") or "")).is_file():
        raise FusedRunError("La définition utilisée au lancement n'existe plus : relancez ce run au lieu de le reprendre.")
    return params, dict(execution.get("sources") or {})


def acceptance(execution: Mapping[str, Any], *, author_id: str | None, launched_by: str | None) -> dict[str, Any]:
    """Bloc `fusion.accepted` : qui a décidé de continuer malgré les KO de cohérence, quand, et combien de KO."""
    counts = ((execution.get("transform_metrics") or {}).get(PHASE_ENRICHMENT) or {}).get("status_counts") or {}
    return {"by": author_id, "by_name": launched_by, "at": now_iso(), "ko": int(counts.get("ko") or 0)}


# --- lecture -----------------------------------------------------------------------------------------------------------


def phase_view(found: dict[str, Any], phase: str | None) -> dict[str, Any]:
    """La ligne d'exécution telle que les routes de lecture la voient pour une phase.

    Run non fusionné : la ligne, inchangée (une phase demandée n'a alors pas d'objet). Run fusionné : par défaut la
    catégorisation s'il l'a atteinte, sinon l'enrichissement. La vue d'enrichissement porte l'identifiant, la
    version, les compteurs, les règles et le fichier jugé de l'enrichissement : le répertoire et la définition lus
    par les routes sont alors les siens. La clé `phase` dit laquelle est servie.
    """
    fusion = state(found)
    if fusion is None:
        if phase is None:
            return found
        raise PhaseNotFoundError("Ce run n'a pas de phase : ce n'est pas un run fusionné.")
    reached = fusion.get("phase") == PHASE_CATEGORIZATION
    wanted = phase or (PHASE_CATEGORIZATION if reached else PHASE_ENRICHMENT)
    if wanted == PHASE_CATEGORIZATION:
        if not reached:
            raise PhaseNotFoundError("Ce run n'a pas atteint la catégorisation.")
        return {**found, "phase": PHASE_CATEGORIZATION}
    if wanted != PHASE_ENRICHMENT:
        raise PhaseNotFoundError(f"Phase inconnue : {phase!r}.")
    result = (found.get("transform_metrics") or {}).get(PHASE_ENRICHMENT) or {}
    counts = {str(status): int(count) for status, count in (result.get("status_counts") or {}).items()}
    return {
        **found,
        "phase": PHASE_ENRICHMENT,
        "control_id": result.get("control_id") or fusion["enrichment_control_id"],
        "control_version": result.get("control_version") or fusion["enrichment_version"],
        "status_counts": counts,
        "n_rows": result.get("n_rows"),
        "n_ok": counts.get("ok"),
        "n_ko": counts.get("ko"),
        "n_pending": counts.get("pending"),
        "processed_path": result.get("processed_path") or None,
        "transformed_path": None,
        "ingested_paths": {},
        "rules_snapshot": list(result.get("rules") or []),
        "transform_metrics": dict(result.get("transform_metrics") or {}),
    }


def source_shas(execution: Mapping[str, Any]) -> dict[str, str]:
    """Empreintes des fichiers fournis au lancement d'un run fusionné : sources de l'enrichissement et sources figées.

    La ligne d'exécution ne porte que celles de la catégorisation ; celles de l'enrichissement sont dans son résultat.
    """
    metrics = execution.get("transform_metrics") or {}
    shas = {str(name): str(sha) for name, sha in ((metrics.get(PHASE_ENRICHMENT) or {}).get("source_shas") or {}).items() if sha}
    for name, entry in ((metrics.get("fusion") or {}).get("frozen_sources") or {}).items():
        if isinstance(entry, dict) and entry.get("sha256"):
            shas[str(name)] = str(entry["sha256"])
    return shas


# --- ce que l'API montre -----------------------------------------------------------------------------------------------


def public_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    """Métriques d'un run telles que l'API les rend : ni chemin de fichier ni données de lancement."""
    public = dict(metrics)
    fusion = metrics.get("fusion")
    if isinstance(fusion, dict):
        public["fusion"] = {key: value for key, value in fusion.items() if key not in ("launch", "frozen_sources")}
        public["fusion"]["frozen_sources"] = {
            name: {key: entry[key] for key in ("original_reference", "sha256") if key in entry}
            for name, entry in (fusion.get("frozen_sources") or {}).items()
        }
    enrichment = metrics.get(PHASE_ENRICHMENT)
    if isinstance(enrichment, dict):
        public[PHASE_ENRICHMENT] = {key: value for key, value in enrichment.items() if key != "processed_path"}
    return public
