"""Les 4 nœuds du graphe.

SIGNATURE NORMATIVE, non négociable :

    def node_xxx(state: ControlState, config: RunnableConfig) -> dict[str, Any]

LangGraph n'injecte la configuration que dans un paramètre littéralement nommé
`config` et annoté `RunnableConfig`. Un `cfg`, un `runnable_config`, ou une
annotation en CHAÎNE (« RunnableConfig | None », ce que produit
`from __future__ import annotations`) fait sauter l'injection SANS AUCUNE ERREUR :
le nœud tourne alors sans paramètres. `from __future__ import annotations` est donc
interdit dans ce paquet, et un test unitaire vérifie les 4 signatures par
`inspect.signature`.
"""

import gc
import sqlite3
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from langchain_core.runnables import RunnableConfig
from loguru import logger
from xlsxwriter.exceptions import XlsxWriterException

from app import config as app_config
from app import config_control as cc
from app.core import progress, repository, tracking
from app.core.mem_debug import log_dataframe_mem, log_mem
from app.core.utils_hash import sha256_file
from app.core.utils_io import confine, output_name, run_directory
from app.main_pipeline_control.graph.state import ControlState
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.multisheet import MULTISHEET_EXPANSIONS, SHEET_FALLBACKS, covered_sources
from app.main_pipeline_control.step1_data_ingestion.excel import read_sheet, sheet_names
from app.main_pipeline_control.step1_data_ingestion.observation import observe_read
from app.main_pipeline_control.step1_data_ingestion.sources import read_mapping_observed, read_source
from app.main_pipeline_control.step2_data_transformation.engine import transform
from app.main_pipeline_control.step3_process_control.dispositions import attach_dispositions, count_new_ko, count_statuses
from app.main_pipeline_control.step3_process_control.rules import apply_control
from app.main_pipeline_control.step4_action.postprocess.excel_report import write_excel
from app.main_pipeline_control.step4_action.postprocess.perimeter_outputs import (
    PERIMETERS_METRIC,
    perimeters_failure,
    write_perimeter_outputs,
)
from app.main_pipeline_control.step4_action.postprocess.section_setting_excel import (
    load_books_detail,
    write_section_setting_excel,
)
from app.main_pipeline_control.step4_action.write_data.sinks import ControlResultPayload, FakeResultSink
from app.services.audit_runtime import AuditRuntime
from app.services.audit_settings import audit_capture_eligible
from app.services.control_trace import ControlTraceWriter, read_output_link, unaudited_link_scope, write_output_link
from app.services.execution_manifest import CONTROL_ID as CATEGORIZATION_CONTROL_ID
from app.services.execution_manifest import MAPPING_SOURCE, freeze_effective_rules, read_mapping_source

TRANSFORM_ROOT = Path(__file__).resolve().parents[1] / "step2_data_transformation" / "transform"


class MissingParametersError(RuntimeError):
    """La configuration n'a pas atteint le nœud.

    Presque toujours : une signature de nœud qui ne déclare pas exactement
    `config: RunnableConfig`. Lever ici transforme un échec silencieux — un contrôle
    qui tourne sur ses valeurs par défaut — en incident visible.
    """


class NodeFailureError(RuntimeError):
    """Un nœud a échoué. Porte le NOM du nœud avec le message d'origine.

    Le message est la seule information utile de l'incident, et il
    ne doit pas se perdre entre le `raise` et l'écran. Or une exception dans un nœud
    LangGraph DÉTRUIT sa mise à jour d'état — le `return` n'a jamais lieu, donc
    écrire dans `state["errors"]` depuis le nœud n'arriverait nulle part. Le nom du
    nœud voyage donc dans l'exception elle-même, jusqu'à l'orchestrateur qui l'écrit
    dans la colonne `error`.
    """

    def __init__(self, node: str, original: BaseException) -> None:
        self.node = node
        self.original = original
        super().__init__(f"{node}: {type(original).__name__}: {original}")


@contextmanager
def node_failure_reported(node: str) -> Iterator[None]:
    """Étiquette du nom du nœud toute exception qui le traverse.

    Un gestionnaire de contexte et non un décorateur : LangGraph n'injecte la
    configuration que dans un paramètre littéralement nommé `config` et annoté
    `RunnableConfig`, et il inspecte la signature pour le déterminer. Envelopper les
    nœuds dans un décorateur ferait dépendre cette injection du comportement de
    `functools.wraps` — un risque sans contrepartie sur le mécanisme le plus fragile
    du système (§5.0).
    """
    try:
        yield
    except NodeFailureError:
        raise  # déjà étiqueté : ne pas empiler les préfixes
    except Exception as error:
        raise NodeFailureError(node, error) from error


def _params(langgraph_config: RunnableConfig) -> ControlParams:
    """Extrait les paramètres du contrôle depuis la configuration LangGraph."""
    configurable = (langgraph_config or {}).get("configurable") or {}
    params = configurable.get("params")
    if not isinstance(params, ControlParams):
        raise MissingParametersError(
            "les paramètres du contrôle ne sont pas arrivés jusqu'au nœud. Vérifier que "
            "sa signature est bien `(state: ControlState, config: RunnableConfig)` — "
            "LangGraph n'injecte rien dans un paramètre nommé autrement, sans lever."
        )
    return params


def _resolved_source(name: str, source_params: Any, path: Path, state: ControlState) -> tuple[Any, int]:
    """En mode `each_run`, re-résout la plage AVANT de lire. Sinon ne fait rien.

    `frozen` est le défaut et ne rappelle jamais le LLM : un contrôle financier doit
    être rejouable et gratuit à l'exécution. `each_run` est un opt-in explicite pour
    les fichiers dont la mise en page bouge réellement.

    Import LOCAL : la résolution tire LangChain, que les contrôles `frozen` — donc
    la quasi-totalité — n'ont aucune raison de charger.
    """
    resolution = getattr(source_params, "resolution", None)
    if resolution is None or resolution.mode != "each_run":
        return source_params, 0

    # pylint: disable=import-outside-toplevel
    from app.main_pipeline_control.step1_data_ingestion.resolution import resolve_source

    outcome = resolve_source(
        path,
        name,
        source_params,
        db_path=app_config.get_db_path(),
        cache_root=app_config.get_untracked_dir() / "cache_llm",
        run_id=state["run_id"],
        mode="each_run",
    )
    logger.info(
        "résolution %s (each_run) : %d lignes, %.4f €%s",
        name,
        outcome.n_rows_read,
        outcome.cost_eur,
        " (cache)" if outcome.cached else "",
    )
    return source_params.model_copy(update={"resolution": outcome.resolution}), outcome.n_llm_calls


def _run_directory(state: ControlState) -> Path:
    return run_directory(app_config.get_untracked_dir(), state["control_id"], state["run_id"])


def _active_dispositions(control_id: str) -> pd.DataFrame:
    """Lit les dispositions en base. C'est le NŒUD qui fait l'I/O, jamais le juge —
    Le juge reste pur : aucun I/O SQLite dans src/eval/."""
    # pylint: disable=import-outside-toplevel
    # Import local délibéré : remonté en tête, il ferait de sqlite3 une
    # dépendance transitive du juge, qui doit rester pur.
    from app.core import database

    path = app_config.get_db_path()
    if not path.is_file():
        return pd.DataFrame()
    database.initialize_raw_db(path)
    rows = database.fetch_all(
        path,
        "SELECT identity_key, rule_name, judgment, author, created_at FROM dispositions WHERE control_id = ? AND revoked_at IS NULL",
        (control_id,),
    )
    return pd.DataFrame([dict(row) for row in rows])


# -- Expansion multi-onglets ------------------------------------------------
# Importé depuis multisheet.py — source unique de vérité consultée aussi par
# l'endpoint validate-source (api/controls.py).
_MULTISHEET_EXPANSIONS = MULTISHEET_EXPANSIONS


def _expand_multisheet_sources(
    params: ControlParams,
    source_path_map: dict[str, str],
    ingested: dict[str, str],
    row_counts: dict[str, int],
    run_dir: Path,
    timestamp: str,
) -> None:
    """Lit les onglets supplémentaires d'un fichier xlsx multi-onglets.

    Le premier onglet est déjà lu par l'ingestion normale.
    Les autres sont lus ici et ajoutés comme sources virtuelles.
    """
    def _write_virtual(virtual_name: str, sheet_name: str, data: pd.DataFrame) -> None:
        data.insert(0, cc.COL_SOURCE_ROW, range(2, len(data) + 2))
        data.insert(0, cc.COL_SOURCE_SHEET, sheet_name)
        data.insert(0, cc.COL_SOURCE_NAME, virtual_name)
        output_path = run_dir / output_name(virtual_name, "data_ingestion", timestamp, "parquet")
        data.to_parquet(output_path, index=False)
        ingested[virtual_name] = str(output_path)
        row_counts[virtual_name] = len(data)
        logger.info("ingestion {} (sheet {}): {} lignes", virtual_name, sheet_name, len(data))

    for (control_id, source_name), sheets in _MULTISHEET_EXPANSIONS.items():
        if params.control_id != control_id:
            continue
        if source_name not in source_path_map:
            # Pas de fichier déposé : les tables enregistrées avec la version du contrôle font foi.
            if source_name in covered_sources(control_id, params.reference_tables):
                from app.services.reference_tables import to_frames

                frames = to_frames(params.reference_tables or {})
                for virtual_name, sheet_name in sheets.items():
                    _write_virtual(virtual_name, sheet_name, frames[sheet_name])
            continue
        path = Path(source_path_map[source_name])
        available_sheets = sheet_names(path)
        for virtual_name, sheet_name in sheets.items():
            if virtual_name in ingested:
                continue  # déjà lu
            # Gestion du renommage (ex: BU_Eligible ↔ DefaultService_BU_Section)
            actual_sheet = sheet_name
            if sheet_name not in available_sheets:
                actual_sheet = SHEET_FALLBACKS.get(sheet_name, sheet_name)
            data = read_sheet(
                path,
                sheet_name=actual_sheet,
                header=0,
                dtype=str,
                keep_default_na=False,
            )
            _write_virtual(virtual_name, sheet_name, data)


# ---------------------------------------------------------------------------
# NŒUD 1
# ---------------------------------------------------------------------------
def node_data_ingestion(state: ControlState, config: RunnableConfig) -> dict[str, Any]:
    """Lit chaque source déclarée, pose l'identité technique, écrit un parquet par source."""
    params = _params(config)
    audit_context = (config.get("configurable") or {}).get("audit_context")
    if audit_context is not None and not isinstance(audit_context, AuditRuntime):
        raise MissingParametersError("audit_context must be a run-local AuditRuntime")
    if audit_context is not None and (
        not audit_capture_eligible(params.control_id, params.version) or audit_context.execution_id != state["run_id"]
    ):
        raise MissingParametersError("audit_context requires the matching pilot run")
    with node_failure_reported("data_ingestion"), audit_context.ingestion_scope() if audit_context is not None else nullcontext():
        run_dir = _run_directory(state)
        timestamp = state["run_timestamp"]

        logger.debug("[data_ingestion] run_dir résolu : {}", run_dir)
        logger.debug("[data_ingestion] run_dir existe : {}", run_dir.exists())
        logger.debug("[data_ingestion] timestamp : {}", timestamp)

        source_path_map = state.get("source_paths") or {}
        required = set(params.required_source_names)
        declared = set(params.source_names)
        provided = set(source_path_map)
        missing = required - provided
        unexpected = provided - declared
        if missing or unexpected:
            raise ValueError(
                f"sources fournies incohérentes avec le contrôle. Requises manquantes : {sorted(missing)} ; "
                f"clés inattendues : {sorted(unexpected)}."
            )

        ingested: dict[str, str] = {}
        row_counts: dict[str, int] = {}
        digests: dict[str, str] = {}

        n_llm_calls = 0
        reporter = progress.current()
        reporter.start("data_ingestion", total=len(source_path_map), unit="sources")
        with tracking.nested_run(run_name="node_data_ingestion") as active:
            for name, source_params in params.data_ingestion.sources.items():
                if name not in source_path_map:
                    continue
                path = Path(source_path_map[name])
                source_params, calls = _resolved_source(name, source_params, path, state)
                n_llm_calls += calls
                observer = audit_context.source_observer(name) if audit_context is not None else None
                if (
                    params.control_id == CATEGORIZATION_CONTROL_ID
                    and name == MAPPING_SOURCE
                    and params.data_transformation.params.get("rules_source") == "mapping"
                ):
                    data = (
                        read_mapping_observed(source_params, path, observer=observer)
                        if observer is not None
                        else read_mapping_source(source_params, path)
                    )
                elif path.suffix.lower() == ".parquet":
                    data = pd.read_parquet(path)
                    if observer is not None:
                        observe_read(observer, data, actual_sheet=None, coordinate_type="enregistrement_parquet")
                else:
                    data = (
                        read_source(name, source_params, path, observer=observer)
                        if observer is not None
                        else read_source(name, source_params, path)
                    )
                digests[name] = sha256_file(path)
                row_counts[name] = len(data)

                output_path = run_dir / output_name(name, "data_ingestion", timestamp, "parquet")
                logger.debug(
                    "[data_ingestion] écriture parquet '{}' → chemin absolu : {}",
                    name,
                    output_path.resolve(),
                )
                data.to_parquet(output_path, index=False)

                written = output_path.exists()
                written_size = output_path.stat().st_size if written else -1
                logger.debug(
                    "[data_ingestion] fichier '{}' écrit : {} | taille : {} octets",
                    output_path.name,
                    written,
                    written_size,
                )
                if not written:
                    logger.error(
                        "[data_ingestion] ⚠ le fichier {} n'existe PAS après to_parquet !",
                        output_path.resolve(),
                    )

                ingested[name] = str(output_path)
                logger.info("ingestion {} : {} lignes → {}", name, len(data), output_path.name)
                reporter.advance("data_ingestion")

            _expand_multisheet_sources(
                params,
                source_path_map,
                ingested,
                row_counts,
                run_dir,
                timestamp,
            )

            logger.debug("[data_ingestion] ingested_paths final : {}", ingested)
            logger.debug(
                "[data_ingestion] contenu run_dir après ingestion : {}",
                [p.name for p in run_dir.iterdir()] if run_dir.exists() else "RUN_DIR INEXISTANT",
            )

            active.log_metrics({f"n_rows/{name}": n for name, n in row_counts.items()})
            active.log_metric("n_sources", len(ingested))
            active.log_metric("n_llm_calls", n_llm_calls)

        return {"ingested_paths": ingested, "row_counts": row_counts, "source_shas": digests}


# ---------------------------------------------------------------------------
# NŒUD 2
# ---------------------------------------------------------------------------
def node_data_transformation(state: ControlState, config: RunnableConfig) -> dict[str, Any]:
    """Applique la transformation déclarée et écrit un unique parquet."""
    params = _params(config)
    with node_failure_reported("data_transformation"):
        run_dir = _run_directory(state)

        logger.debug("[data_transformation] run_dir résolu : {}", run_dir)
        logger.debug("[data_transformation] run_dir existe : {}", run_dir.exists())

        ingested_paths = state.get("ingested_paths") or {}
        logger.debug("[data_transformation] ingested_paths reçus depuis le state : {}", ingested_paths)

        sources = {}
        for name, path in ingested_paths.items():
            p = Path(path)
            logger.debug(
                "[data_transformation] lecture parquet '{}' → {} | existe : {}",
                name,
                p.resolve(),
                p.exists(),
            )
            if not p.exists():
                logger.error(
                    "[data_transformation] ⚠ fichier source introuvable : {}",
                    p.resolve(),
                )
            sources[name] = pd.read_parquet(path)
            logger.debug(
                "[data_transformation] '{}' chargé : {} lignes × {} colonnes",
                name,
                len(sources[name]),
                len(sources[name].columns),
            )

        with tracking.nested_run(run_name="node_data_transformation") as active:
            transformation = params.data_transformation
            if params.control_id == CATEGORIZATION_CONTROL_ID and "rules_source" in transformation.params:
                configurable = config.get("configurable") or {}
                manifest = configurable.get("execution_manifest")
                db_path = configurable.get("execution_db_path")
                if manifest is None or db_path is None:
                    raise MissingParametersError("categorization requires a durable execution manifest")

                def persist_manifest(updated: dict[str, Any]) -> None:
                    repository.set_execution_manifest(Path(db_path), state["run_id"], manifest=updated)

                transformation, _ = freeze_effective_rules(params, sources, manifest, persist=persist_manifest)
            audit_context = (config.get("configurable") or {}).get("audit_context")
            if audit_context is not None:
                if (
                    not isinstance(audit_context, AuditRuntime)
                    or not audit_capture_eligible(params.control_id, params.version)
                    or transformation.engine != "python"
                    or audit_context.execution_id != state["run_id"]
                ):
                    raise MissingParametersError("audit_context requires the matching pilot Python transformation")
                transformation = transformation.model_copy(
                    update={
                        "params": {
                            **transformation.params,
                            "audit_context": audit_context,
                            "audit_output_link": lambda link: write_output_link(run_dir, link),
                        }
                    }
                )
            elif (
                params.control_id == CATEGORIZATION_CONTROL_ID
                and transformation.engine == "python"
                and transformation.transform_ref == "manual_entries_categorization.apply_rules@v1"
                and (link_scope := unaudited_link_scope((config.get("configurable") or {}).get("execution_manifest"))) is not None
            ):
                # Without audit the row link is still written, with row_uid recomputed from the source rows.
                # At every version of the control: the audit allowlist guards the audit only, and each mapping
                # import or rule save creates a version the evaluation screen must keep reading.
                transformation = transformation.model_copy(
                    update={
                        "params": {
                            **transformation.params,
                            "unaudited_link": {"execution_id": state["run_id"], **link_scope},
                            "audit_output_link": lambda link: write_output_link(run_dir, link),
                        }
                    }
                )
            if (
                app_config.settings.categorization_ml_enabled
                and params.control_id == CATEGORIZATION_CONTROL_ID
                and transformation.engine == "python"
                and transformation.transform_ref == "manual_entries_categorization.apply_rules@v1"
            ):
                ml_params: dict[str, Any] = {"ml_campaign_id": state["run_id"]}
                control_date = state.get("control_date")
                if isinstance(control_date, str):
                    try:
                        parsed_date = date.fromisoformat(control_date)
                    except ValueError:
                        pass
                    else:
                        if parsed_date.isoformat() == control_date:
                            ml_params["ml_prediction_period"] = control_date[:7]
                try:
                    instant = datetime.strptime(state["run_timestamp"], "%Y%m%d_%H%M%S")
                except ValueError:
                    pass
                else:
                    ml_params["ml_prediction_date"] = instant.date().isoformat()
                transformation = transformation.model_copy(update={"params": {**transformation.params, **ml_params}})
            result, metrics = transform(sources, transformation, transform_root=TRANSFORM_ROOT)
            del sources  # libération mémoire — les DataFrames sources ne sont plus nécessaires
            gc.collect()

            artifact_frames = metrics.pop("artifacts", {})
            artifact_paths: dict[str, str] = {}
            if artifact_frames:
                if not isinstance(artifact_frames, dict) or not all(isinstance(frame, pd.DataFrame) for frame in artifact_frames.values()):
                    raise TypeError("La métadonnée de transformation 'artifacts' doit être un dict[str, DataFrame].")
                for artifact_name, frame in artifact_frames.items():
                    artifact_path = run_dir / output_name(artifact_name, "data_transformation", state["run_timestamp"], "parquet")
                    frame.to_parquet(artifact_path, index=False)
                    artifact_paths[artifact_name] = str(artifact_path)
                del artifact_frames  # libération mémoire — les artifacts sont persistés en parquet
                gc.collect()

            output_path = run_dir / output_name(params.control_id, "data_transformation", state["run_timestamp"], "parquet")
            logger.debug(
                "[data_transformation] écriture parquet → chemin absolu : {}",
                output_path.resolve(),
            )
            result.to_parquet(output_path, index=False)

            written = output_path.exists()
            written_size = output_path.stat().st_size if written else -1
            logger.debug(
                "[data_transformation] fichier écrit : {} | taille : {} octets",
                written,
                written_size,
            )
            if not written:
                logger.error(
                    "[data_transformation] ⚠ le fichier {} n'existe PAS après to_parquet !",
                    output_path.resolve(),
                )

            logger.debug(
                "[data_transformation] contenu run_dir après transformation : {}",
                [p.name for p in run_dir.iterdir()] if run_dir.exists() else "RUN_DIR INEXISTANT",
            )

            active.log_param("engine", metrics["engine"])
            active.log_param("reference", metrics["reference"])
            active.log_param("grain", metrics["grain"])
            active.log_metrics({f"n_rows_in/{n}": v for n, v in metrics["n_rows_in"].items()})
            active.log_metric("n_rows_out", metrics["n_rows_out"])
            active.log_metrics(
                {f"n_rows_unmatched/{name}": value for name, value in metrics["n_rows_unmatched"].items() if value is not None}
            )

            # Métriques FDI (présentes uniquement pour manual_entries_categorization)
            fdi_stats: dict[str, object] = {}
            if "total_rows" in metrics and "fdi_rows" in metrics:
                blank_rows = int(metrics.get("blank_rows", 0))
                fdi_stats = {
                    "total_rows": metrics["total_rows"],
                    "fdi_rows": metrics["fdi_rows"],
                    "not_fdi_rows": metrics["not_fdi_rows"],
                    "blank_rows": blank_rows,
                    "amount_total": metrics.get("amount_total"),
                    "filtered": metrics["filtered"],
                }
                logger.info(
                    "filtre FDI — total OD : {} | FDI (traités) : {} | Non-FDI (exclus) : {} | Sans clé (exclus) : {}",
                    fdi_stats["total_rows"],
                    fdi_stats["fdi_rows"],
                    fdi_stats["not_fdi_rows"],
                    blank_rows,
                )
                active.log_metric("fdi/total_rows", int(fdi_stats["total_rows"]))  # type: ignore[arg-type]
                active.log_metric("fdi/fdi_rows", int(fdi_stats["fdi_rows"]))  # type: ignore[arg-type]
                active.log_metric("fdi/not_fdi_rows", int(fdi_stats["not_fdi_rows"]))  # type: ignore[arg-type]
                active.log_metric("fdi/blank_rows", blank_rows)

        row_counts = dict(state.get("row_counts") or {})
        row_counts["transformed"] = len(result)
        return {
            "transformed_path": str(output_path),
            "transform_artifact_paths": artifact_paths,
            "row_counts": row_counts,
            "transform_metrics": metrics,
            "fdi_stats": fdi_stats,
        }


# ---------------------------------------------------------------------------
# NŒUD 3
# ---------------------------------------------------------------------------
def node_process_control(state: ControlState, config: RunnableConfig) -> dict[str, Any]:
    """Applique les règles, rapproche les dispositions, écrit le parquet jugé."""
    params = _params(config)
    with node_failure_reported("process_control"):
        run_dir = _run_directory(state)

        logger.debug("[process_control] run_dir résolu : {}", run_dir)
        logger.debug("[process_control] run_dir existe : {}", run_dir.exists())

        transformed_path = str(state["transformed_path"])
        p = Path(transformed_path)
        logger.debug(
            "[process_control] transformed_path reçu depuis le state : {} | existe : {}",
            p.resolve(),
            p.exists(),
        )
        if not p.exists():
            logger.error(
                "[process_control] ⚠ fichier transformé introuvable : {}",
                p.resolve(),
            )

        df = pd.read_parquet(transformed_path)
        logger.debug(
            "[process_control] DataFrame chargé : {} lignes × {} colonnes",
            len(df),
            len(df.columns),
        )

        with tracking.nested_run(run_name="node_process_control") as active:
            configurable = config.get("configurable") or {}
            trace = None
            trace_reference: dict[str, Any] = {"schema_version": "control-trace@1", "status": "unavailable", "reason": "disabled"}
            if configurable.get("control_trace_enabled", True):
                try:
                    trace = ControlTraceWriter(run_dir, state["run_id"], params.process_control.model_dump(mode="json"))
                except (OSError, ValueError, TypeError, RuntimeError):
                    trace_reference = {"schema_version": "control-trace@1", "status": "incomplete", "reason": "publication_failed"}
            try:
                judged = apply_control(df, trace_observer=trace, **params.process_control.model_dump())
            except Exception as error:
                if trace is not None:
                    trace.fail(error)
                raise
            judged = attach_dispositions(judged, _active_dispositions(params.control_id))

            counts = count_statuses(judged, params.process_control.declared_statuses)
            new_ko = count_new_ko(judged)

            output_path = run_dir / output_name(params.control_id, "processed", state["run_timestamp"], "parquet")
            logger.debug(
                "[process_control] écriture parquet → chemin absolu : {}",
                output_path.resolve(),
            )
            judged.to_parquet(output_path, index=False)
            if trace is not None:
                link = (
                    read_output_link(run_dir, state["run_id"], df)
                    if params.control_id == CATEGORIZATION_CONTROL_ID
                    and params.data_transformation.engine == "python"
                    and (state.get("transform_metrics") or {}).get("grain") == "row"
                    else None
                )
                trace_reference = trace.publish(df, judged, p, output_path, link=link)
            trace_metrics = dict(state.get("transform_metrics") or {})
            trace_metrics["control_trace"] = trace_reference
            manifest = configurable.get("execution_manifest")
            db_path = configurable.get("execution_db_path")
            if isinstance(manifest, dict) and db_path is not None:
                updated_manifest = {**manifest, "control_trace": trace_reference}
                try:
                    repository.set_execution_manifest(Path(db_path), state["run_id"], manifest=updated_manifest)
                except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error):
                    logger.warning("control trace metadata unavailable for run {}", state["run_id"])

            written = output_path.exists()
            written_size = output_path.stat().st_size if written else -1
            logger.debug(
                "[process_control] fichier écrit : {} | taille : {} octets",
                written,
                written_size,
            )
            if not written:
                logger.error(
                    "[process_control] ⚠ le fichier {} n'existe PAS après to_parquet !",
                    output_path.resolve(),
                )

            logger.info("contrôle : {}, dont {} ko nouveaux", counts, new_ko)

            logger.debug(
                "[process_control] contenu run_dir final : {}",
                [p.name for p in run_dir.iterdir()] if run_dir.exists() else "RUN_DIR INEXISTANT",
            )

            active.log_metrics({f"n_{status}": n for status, n in counts.items()})
            active.log_metric("n_new_ko", new_ko)
            active.log_metric("n_rules", len(params.process_control.rules))

        return {
            "processed_path": str(output_path),
            "status_counts": counts,
            "n_new_ko": new_ko,
            "transform_metrics": trace_metrics,
        }


# ----------------------------------------------------------------------------
# NŒUD 4
# ----------------------------------------------------------------------------
# Results written as CSV only (`_write_od_outputs`): the full Excel of the OD synthesis took minutes, cell by
# cell, and repeated the CSV files.
CSV_ONLY_CONTROLS = frozenset({"od_data_generation"})
# Contrôles dont l'Excel du run est le classeur des périmètres (feuille Global = toutes les lignes du résultat),
# sans classeur principal séparé : il répétait ces lignes et doublait le temps d'écriture.
PERIMETER_EXCEL_CONTROLS = frozenset({CATEGORIZATION_CONTROL_ID})


def node_action(state: ControlState, config: RunnableConfig) -> dict[str, Any]:
    """Écrit l'Excel (sauf contrôles en CSV seul), puis le rapport et l'envoi si demandés."""
    logger.debug("[node_action] ▶ Début — run_id={}", state.get("run_id"))

    params = _params(config)
    logger.debug("[node_action] Params extraits — control_id={} version={}", params.control_id, params.version)
    log_mem("node_action:DÉBUT")

    with node_failure_reported("action"):
        # ── Répertoire de sortie ───────────────────────────────────────────
        logger.debug("[node_action] Calcul du répertoire de run...")
        run_dir = _run_directory(state)
        logger.debug("[node_action] ✅ run_dir={}", run_dir)

        # ── Lecture du parquet ─────────────────────────────────────────────
        logger.debug("[node_action] Lecture du parquet — processed_path={}", state.get("processed_path"))
        log_mem("node_action:avant_read_parquet")
        try:
            df = pd.read_parquet(str(state["processed_path"]))
            logger.debug("[node_action] ✅ Parquet lu — {} lignes {} colonnes", len(df), len(df.columns))
            log_mem("node_action:après_read_parquet")
            log_dataframe_mem("node_action:df_processed", df)
        except Exception as error:
            logger.error("[node_action] ❌ Lecture parquet échouée : {}", error, exc_info=True)
            raise

        # ── Calcul du chemin Excel ─────────────────────────────────────────
        excel_path = run_dir / output_name(params.control_id, "processed", state["run_timestamp"], "xlsx")
        logger.debug("[node_action] Chemin Excel calculé : {}", excel_path)

        with tracking.nested_run(run_name="node_action") as active:
            logger.debug("[node_action] ✅ Run MLflow imbriqué ouvert")

            # ── Écriture Excel principal (pas pour les contrôles en CSV seul) ─
            write_full_excel = params.control_id not in CSV_ONLY_CONTROLS | PERIMETER_EXCEL_CONTROLS
            if write_full_excel:
                log_mem("node_action:avant_write_excel")
                logger.debug("[node_action] Écriture Excel principal...")
                logger.debug(
                    "[node_action] Paramètres write_excel — counts={} n_new_ko={} n_rules={}",
                    state.get("status_counts"),
                    state.get("n_new_ko"),
                    len(params.process_control.rules),
                )
                try:
                    write_excel(
                        df,
                        excel_path,
                        counts=state.get("status_counts") or {},
                        n_new_ko=int(state.get("n_new_ko") or 0),
                        rules=[r.model_dump() for r in params.process_control.rules],
                        context={
                            "control_id": params.control_id,
                            "control_version": params.version,
                            "run_id": state["run_id"],
                            "run_timestamp": state["run_timestamp"],
                            "sources_sha": state.get("source_shas") or {},
                        },
                        fdi_stats=state.get("fdi_stats") or None,
                    )
                    logger.debug("[node_action] ✅ write_excel OK — {}", excel_path)
                    log_mem("node_action:après_write_excel")
                except Exception as error:
                    logger.error("[node_action] ❌ write_excel a échoué : {}", error, exc_info=True)
                    raise
            else:
                logger.debug("[node_action] Excel principal non écrit — {} : résultats en CSV seul", params.control_id)

            # ── Export métier section_setting ──────────────────────────────
            logger.debug("[node_action] Vérification export métier — control_id={}", params.control_id)
            if params.control_id == "section_setting":
                metier_path = run_dir / output_name(params.control_id, "control_results", state["run_timestamp"], "xlsx")
                logger.debug("[node_action] Export métier section_setting → {}", metier_path)
                try:
                    write_section_setting_excel(
                        df,
                        metier_path,
                        run_timestamp=state.get("run_timestamp", ""),
                        books_detail=load_books_detail(run_dir, state["run_timestamp"]),
                    )
                    logger.debug("[node_action] ✅ write_section_setting_excel OK")
                    active.log_artifact(metier_path, "control_results_metier")
                    logger.debug("[node_action] ✅ log_artifact métier OK")
                except Exception as error:
                    logger.error("[node_action] ❌ write_section_setting_excel a échoué : {}", error, exc_info=True)
                    raise

            # ── Classeur des périmètres (plus d'archive CC&C) ──────────────
            perimeter_output, perimeter_failure = _write_perimeter_outputs(params, state, df, run_dir)
            for artifact_path in perimeter_output.values():
                active.log_artifact(Path(artifact_path), "rapport")

            # ── Initialisation de l'output ─────────────────────────────────
            output: dict[str, Any] = {"send_status": cc.SEND_SKIPPED, **perimeter_output}
            if perimeter_failure is not None:
                # Le run reste réussi, mais l'échec et sa cause sont enregistrés : l'écran le signale et propose de régénérer.
                output["transform_metrics"] = {**(state.get("transform_metrics") or {}), PERIMETERS_METRIC: perimeter_failure}
            if write_full_excel:
                output["excel_path"] = str(excel_path)
            elif "perimeters_path" in perimeter_output:
                output["excel_path"] = perimeter_output["perimeters_path"]
            formats = ["xlsx"] if "excel_path" in output else ["csv"]
            logger.debug(
                "[node_action] action={} create_report={} send={}", params.action.action, params.action.create_report, params.action.send
            )

            # ── Création du rapport ────────────────────────────────────────
            if params.action.action and params.action.create_report:
                log_mem("node_action:avant_create_report")
                logger.debug("[node_action] Création du rapport...")
                try:
                    output.update(_create_report(params, state, df, run_dir))
                    formats.append(str(output["report_format"]))
                    logger.debug(
                        "[node_action] ✅ _create_report OK — format={} path={}", output.get("report_format"), output.get("report_path")
                    )
                    active.log_artifact(Path(str(output["report_path"])), "rapport")
                    logger.debug("[node_action] ✅ log_artifact rapport OK")
                    log_mem("node_action:après_create_report")
                except Exception as error:
                    logger.error("[node_action] ❌ _create_report a échoué : {}", error, exc_info=True)
                    raise
            else:
                logger.debug("[node_action] Rapport non demandé — skipped")

            # ── Envoi ──────────────────────────────────────────────────────
            if params.action.action and params.action.send:
                logger.debug("[node_action] Envoi en cours...")
                try:
                    output.update(_send(params, state, df))
                    logger.debug("[node_action] ✅ _send OK — send_status={}", output.get("send_status"))
                except Exception as error:
                    logger.error("[node_action] ❌ _send a échoué : {}", error, exc_info=True)
                    raise
            else:
                logger.debug("[node_action] Envoi non demandé — skipped")

            # ── Libération mémoire du DataFrame principal ──────────────────
            n_rows = len(df)
            log_mem("node_action:avant_del_df")
            del df  # libération avant _write_od_outputs qui charge ses propres DataFrames
            gc.collect()
            log_mem("node_action:après_del_df+gc", collect=True)

            # ── Artefacts OD (charge les parquets un par un) ───────────────
            log_mem("node_action:avant_write_od_outputs")
            od_output = _write_od_outputs(params, state, run_dir)
            output.update(od_output)
            log_mem("node_action:après_write_od_outputs")

            # ── Journalisation MLflow finale ───────────────────────────────
            logger.debug(
                "[node_action] Journalisation MLflow — formats={} send_status={} n_rows={}", formats, output.get("send_status"), n_rows
            )
            try:
                active.log_param("formats", ",".join(formats))
                active.set_tag("send_status", output["send_status"])
                active.log_metric("n_rows", n_rows)
                logger.debug("[node_action] ✅ Journalisation MLflow OK")
            except Exception as error:
                logger.error("[node_action] ❌ Journalisation MLflow a échoué : {}", error, exc_info=True)
                raise

        logger.debug("[node_action] ✅ Fin — run_id={} output keys={}", state.get("run_id"), list(output.keys()))
        return output


def _write_perimeter_outputs(
    params: ControlParams, state: ControlState, df: pd.DataFrame, run_dir: Path
) -> tuple[dict[str, str], dict[str, str] | None]:
    """Écrit le classeur des périmètres APAC / HO / Global / Controls (catégorisation seule ; plus d'archive CC&C).

    Rend ses chemins et, s'il n'a pas pu être écrit, l'état « en échec » avec sa cause (``perimeters_failure``).
    Les entités APAC viennent du paramètre `location_apac_entities` du contrôle. Exécuté dans
    le worker du graphe (processus ou thread d'exécution), jamais sur la boucle événementielle. Une erreur de
    données ou d'écriture est journalisée sans faire échouer le run : les résultats restent dans le parquet
    (onglet Lignes, export Excel à la demande) et le classeur se régénère depuis l'écran du run
    (`POST /api/executions/{run_id}/perimeters`). Les erreurs système graves (mémoire, interruption) ne sont pas interceptées.
    """
    if params.control_id != CATEGORIZATION_CONTROL_ID:
        return {}, None
    apac_entities = params.data_transformation.params.get("location_apac_entities") or []
    try:
        outputs = write_perimeter_outputs(
            df,
            apac_entities=[str(entity) for entity in apac_entities],
            run_dir=run_dir,
            control_id=params.control_id,
            timestamp=state["run_timestamp"],
        )
    except (OSError, ValueError, LookupError, TypeError, AttributeError, zipfile.BadZipFile, XlsxWriterException) as error:
        logger.error(
            "[node_action] classeur des périmètres non écrit : le run continue, résultats dans le parquet ({})",
            error,
            exc_info=True,
        )
        return {}, perimeters_failure(error)
    return outputs, None


def _write_od_outputs(params: ControlParams, state: ControlState, run_dir: Path) -> dict[str, Any]:
    """Écrit les artefacts métier spécifiques au remplacement EasyMorph OD."""
    if params.control_id != "od_data_generation":
        return {}
    paths = state.get("transform_artifact_paths") or {}
    if not paths:
        raise ValueError("Le contrôle OD n'a produit aucun artefact de transformation.")

    log_mem("_write_od_outputs:DÉBUT", collect=True)
    logger.warning(f"[MEM_DEBUG] _write_od_outputs — {len(paths)} artefacts à traiter: {sorted(paths.keys())}")

    outputs: dict[str, Any] = {}
    required_artifacts = {"full_data", "synthese_od"}
    for artifact_name, filename in (
        ("full_data", "full_data.csv"),
        ("synthese_od", "synthese_od.csv"),
        ("pci_list_with_exception", "PCI_List_WithException.csv"),
        ("perimeter_list_all", "Perimeter_List_All.csv"),
    ):
        source = paths.get(artifact_name)
        if not source:
            if artifact_name in required_artifacts:
                raise ValueError(f"Artefact OD obligatoire absent: {artifact_name}")
            continue
        destination = run_dir / filename
        log_mem(f"_write_od_outputs:avant_read_{artifact_name}")
        data = pd.read_parquet(source)
        log_dataframe_mem(f"_write_od_outputs:{artifact_name}", data)
        log_mem(f"_write_od_outputs:après_read_{artifact_name}")
        data.to_csv(destination, index=False, sep=";", encoding="utf-8-sig")
        log_mem(f"_write_od_outputs:après_csv_{artifact_name}")
        outputs[f"{artifact_name}_path"] = str(destination)
        del data
        gc.collect()
        log_mem(f"_write_od_outputs:après_gc_{artifact_name}")

    # Contrôles OD : un CSV par population de contrôle (ex: control_section → section.csv)
    control_paths = sorted((name, path) for name, path in paths.items() if name.startswith("control_"))
    logger.warning(f"[MEM_DEBUG] _write_od_outputs — {len(control_paths)} contrôles OD à écrire")
    control_csv_paths: list[str] = []
    for artifact_name, path in control_paths:
        csv_name = f"{artifact_name.removeprefix('control_')}.csv"
        destination = run_dir / csv_name
        log_mem(f"_write_od_outputs:avant_read_{artifact_name}")
        data = pd.read_parquet(path)
        log_dataframe_mem(f"_write_od_outputs:{artifact_name}", data)
        log_mem(f"_write_od_outputs:après_read_{artifact_name}")
        data.to_csv(destination, index=False, sep=";", encoding="utf-8-sig")
        log_mem(f"_write_od_outputs:après_csv_{artifact_name}")
        control_csv_paths.append(str(destination))
        del data
        gc.collect()
        log_mem(f"_write_od_outputs:après_gc_{artifact_name}")
    outputs["controls_path"] = ";".join(control_csv_paths) if control_csv_paths else ""
    outputs["execution_status"] = "draft" if bool((state.get("transform_metrics") or {}).get("draft")) else "validated"
    log_mem("_write_od_outputs:FIN", collect=True)
    return outputs


def _create_report(params: ControlParams, state: ControlState, df: pd.DataFrame, run_dir: Path) -> dict[str, Any]:
    """Rend le rapport déclaré. Les imports sont LOCAUX, comme dans render.py.

    Remontés en tête, ils feraient de weasyprint et docxtpl — donc de pango et de
    cairo — une dépendance d'import de tout le graphe, alors que seuls les contrôles
    qui déclarent `create_report` en ont besoin.
    """
    # pylint: disable=import-outside-toplevel
    from app.main_pipeline_control.step4_action.postprocess.report import create_report
    from app.main_pipeline_control.step4_action.postprocess.report_context import RunSummary

    destination = run_dir / output_name(params.control_id, "report", state["run_timestamp"], str(params.action.format))
    path, _ = create_report(
        df,
        params,
        RunSummary(
            run_id=state["run_id"],
            run_timestamp=state["run_timestamp"],
            counts=state.get("status_counts") or {},
            source_shas=state.get("source_shas") or {},
            n_new_ko=int(state.get("n_new_ko") or 0),
        ),
        destination=destination,
        templates_root=app_config.get_data_dir() / "templates",
        max_rows=app_config.get_report_max_rows(),
    )
    logger.info("rapport {} → {}", params.action.format, path.name)
    return {"report_path": str(path), "report_format": str(params.action.format)}


def _send(params: ControlParams, state: ControlState, df: pd.DataFrame) -> dict[str, Any]:
    """Envoi simulé, avec accusé marqué comme tel."""
    cap = app_config.get_report_max_rows()
    all_ko = df[df[cc.COL_CONTROL_STATUS] == cc.STATUS_KO]
    ko_rows = all_ko.head(cap)
    payload = ControlResultPayload(
        control_id=params.control_id,
        control_version=params.version,
        run_id=state["run_id"],
        run_timestamp=state["run_timestamp"],
        counts=state.get("status_counts") or {},
        n_new_ko=int(state.get("n_new_ko") or 0),
        rows_ko=[{str(k): v for k, v in row.items()} for row in ko_rows.to_dict("records")],
        rows_ko_truncated=len(all_ko) > cap,
    )
    root = confine(app_config.get_untracked_dir(), "fake_db")
    receipt = FakeResultSink(root, params.action.send_target or "fake://control_results").send(payload)
    return {"send_status": receipt.status, "send_receipt": receipt.__dict__}
