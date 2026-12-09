"""Orchestration d'une exécution de contrôle, tracée de bout en bout.

UNIQUE point d'entrée de l'exécution : la CLI l'appelle aujourd'hui, l'API du lot 6
l'appellera demain. Écarté : instrumenter `main.py` directement - l'API aurait dû
recopier la même séquence (ouvrir le run, poser les params, invoquer, refermer), et
la seconde copie aurait divergé de la première au premier ajout de métrique.

Le run PARENT est ouvert ici, autour de `invoke()`. Les runs ENFANTS le sont dans
les nœuds eux-mêmes (§9.2) : LangGraph les appelle lui-même, un décorateur posé
dessus n'aurait aucun moyen de savoir à quel run parent se rattacher.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from loguru import logger

from app import config
from app.core import tracking
from app.core.utils_hash import sha256_file, sha256_text
from app.main_pipeline_control.graph.state import ControlState
from app.main_pipeline_control.models.control_params import ControlParams


def _source_digests(state: ControlState) -> dict[str, str]:
    """sha256 de chaque classeur d'entrée, AVANT lecture.

    Le digest MLflow d'un dataset est un MD5 tronqué calculé sur les premières
    lignes : il ne suffit pas à dire que deux classeurs sont identiques
    (skill mlflow-experiment §4).
    """
    digests: dict[str, str] = {}
    for name, raw_path in (state.get("source_paths") or {}).items():
        path = Path(raw_path)
        if path.is_file():
            digests[name] = sha256_file(path)
    return digests


def _run_params(params: ControlParams, state: ControlState) -> dict[str, Any]:
    """Les params du run parent, tels que §9.2 les énumère.

    `control_sha256` porte sur le JSON RÉEL du contrôle, pas sur son numéro de
    version : deux `v003` de deux dépôts n'ont aucune raison d'être le même
    document, et c'est le contenu qui a produit le chiffre.
    """
    control_json = params.model_dump_json()
    values: dict[str, Any] = {
        "control_id": params.control_id,
        "control_version": params.version,
        "control_sha256": sha256_text(control_json),
        "llm_model": config.LLM_MODEL,
        "temperature": config.TEMPERATURE,
        "seed": config.SEED,
        "engine": params.data_transformation.engine,
        "transform_ref": params.data_transformation.transform_ref or "",
        "sql_ref": params.data_transformation.sql_ref or "",
        "template_id": params.action.template_id or "",
        "n_sources": len(params.data_ingestion.sources),
    }
    for name, source in params.data_ingestion.sources.items():
        values[f"source.{name}.mode"] = source.mode
        values[f"source.{name}.resolution_mode"] = source.resolution.mode if source.resolution else "none"
        values[f"source.{name}.degraded"] = str(source.degraded_mode)
    for name, path in (state.get("source_paths") or {}).items():
        values[f"source.{name}.path"] = path
    for name, digest in _source_digests(state).items():
        values[f"source.{name}.sha256"] = digest
    return values


def _log_definition(active: tracking.RunHandle, params: ControlParams) -> None:
    """Journalise le JSON ENTIER du contrôle, pas son numéro de version (§9.3).

    Journaliser « v003 » ne permet pas de rejouer si le fichier a bougé sur disque.
    """
    active.log_text(
        params.model_dump_json(indent=2),
        "config/control_params.json",
    )


def _log_sql(active: tracking.RunHandle, params: ControlParams, transform_root: Path) -> None:
    """Journalise le CONTENU de la requête utilisée (§9.3), pas sa référence."""
    if params.data_transformation.engine != "sql" or not params.data_transformation.sql_ref:
        return
    # Import local : sql_registry est pur, mais le remonter en tête ferait de ce
    # module une dépendance d'import du registre, alors que la relation est inverse.
    from app.main_pipeline_control.step2_data_transformation.transform.sql_registry import (
        resolve_sql,  # pylint: disable=import-outside-toplevel
    )

    try:
        entry = resolve_sql(transform_root, params.data_transformation.sql_ref)
    except (KeyError, ValueError) as error:  # pragma: no cover - validé au build
        logger.warning("requête SQL non journalisée : %s", error)
        return
    active.log_text(entry.text, f"sql/{entry.name}/{entry.version}.sql")
    active.log_param("sql_sha256", sha256_text(entry.text))


def _register_logged_model(params: ControlParams) -> None:
    """Le workflow compilé est un LoggedModel EXTERNE : un graphe n'est pas
    sérialisable (§9.4).

    À partir de là, toutes les traces suivantes se rattachent automatiquement à
    cette version - aucun bookkeeping à tenir.
    """
    if not tracking.tracking_enabled():
        return
    import mlflow  # pylint: disable=import-outside-toplevel

    code = tracking.code_version()
    model_params: dict[str, str] = {
        "control_version": params.version,
        "control_sha256": sha256_text(params.model_dump_json()),
        "llm": config.LLM_MODEL,
        "temperature": str(config.TEMPERATURE),
    }
    try:
        from app.core import prompts as _prompts  # pylint: disable=import-outside-toplevel

        prompt_root = Path(__file__).resolve().parents[1] / "step1_data_ingestion" / "prompts"
        ps = _prompts.load_prompts("resolve_range", root=prompt_root)
        model_params["prompt.resolve_range.version"] = ps.version
        model_params["prompt.resolve_range.sha256"] = ps.sha256[:16]
    except Exception:  # noqa: BLE001 - invariant n°3
        pass
    try:
        model = mlflow.create_external_model(
            name=f"hermes-{params.control_id}",
            model_type="agent",
            params=model_params,
            tags={"git_sha": code["git_sha"], "git_dirty": code["git_dirty"]},
        )
        mlflow.set_active_model(model_id=model.model_id)  # keyword-only
    # Même invariant que la façade : une panne du suivi DÉGRADE, elle ne casse pas
    # le contrôle. Restreindre à une liste de types laisserait passer celui qu'on
    # n'a pas prévu, et un contrôle financier échouerait à cause de sa journalisation.
    # pylint: disable=broad-exception-caught
    except Exception as error:  # noqa: BLE001
        tracking.warnings.append(f"LoggedModel non créé : {error}")


def _log_outcome(active: tracking.RunHandle, final: ControlState) -> None:
    """Les métriques de décision du run parent (§9.2).

    Chaque taux est accompagné de son effectif : un taux de ko sans le nombre de
    lignes contrôlées ne veut rien dire - sur deux lignes, 50 % ne mesure rien
    (skill mlflow-experiment §3).
    """
    counts = final.get("status_counts") or {}
    total = sum(counts.values())
    metrics: dict[str, float] = {f"control/n_{status}": n for status, n in counts.items()}
    metrics["control/n_rows"] = total
    metrics["control/n_new_ko"] = int(final.get("n_new_ko") or 0)
    if total:
        metrics["control/ko_rate"] = counts.get("ko", 0) / total
    active.log_metrics(metrics)
    active.set_tag("send_status", str(final.get("send_status") or ""))


def _log_prompts_and_versions(active: tracking.RunHandle, params: ControlParams) -> None:
    """Journalise le contenu ET la version des prompts utilisés à l'exécution (§9.3).

    Un prompt qui change sans que le run le dise produit un résultat inexplicable.
    """
    prompt_root = Path(__file__).resolve().parents[1] / "step1_data_ingestion" / "prompts"
    tracking.log_prompts(active, prompt_root, ["resolve_range"])
    try:
        from app.core import prompts  # pylint: disable=import-outside-toplevel

        ps = prompts.load_prompts("resolve_range", root=prompt_root)
        tracking.log_agent_version(
            active,
            prompt_sets=[("resolve_range", ps.version, ps.sha256)],
        )
    except Exception:  # noqa: BLE001 - invariant n°3
        pass


def execute_control(
    agent: Any,
    state: ControlState,
    params: ControlParams,
    *,
    transform_root: Path | None = None,
    mode: str = "cli",
    on_node_completed: Callable[[str, str | None, ControlState], None] | None = None,
) -> ControlState:
    """Exécute un contrôle en journalisant tout ce que §9 exige.

    Rend l'état final du graphe. Une panne du suivi n'empêche JAMAIS l'exécution :
    sans MLflow, `tracking.run()` rend un `NullRun` et le contrôle tourne
    normalement (invariant n°2 de la façade).

    `on_node_completed(termine, suivant)` permet à l'orchestrateur de tenir
    `current_node` à jour en base sans que ce module connaisse SQLite.
    """
    run_id = state.get("run_id", "inconnu")
    logger.debug("[execute_control] ▶ Début - control_id=%s run_id=%s mode=%s", params.control_id, run_id, mode)

    # — Amorçage MLflow ————————————————————————————————————————
    logger.debug("[execute_control] Amorçage MLflow tracking...")
    try:
        tracking.setup(
            tracking.EXECUTION_EXPERIMENT,
            traces_experiment=tracking.TRACES_EXPERIMENT,
        )
        logger.debug("[execute_control] ✅ tracking.setup OK")
    except Exception as error:
        logger.error("[execute_control] ❌ tracking.setup a échoué : %s", error, exc_info=True)
        raise

    # — Enregistrement du modèle loggé ————————————————————————————
    logger.debug("[execute_control] Enregistrement du logged model...")
    try:
        _register_logged_model(params)
        logger.debug("[execute_control] ✅ _register_logged_model OK")
    except Exception as error:
        logger.error("[execute_control] ❌ _register_logged_model a échoué : %s", error, exc_info=True)
        raise

    root = transform_root or Path(__file__).resolve().parents[1] / "transform"
    run_name = f"{params.control_id}/{state['run_id']}"
    logger.debug("[execute_control] run_name=%s transform_root=%s", run_name, root)

    # — Ouverture du run MLflow ————————————————————————————————
    logger.debug("[execute_control] Ouverture du run MLflow...")
    with tracking.run(
        run_name=run_name,
        extra=_run_params(params, state),
        tags={"mode": mode, "control_id": params.control_id},
    ) as active:
        logger.debug("[execute_control] ✅ Run MLflow ouvert - run_name=%s", run_name)

        # — Journalisation de la définition ——————————————————————
        logger.debug("[execute_control] _log_definition...")
        try:
            _log_definition(active, params)
            logger.debug("[execute_control] ✅ _log_definition OK")
        except Exception as error:
            logger.error("[execute_control] ❌ _log_definition a échoué : %s", error, exc_info=True)
            raise

        # — Journalisation du SQL ————————————————————————————————
        logger.debug("[execute_control] _log_sql...")
        try:
            _log_sql(active, params, root)
            logger.debug("[execute_control] ✅ _log_sql OK")
        except Exception as error:
            logger.error("[execute_control] ❌ _log_sql a échoué : %s", error, exc_info=True)
            raise

        # — Journalisation des prompts ———————————————————————————
        logger.debug("[execute_control] _log_prompts_and_versions...")
        try:
            _log_prompts_and_versions(active, params)
            logger.debug("[execute_control] ✅ _log_prompts_and_versions OK")
        except Exception as error:
            logger.error("[execute_control] ❌ _log_prompts_and_versions a échoué : %s", error, exc_info=True)
            raise

        # — Exécution du graphe ——————————————————————————————————
        final: ControlState = ControlState(**state)
        logger.debug("[execute_control] ▶ Début du streaming du graphe LangGraph...")
        try:
            for completed, update in _stream(agent, state):
                logger.debug(
                    "[execute_control] Nœud terminé : {} - update keys : {}",
                    completed,
                    list(update.keys()) if isinstance(update, dict) else type(update),
                )
                print("1")

                final.update(update)  # type: ignore[typeddict-item]
                next_node = _next_node(completed)
                logger.debug("[execute_control] Nœud suivant : {}", next_node)
                print("2")

                if on_node_completed is not None:
                    on_node_completed(completed, next_node, final)
                    logger.debug(
                        "[execute_control] ✅ on_node_completed appelé - completed={} next={}",
                        completed,
                        next_node,
                    )
                print("3")

            logger.debug("[execute_control] ✅ Streaming du graphe terminé")

        except BaseException as error:
            logger.error(
                "[execute_control] ❌ Erreur pendant le streaming du graphe : {}",
                error,
                exc_info=True,
            )
            logger.debug("[execute_control] Journalisation des artefacts partiels...")
            _log_artifacts(active, final, destination_prefix="partial/")
            logger.debug("[execute_control] ✅ Artefacts partiels journalisés")
            import time

            time.sleep(5)
            raise

        # — Journalisation du résultat final —————————————————————
        logger.debug(
            "[execute_control] _log_outcome - état final keys : %s", list(final.keys()) if isinstance(final, dict) else type(final)
        )
        try:
            _log_outcome(active, final)
            logger.debug("[execute_control] ✅ _log_outcome OK")
        except Exception as error:
            logger.error("[execute_control] ❌ _log_outcome a échoué : %s", error, exc_info=True)
            raise

        # — Journalisation des artefacts finaux ——————————————————
        logger.debug("[execute_control] _log_artifacts...")
        try:
            _log_artifacts(active, final)
            logger.debug("[execute_control] ✅ _log_artifacts OK")
        except Exception as error:
            logger.error("[execute_control] ❌ _log_artifacts a échoué : %s", error, exc_info=True)
            raise

    logger.debug("[execute_control] ✅ Fin - control_id=%s run_id=%s", params.control_id, run_id)
    return final


def _stream(agent: Any, state: ControlState) -> Iterator[tuple[str, dict[str, Any]]]:
    """Déroule le graphe nœud par nœud plutôt que par un `invoke()` opaque.

    `stream_mode="updates"` émet `{nom_du_nœud: mise_à_jour}` après chaque nœud.
    Accumuler les mises à jour NOUS-MÊMES est exact ici parce que `ControlState` ne
    déclare aucun réducteur : la fusion d'état de LangGraph est alors un simple
    `dict.update`. Une clé annotée d'un réducteur (`Annotated[list, add]`) rendrait
    cette accumulation fausse - c'est le piège à connaître si l'état évolue.
    """
    for chunk in agent.stream(state, stream_mode="updates"):
        for node_name, update in chunk.items():
            yield node_name, dict(update or {})


def _next_node(completed: str) -> str | None:
    """Le nœud suivant. Exact parce que le graphe n'a AUCUN routage conditionnel
    (§5.0) : la séquence est statique, donc déductible sans interroger LangGraph."""
    sequence = ("data_ingestion", "data_transformation", "process_control", "action")
    if completed not in sequence:
        return None
    index = sequence.index(completed) + 1
    return sequence[index] if index < len(sequence) else None


def _log_artifacts(
    active: tracking.RunHandle,
    final: ControlState,
    *,
    destination_prefix: str = "",
) -> None:
    """Journalise les fichiers produits (§9.3).

    Le préfixe sépare les artefacts d'une exécution réussie de ceux d'une exécution
    interrompue : mélangés, on ne saurait pas si un parquet manquant signifie « le
    nœud n'a pas tourné » ou « le nœud a tourné et n'a rien produit ».
    """
    for key, destination in (
        ("ingested_paths", "data"),
        ("transformed_path", "data"),
        ("processed_path", "data"),
        ("excel_path", "rapport"),
        ("report_path", "rapport"),
    ):
        value = final.get(key)
        if not value:
            continue
        paths = value.values() if isinstance(value, dict) else [value]
        for raw_path in paths:
            path = Path(str(raw_path))
            if path.is_file():
                active.log_artifact(path, f"{destination_prefix}{destination}")
