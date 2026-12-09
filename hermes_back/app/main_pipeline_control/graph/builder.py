"""Construction du workflow exécutable.

La validation STATIQUE se fait au build, avant la moindre lecture de données : un
contrôle mal défini doit échouer avant d'avoir lu une seule ligne. Deux
vérifications ne peuvent structurellement pas s'y trouver — l'existence des colonnes
de règles et des identity_columns après transformation — parce qu'elles exigent la
donnée ; elles sont faites au dry-run, et le nœud 3 échoue bruyamment sinon.
"""

import json
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph
from ulid import ULID

from app.core.utils_io import utc_timestamp, validate_version, write_atomically
from app.main_pipeline_control.graph.nodes import (
    node_action,
    node_data_ingestion,
    node_data_transformation,
    node_process_control,
)
from app.main_pipeline_control.graph.state import ControlState
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.step2_data_transformation.transform.registry import resolve
from app.main_pipeline_control.step2_data_transformation.transform.sql_registry import resolve_sql

TRANSFORM_ROOT = Path(__file__).resolve().parents[1] / "step2_data_transformation" / "transform"


class InvalidDefinitionError(ValueError):
    """Le contrôle référence quelque chose qui n'existe pas."""


class FeatureNotInV1Error(NotImplementedError):
    """Le contrôle demande une fonctionnalité dont le code n'est pas écrit.

    Lève au build plutôt que de tourner en silence : un `each_run` qui ne
    re-résout rien, ou un `create_report` qui ne produit aucun rapport, rend une
    exécution « réussie » à laquelle il manque exactement ce qu'on attendait.
    Même principe que le stub `bdd` (§5.2b).
    """


def build_graph() -> StateGraph[ControlState, None, ControlState, ControlState]:
    """Construit le graphe : 4 nœuds, 3 arêtes, aucun routage conditionnel."""
    graph: StateGraph[ControlState, None, ControlState, ControlState] = StateGraph(ControlState)
    graph.add_node("data_ingestion", node_data_ingestion)
    graph.add_node("data_transformation", node_data_transformation)
    graph.add_node("process_control", node_process_control)
    graph.add_node("action", node_action)

    graph.add_edge(START, "data_ingestion")
    graph.add_edge("data_ingestion", "data_transformation")
    graph.add_edge("data_transformation", "process_control")
    graph.add_edge("process_control", "action")
    graph.add_edge("action", END)
    return graph


def validate_static(
    params: ControlParams,
    *,
    transform_root: Path | None = None,
    templates_root: Path | None = None,
) -> None:
    """Vérifie tout ce qui ne demande pas la donnée.

    Découvrir une faute de frappe dans un `transform_ref` APRÈS que les trois
    premiers nœuds ont tourné, c'est payer le travail pour rien et laisser des
    artefacts orphelins. Le template suit la même règle : un `template_id` absent
    doit échouer avant l'ingestion, pas au moment de rendre le rapport.

    `transform_root` vaut None par défaut et la constante est lue dans le CORPS :
    une valeur par défaut d'argument est évaluée à la définition de la fonction,
    donc elle capture la constante une fois pour toutes et cesse d'être
    substituable. Même motif que les accesseurs de config.py.
    """
    transform_root = transform_root or TRANSFORM_ROOT
    for name, source in params.data_ingestion.sources.items():
        if source.resolution is not None and source.resolution.mode == "each_run":
            _check_each_run_is_usable(name, source)
    if params.action.create_report:
        _validate_template(params, templates_root)

    transformation = params.data_transformation
    try:
        if transformation.engine == "python":
            resolve(str(transformation.transform_ref))
        elif transformation.engine == "sql":
            resolve_sql(transform_root, str(transformation.sql_ref))
    except (KeyError, ValueError) as err:
        raise InvalidDefinitionError(str(err)) from err


def _check_each_run_is_usable(name: str, source: Any) -> None:
    """`each_run` re-résout à chaque exécution : il exige une instruction.

    Sans elle, l'agent n'a rien à résoudre et le mode coûterait de l'argent à chaque
    run pour rien. On refuse au BUILD parce qu'à l'exécution, la découverte se ferait
    après avoir déjà payé.
    """
    if not source.instruction:
        raise InvalidDefinitionError(
            f"source {name!r} : resolution.mode='each_run' exige une `instruction` — "
            "l'agent de résolution n'a rien à résoudre sans consigne, et le mode "
            "coûterait un appel par exécution pour rien."
        )


def _validate_template(params: ControlParams, templates_root: Path | None) -> None:
    """Le template déclaré existe et produit bien le format demandé.

    Import LOCAL de `templates`, qui tire `render` et donc jinja2 : `build_agent` est
    appelé par l'API et par les tests unitaires du graphe, qui n'ont pas à charger la
    chaîne de rendu pour valider un contrôle sans rapport.
    """
    # pylint: disable=import-outside-toplevel
    from app.main_pipeline_control.step4_action.postprocess import templates as template_store

    if templates_root is None:
        # Lu dans le CORPS, jamais en valeur par défaut d'argument : DATA_DIR est
        # substituable par monkeypatch, une valeur par défaut ne le serait plus.
        from app import config as app_config

        templates_root = app_config.get_data_dir() / "templates"

    reference = str(params.action.template_id)
    try:
        path = template_store.resolve_template(templates_root, reference)
    except (template_store.TemplateNotFoundError, ValueError) as err:
        raise InvalidDefinitionError(
            f"action.template_id={reference!r} : {err}. Le rapport aurait échoué après "
            "les trois premiers nœuds, une fois le travail déjà payé."
        ) from err

    produced = template_store.ALLOWED_EXTENSIONS.get(path.suffix.lower())
    if produced != params.action.format:
        raise InvalidDefinitionError(f"action.format={params.action.format!r} mais {path.name} produit du {produced!r}.")


def build_agent(control_params_json_path: str | Path) -> Any:
    """Construit le workflow exécutable d'un contrôle à partir de sa définition JSON.

    La version est dérivée du NOM DE FICHIER, jamais d'un champ du document : elle
    vivait en double dans la révision 1, et c'était le champ interne qui partait
    dans MLflow — tous les runs d'un contrôle neuf étaient étiquetés de la version
    de l'exemple recopié.
    """
    path = Path(control_params_json_path)
    params = ControlParams.model_validate_json(path.read_text(encoding="utf-8"))
    params = params.with_version(validate_version(path.stem))
    validate_static(params)
    return build_graph().compile().with_config({"configurable": {"params": params}})


def load_params(control_params_json_path: str | Path) -> ControlParams:
    """Charge et valide sans compiler — sert le dry-run et l'API."""
    path = Path(control_params_json_path)
    params = ControlParams.model_validate_json(path.read_text(encoding="utf-8"))
    return params.with_version(validate_version(path.stem))


def initial_state(
    params: ControlParams,
    sources: dict[str, str],
    *,
    run_id: str | None = None,
    control_date: str | None = None,
) -> ControlState:
    """Construit l'état de départ d'une exécution.

    `run_id` est un ULID et non l'horodatage : deux exécutions lancées dans la même
    seconde produiraient sinon la même clé primaire et le même répertoire.
    """
    return ControlState(
        control_id=params.control_id,
        control_version=params.version,
        control_date=control_date,
        run_id=run_id or str(ULID()),
        run_timestamp=utc_timestamp(),
        source_paths=dict(sources),
        errors=[],
    )


def write_definition(params: ControlParams, destination: Path) -> Path:
    """Sérialise un contrôle validé. Utilitaire de test et de fixture."""
    payload = params.model_dump(mode="json", exclude={"version"})
    # Passe par write_atomically, donc par la garde anti-auto-modification :
    # c'est la fonction qui sérialise l'artefact que l'agent créateur produit, donc
    # celle qui recevra un chemin d'origine agent (HERMES ne modifie jamais HERMES).
    write_atomically(destination, json.dumps(payload, ensure_ascii=False, indent=2))
    return destination
