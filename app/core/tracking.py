"""Façade de suivi MLflow. Adaptée du skill `mlflow-experiment`.

Quatre invariants, chacun étant la cicatrice d'une campagne de mesures perdue.
Les modifier demande de savoir ce qu'ils protègent.

1. **Aucun appel MLflow à l'import.** ``import mlflow`` se produit à l'intérieur des
   fonctions, jamais au chargement du module. C'est ce qui permet aux modules purs
   (``src/eval/``, ``src/transform/``) d'importer ce fichier sans tirer MLflow dans
   leur sous-processus de test (``test_repo_hygiene.py``).
2. **Les sites d'appel sont inconditionnels.** Le code métier écrit toujours
   ``with tracking.run(...) as active: active.log_metric(...)``. Quand le suivi est
   coupé, c'est un ``NullRun`` qui absorbe. Aucun ``if mlflow_enabled:`` ne doit se
   répandre dans le code métier.
3. **Le silence est BRUYANT.** Suivi inactif ou store injoignable donnent un
   avertissement sur *stderr*, pas un ``logger.debug`` que personne ne voit. Le mode
   d'échec réel de ce dispositif est un run qu'on croit tracé.
4. **Les clés sont assainies.** MLflow refuse certains caractères dans les noms de
   métriques, et un seul nom mal formé fait perdre les métriques *et* les artefacts
   du bloc entier.
"""

# Les imports locaux SONT l'invariant n°1 : remontés en tête, ils feraient de mlflow
# une dépendance d'import de tout module qui importe cette façade — y compris les
# modules purs, dont test_repo_hygiene vérifie précisément qu'ils ne le chargent pas.
# pylint: disable=import-outside-toplevel
#
# Les `except Exception` sont l'invariant n°3 : une panne du suivi DÉGRADE (on
# avertit sur stderr, on rend un NullRun), elle ne casse jamais le calcul métier.
# Restreindre à une liste de types laisserait passer celui qu'on n'a pas prévu, et
# un contrôle financier échouerait à cause de sa journalisation.
# pylint: disable=broad-exception-caught

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

from app import config
from app.core.utils_hash import sha256_file

# Noms des trois experiments — pas de préfixe à composer, les trois
# experiments sont déjà des noms complets.
EXECUTION_EXPERIMENT = "hermes/execution"
TRACES_EXPERIMENT = "hermes/traces"

# Paquets dont la version change un résultat (skill mlflow-experiment §1).
SENSITIVE_PACKAGES = (
    "mlflow",
    "pandas",
    "numpy",
    "duckdb",
    "langchain-core",
    "langgraph",
    "pydantic",
)

# Répertoires sans valeur de rejeu : dépendances installées, caches, sorties. La
# liste n'est pas une commodité — l'archive part de PROJECT_ROOT, donc sans elle un
# `frontend/node_modules/` fait entrer des dizaines de fichiers étrangers au dépôt
# dans CHAQUE run.
EXCLUDED_FROM_SOURCE = (
    ".venv",
    ".git",
    "__pycache__",
    "mlartifacts",
    "node_modules",
    "untracked",
)

_REFUSED = re.compile(r"[^0-9a-zA-Z_\-./ ]")
# La clé d'amorçage, pas un simple booléen : elle porte (uri, experiment). Un
# drapeau binaire rendait `setup()` DÉFINITIVEMENT inerte après le premier appel —
# donc un second appel visant un autre magasin était ignoré en silence, et les runs
# atterrissaient dans le magasin par défaut (`./mlruns`). C'est exactement le mode
# d'échec que §9.5 cherche à attraper : un run qu'on croit tracé au bon endroit.
_SETUP_KEY: tuple[str, str] | None = None
_AUTOLOG_DONE = False

warnings: list[str] = []


# ── Contrat de run ──────────────────────────────────────────────────────────


class RunHandle(Protocol):
    """Le strict nécessaire. Volontairement étroit : tout ce qui n'est pas ici doit
    passer par un artefact, ce qui force à écrire un fichier relisible.

    Les méthodes reprennent la sémantique MLflow correspondante ; les nommer
    autrement obligerait à traduire mentalement à chaque lecture de l'UI.
    """

    # pylint: disable=missing-function-docstring

    def log_param(self, key: str, value: Any) -> None: ...
    def log_params(self, values: Mapping[str, Any]) -> None: ...
    def log_metric(self, key: str, value: float, step: int | None = None) -> None: ...
    def log_metrics(self, values: Mapping[str, float], step: int | None = None) -> None: ...
    def set_tag(self, key: str, value: Any) -> None: ...
    def log_text(self, text: str, artifact_file: str) -> None: ...
    def log_artifact(self, local_path: str | Path, artifact_path: str | None = None) -> None: ...


class NullRun:
    """Absorbe tous les appels quand le suivi est inactif ou qu'aucun run parent
    n'est ouvert. Sans lui, chaque site d'appel porterait un ``if``, et le code
    métier finirait par ne plus rien tracer sans que personne s'en aperçoive.

    Ignorer ses arguments EST son travail : c'est ce qui permet aux sites d'appel de
    rester inconditionnels (invariant n°2).
    """

    # pylint: disable=missing-function-docstring, unused-argument

    def log_param(self, key: str, value: Any) -> None: ...
    def log_params(self, values: Mapping[str, Any]) -> None: ...
    def log_metric(self, key: str, value: float, step: int | None = None) -> None: ...
    def log_metrics(self, values: Mapping[str, float], step: int | None = None) -> None: ...
    def set_tag(self, key: str, value: Any) -> None: ...
    def log_text(self, text: str, artifact_file: str) -> None: ...
    def log_artifact(self, local_path: str | Path, artifact_path: str | None = None) -> None: ...


class MlflowRun:
    """Adaptateur mince sur le module ``mlflow``. Assainit les clés au passage.

    Les méthodes n'ont pas de docstring individuelle : elles implémentent une par
    une le protocole ``RunHandle``, qui les documente déjà. En dupliquer la
    description ici créerait deux textes à tenir à jour pour un seul contrat.
    """

    # pylint: disable=missing-function-docstring

    def __init__(self, mlflow_module: Any) -> None:
        self._mlflow = mlflow_module

    def log_param(self, key: str, value: Any) -> None:
        self._mlflow.log_param(sanitize_key(key), _bound(value))

    def log_params(self, values: Mapping[str, Any]) -> None:
        self._mlflow.log_params({sanitize_key(k): _bound(v) for k, v in values.items()})

    def log_metric(self, key: str, value: float, step: int | None = None) -> None:
        if _is_finite(value):
            self._mlflow.log_metric(sanitize_key(key), float(value), step=step)

    def log_metrics(self, values: Mapping[str, float], step: int | None = None) -> None:
        clean = {sanitize_key(k): float(v) for k, v in values.items() if _is_finite(v)}
        if clean:
            self._mlflow.log_metrics(clean, step=step)

    def set_tag(self, key: str, value: Any) -> None:
        self._mlflow.set_tag(sanitize_key(key), _bound(value))

    def log_text(self, text: str, artifact_file: str) -> None:
        self._mlflow.log_text(text, artifact_file)

    def log_artifact(self, local_path: str | Path, artifact_path: str | None = None) -> None:
        self._mlflow.log_artifact(str(local_path), artifact_path)


# ── Amorçage ────────────────────────────────────────────────────────────────


def tracking_enabled() -> bool:
    """Faux si mlflow est absent ou si MLFLOW_TRACKING est explicitement coupé."""
    if not config.get_mlflow_tracking_active():
        return False
    try:
        # Import de SONDAGE : on ne veut que savoir si le paquet est installable.
        # pylint: disable=unused-import
        import mlflow  # noqa: F401
    except ImportError:
        return False
    return True


def traces_enabled() -> bool:
    """Soupape indépendante : une trace peut peser plusieurs centaines de Ko."""
    return config.get_mlflow_traces_active()


def setup(experiment: str, *, traces_experiment: str | None = None) -> None:
    """Amorce le suivi. À appeler EN TÊTE de l'exécution, avant le premier appel LLM.

    L'ordre compte : une trace s'attache à l'experiment active au moment de l'appel.
    Sans cet amorçage, les traces atterrissent dans ``Default`` et on ne les
    retrouve jamais.
    """
    # pylint: disable=global-statement
    global _SETUP_KEY
    if not tracking_enabled():
        _warn("mlflow indisponible ou coupé : RIEN ne sera journalisé.")
        return

    uri = config.get_mlflow_tracking_uri()
    # Ré-amorçage dès que la CIBLE change, pas seulement au premier appel : le
    # magasin est lu par accesseur (donc substituable en test et par environnement),
    # et un amorçage « une fois pour toutes » ferait écrire au mauvais endroit
    # après le premier changement, sans le dire.
    if (uri, experiment) == _SETUP_KEY:
        return

    import mlflow

    try:
        mlflow.set_tracking_uri(uri)
        _ensure_experiment(mlflow, experiment)
        mlflow.set_experiment(experiment)
        if traces_experiment:
            _route_traces(mlflow, traces_experiment)
        enable_langchain_autolog()

        # Enregistrer le pricing BPCE pour que MLflow calcule les coûts
        # automatiquement sur chaque trace (modèles du gateway BPCE).
        from app.core.cost_tracking import register_bpce_pricing

        register_bpce_pricing()

        _SETUP_KEY = (uri, experiment)
    except Exception as error:  # noqa: BLE001 — on dégrade, on ne casse pas le calcul
        _warn(f"amorçage MLflow impossible ({uri}) : {error}")


def _ensure_experiment(mlflow_module: Any, name: str) -> str:
    """Crée l'experiment AVEC son emplacement d'artefacts, ou rend l'existante.

    `set_experiment()` seul crée l'experiment avec l'emplacement PAR DÉFAUT
    (`./mlruns/<id>`), relatif au répertoire courant — et cet emplacement est figé à
    la création : le corriger ensuite demande de supprimer l'experiment. Les
    artefacts partaient donc dans `backend/mlruns/` pendant que la base vivait dans
    `untracked/`, et §9.5 lisait un répertoire vide en concluant que rien n'était
    journalisé.
    """
    raw_root = f"{config.get_mlflow_artifact_root()}/{name}"
    # MLflow 3.15+ requiert un schéma d'URI reconnu pour l'emplacement des
    # artefacts. Un chemin brut (Windows ou POSIX) n'est plus accepté — il faut
    # le préfixer par file:/// pour que le registre d'artefacts le reconnaisse.
    if "://" not in raw_root:
        expected = Path(raw_root).as_uri()
    else:
        expected = raw_root
    existing = mlflow_module.get_experiment_by_name(name)
    if existing is not None:
        _warn_frozen_artifact_location(name, existing.artifact_location, expected)
        return str(existing.experiment_id)
    return str(mlflow_module.create_experiment(name, artifact_location=expected))


def _warn_frozen_artifact_location(name: str, current: str | None, expected: str) -> None:
    """Signale une experiment dont les artefacts partent ailleurs que prévu.

    MLflow FIGE `artifact_location` à la création : une experiment née avant que
    l'emplacement soit configuré garde le sien pour toujours, et aucun réglage ne le
    corrige. Le code écrit alors ses artefacts dans `./mlruns/` pendant que §9.5 les
    cherche dans `untracked/` — et conclut qu'ils n'ont pas été journalisés.

    On ne peut pas réparer (il faudrait supprimer l'experiment, donc son historique),
    donc on le DIT : c'est précisément le « run qu'on croit tracé » que l'invariant 3
    de ce module existe pour rendre bruyant.
    """
    if current and current.rstrip("/") != expected.rstrip("/"):
        _warn(
            f"experiment « {name} » : ses artefacts partent dans {current}, pas dans "
            f"{expected}. MLflow fige cet emplacement à la création — cette experiment "
            "est antérieure à la configuration actuelle. Pour la corriger, il faut "
            "repartir d'un magasin neuf (ou renommer l'experiment) ; sinon la "
            "le magasin MLflow lira un répertoire vide."
        )


def _route_traces(mlflow_module: Any, name: str) -> None:
    """Envoie les traces dans leur propre experiment, sans toucher aux runs (§9.1).

    Adapté pour MLflow 3.x : MlflowExperimentLocation a été remplacé par
    MlflowExperiment dans mlflow.tracing.destination. Le paramètre context_local
    a également été supprimé, l'isolation par thread étant désormais gérée
    nativement par MLflow via le contexte OpenTelemetry.
    """
    from mlflow.tracing.destination import MlflowExperiment

    experiment_id = _ensure_experiment(mlflow_module, name)
    mlflow_module.tracing.set_destination(MlflowExperiment(experiment_id=experiment_id))


def enable_langchain_autolog() -> None:
    """En MLflow 3, ``langchain.autolog()`` EST le tracing : il n'existe pas de
    ``mlflow.langgraph.autolog()``, LangGraph passe par celui-ci.
    Idempotent."""
    # Idempotence : réenregistrer le callback global dupliquerait chaque span.
    # pylint: disable=global-statement
    global _AUTOLOG_DONE
    if _AUTOLOG_DONE or not tracking_enabled():
        return
    try:
        import mlflow

        mlflow.langchain.autolog(log_traces=traces_enabled(), silent=True)
        _AUTOLOG_DONE = True
    except Exception as error:  # noqa: BLE001
        _warn(f"autolog LangChain indisponible : {error}")


def last_trace_id() -> str | None:
    """L'identifiant de la trace qui vient d'être produite, ou `None`.

    À appeler IMMÉDIATEMENT après l'appel tracé. L'identifiant est local au
    contexte OpenTelemetry : servi plus tard, depuis la couche API ou un autre
    thread, il rendrait `None` ou la trace d'une requête voisine. C'est la même
    contrainte que celle qui impose `propagate_context` au pool d'exécution.

    Rend `None` plutôt que de lever : une panne du suivi DÉGRADE, elle ne casse
    jamais le chemin métier.
    """
    if not tracking_enabled() or not traces_enabled():
        return None
    try:
        import mlflow

        return mlflow.get_last_active_trace_id()
    except Exception as error:  # noqa: BLE001
        _warn(f"identifiant de trace indisponible : {error}")
        return None


def trace_url(trace_id: str | None) -> str | None:
    """L'URL de la trace dans l'UI MLflow, ou `None` si elle n'est pas constructible.

    La route vient du bundle de l'interface (`experiments/:experimentId/traces/:traceId`)
    et non d'une supposition : MLflow ne construit pas ces URL côté serveur, donc
    aucune fonction de la bibliothèque ne les validerait à notre place.

    L'experiment visé est `hermes/traces` et pas celui du run : `_route_traces`
    envoie délibérément les traces dans leur propre experiment (§9.1), donc chercher
    la trace sous le run ne donnerait rien.
    """
    base = config.get_mlflow_ui_url()
    if not trace_id or not base or not tracking_enabled():
        return None
    try:
        import mlflow

        experiment_id = _ensure_experiment(mlflow, TRACES_EXPERIMENT)
    except Exception as error:  # noqa: BLE001
        _warn(f"URL de trace non construite : {error}")
        return None
    return f"{base}/#/experiments/{experiment_id}/traces/{trace_id}"


def propagate_context(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Enveloppe une fonction pour qu'elle garde la trace courante dans un thread.

    Sans ça, ``ThreadPoolExecutor.submit(fn, x)`` produit des spans orphelins : le
    contexte OpenTelemetry est local au thread.
    """
    if not tracking_enabled():
        return fn
    try:
        from opentelemetry import context as otel_context

        current = otel_context.get_current()

        def wrapped(*args: Any, **kwargs: Any) -> Any:
            token = otel_context.attach(current)
            try:
                return fn(*args, **kwargs)
            finally:
                otel_context.detach(token)

        return wrapped
    except Exception:  # noqa: BLE001
        return fn


# ── Le run ──────────────────────────────────────────────────────────────────


@contextmanager
def run(
    *,
    run_name: str | None = None,
    extra: Mapping[str, Any] | None = None,
    tags: Mapping[str, Any] | None = None,
    log_source: bool = True,
    log_context: bool = True,
) -> Iterator[RunHandle]:
    """Ouvre un run PARENT et y pose d'office le contexte de reproductibilité.

    Le contexte (git, environnement, commande) est posé ici et nulle part ailleurs :
    sinon un site d'appel l'oublie, et le run a l'air complet.
    """
    if not tracking_enabled():
        _warn(f"run « {run_name} » NON journalisé.")
        yield NullRun()
        return

    import mlflow

    # Le try n'enveloppe QUE l'ouverture du run. S'il enveloppait le `yield`, une
    # exception du code métier serait renvoyée dans le générateur, attrapée ici, et
    # remplacée par un « generator didn't stop after throw() » incompréhensible —
    # l'erreur réelle serait perdue.
    try:
        handle = mlflow.start_run(run_name=run_name)
    except Exception as error:  # noqa: BLE001
        _warn(f"run « {run_name} » non ouvert : {error}")
        yield NullRun()
        return

    with handle:
        active = MlflowRun(mlflow)
        if log_context:
            active.log_params(environment_info())
            active.set_tag("commande", " ".join(sys.argv))
            active.set_tag("cwd", str(Path.cwd()))
        if extra:
            active.log_params(extra)
        for key, value in (tags or {}).items():
            active.set_tag(key, value)
        if log_source:
            _archive_source(active)
        yield active


@contextmanager
def private_execution(*, run_id: str, control_id: str, control_version: str):
    """Track business IDs and metrics without autologging graph state or exceptions."""
    if not tracking_enabled():
        yield NullRun(), [], None
        return
    import mlflow
    from mlflow.langchain.langchain_tracer import MlflowLangchainTracer

    setup(EXECUTION_EXPERIMENT, traces_experiment=TRACES_EXPERIMENT)

    class PrivateTracer(MlflowLangchainTracer):
        # An inherited MLflow callback prevents automatic injection of a payload tracer.
        @property
        def ignore_chain(self):
            return True

        @property
        def ignore_llm(self):
            return True

        @property
        def ignore_agent(self):
            return True

        @property
        def ignore_retriever(self):
            return True

    ids = {"run_id": run_id, "control_id": control_id, "control_version": control_version}
    with run(run_name=f"{control_id}/{run_id}", extra=ids, log_source=False, log_context=False) as active:
        if not traces_enabled():
            yield active, [PrivateTracer()], None
            return
        with mlflow.start_span(name="assistant_execution", attributes=ids) as span:
            try:
                yield active, [PrivateTracer()], span.trace_id
            except BaseException:  # noqa: BLE001 - private exceptions must not enter exported span events
                # MLflow records the exception leaving a span, so sanitize before exit.
                active.set_tag("status", "failed")
                raise RuntimeError("assistant.execution_failed") from None


@contextmanager
def nested_run(
    *,
    run_name: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> Iterator[RunHandle]:
    """Ouvre un run ENFANT du run parent actif (un run par nœud).

    Sans run parent actif, ``mlflow.start_run(nested=True)`` lève. C'est le cas
    normal d'un test unitaire qui appelle un nœud directement, hors de tout run :
    on dégrade alors en ``NullRun`` plutôt que de propager l'exception — le nœud ne
    doit jamais échouer PARCE QUE le suivi n'est pas configuré (invariant 2).
    """
    if not tracking_enabled():
        yield NullRun()
        return

    import mlflow

    if mlflow.active_run() is None:
        yield NullRun()
        return

    try:
        handle = mlflow.start_run(run_name=run_name, nested=True)
    except Exception as error:  # noqa: BLE001
        _warn(f"run imbriqué « {run_name} » non ouvert : {error}")
        yield NullRun()
        return

    with handle:
        active = MlflowRun(mlflow)
        if extra:
            active.log_params(extra)
        yield active


# ── Contexte de reproductibilité ────────────────────────────────────────────


def code_version() -> dict[str, str]:
    """SHA court, branche, et surtout l'état de l'arbre.

    ``git_dirty`` est le champ qui compte : une mesure prise sur arbre modifié n'est
    pas rejouable depuis son commit, et sans ce drapeau rien ne le signale.
    """

    def _git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], capture_output=True, text=True, check=True, timeout=5).stdout.strip()
        except Exception:  # noqa: BLE001
            return "inconnu"

    modified = _git("status", "--porcelain")
    return {
        "git_sha": _git("rev-parse", "--short", "HEAD"),
        "git_branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "git_dirty": "true" if modified and modified != "inconnu" else "false",
        "git_modified": str(len(modified.splitlines())) if modified != "inconnu" else "0",
    }


def environment_info() -> dict[str, str]:
    """Version du code + versions des paquets qui déplacent un résultat."""
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _version

    info = code_version()
    info["python"] = platform.python_version()
    info["platform"] = platform.platform()
    for package in SENSITIVE_PACKAGES:
        try:
            info[f"pkg.{package}"] = _version(package)
        except PackageNotFoundError:
            continue
    return info


def log_prompts(active: RunHandle, root: str | Path, families: Iterable[str]) -> None:
    """Journalise le CONTENU de chaque prompt chargé, pas son nom de version.

    Un fichier de prompt se modifie sans changer de numéro. On journalise TOUTES les
    familles, pas seulement celle qu'on modifie : un run est une photographie de
    l'outil entier (skill mlflow-experiment §5).
    """
    root = Path(root)
    for family in families:
        directory = root / family
        marker = directory / "CHAMPION"
        version = marker.read_text().strip() if marker.exists() else "v001"
        for file in sorted((directory / version).glob("*.txt")):
            active.log_text(
                file.read_text(encoding="utf-8"),
                f"prompts/{family}/{version}/{file.name}",
            )


def log_agent_version(
    active: RunHandle,
    *,
    prompt_sets: Iterable[tuple[str, str, str]] = (),
    extra: Mapping[str, Any] | None = None,
) -> None:
    """Journalise les versions des composants de l'agent dans le run courant.

    ``prompt_sets`` est une séquence de ``(family, version, sha256)`` — les
    trois champs que ``PromptSet`` porte. ``extra`` loge des params
    supplémentaires (température, seed, etc.) sans que chaque site d'appel
    réinvente la clé.
    """
    for family, version, sha in prompt_sets:
        active.log_param(f"prompt.{family}.version", version)
        active.log_param(f"prompt.{family}.sha256", sha[:16])
    if extra:
        active.log_params(extra)


def log_dataset(path: str | Path, *, name: str, context: str, target: str | None = None) -> None:
    """Enregistre un split comme dataset MLflow, avec sa source et son sha256.

    ``source=`` est obligatoire : sans lui MLflow pose un ``CodeDatasetSource``
    construit depuis le nom du script, et ``dataset_source.load()`` ne rend plus
    rien (skill mlflow-experiment §4).
    """
    if not tracking_enabled():
        return
    import mlflow
    import pandas as pd

    path = Path(path)
    frame = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
    # `mlflow.data` est peuplé dynamiquement : ni les stubs mypy ni l'analyse
    # statique de pylint n'y voient `from_pandas`, qui existe pourtant à
    # l'exécution. Ignores locaux et documentés.
    dataset = mlflow.data.from_pandas(  # type: ignore[attr-defined]  # pylint: disable=no-member
        frame, source=str(path.resolve()), targets=target, name=name
    )
    mlflow.log_input(dataset, context=context)
    mlflow.log_param(f"data.{name}.sha256", sha256_file(path)[:16])
    mlflow.log_param(f"data.{name}.rows", len(frame))


def _source_files(root: Path) -> Iterator[Path]:
    """Les .py du dépôt, en ÉLAGUANT les répertoires exclus PENDANT la descente.

    `rglob("*.py")` filtre après coup : depuis la racine il traverse les ~12 000
    fichiers du `.venv/` pour n'en retenir aucun, à chaque run. Réassigner
    `dirnames[:]` EN PLACE est ce qui dit à `os.walk` de ne pas y descendre — une
    réaffectation simple (`dirnames = [...]`) casserait le lien et ne couperait rien.

    Le tri rend l'archive déterministe : sans lui l'ordre vient du système de
    fichiers, et deux zips au contenu identique n'ont plus la même empreinte.
    """
    for current, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_FROM_SOURCE)
        for filename in sorted(filenames):
            if filename.endswith(".py"):
                yield Path(current) / filename


def _archive_source(active: RunHandle) -> None:
    """Archive le source Python du dépôt. Le rejeu d'un run dont l'arbre était
    modifié n'est possible que par là.

    Ancré sur PROJECT_ROOT et non sur le répertoire courant, pour la même raison que
    l'URI de suivi : `python -m app.main` se lance depuis `backend/`, où il n'y a ni
    `uv.lock` ni `pyproject.toml`. Le run gardait alors une archive amputée de
    l'environnement qui l'a produit — soit exactement ce qui le rend rejouable.

    Le zip passe par un répertoire temporaire propre à l'appel : sous un nom fixe
    partagé, deux exécutions concurrentes (MAX_WORKERS > 1) s'écrasent l'une l'autre
    et un run archive le code d'un autre. Seul le dossier porteur est unique, le nom
    du fichier reste celui de l'artefact attendu.
    """
    root = config.PROJECT_ROOT
    scratch = config.get_untracked_dir()
    try:
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as workspace:
            archive = Path(workspace) / ".mlflow_source.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                for file in _source_files(root):
                    zf.write(file, file.relative_to(root))
            active.log_artifact(archive, "code")
        for lockfile in ("uv.lock", "pyproject.toml"):
            if (root / lockfile).exists():
                active.log_artifact(root / lockfile, "code")
    except Exception as error:  # noqa: BLE001
        _warn(f"archive du source impossible : {error}")


# ── Utilitaires ─────────────────────────────────────────────────────────────


def sanitize_key(key: str) -> str:
    """MLflow refuse certains caractères. Un seul nom mal formé fait perdre les
    métriques ET les artefacts du bloc entier : on assainit plutôt que d'échouer."""
    return _REFUSED.sub("_", key)


def _bound(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text[:500]


def _is_finite(value: Any) -> bool:
    """Écarte NaN et les infinis : MLflow les accepte et l'UI affiche alors une
    courbe illisible, ou pire, un taux qui a l'air d'être zéro."""
    # `value != value` est le test NaN sans importer math : NaN est la seule valeur
    # qui ne s'égale pas elle-même. pylint y voit une comparaison redondante.
    # pylint: disable=comparison-with-itself
    return isinstance(value, int | float) and value == value and abs(value) != float("inf")


def _warn(message: str) -> None:
    """Sur stderr, jamais en debug. Le silence est le mode d'échec de ce dispositif."""
    warnings.append(message)
    print(f"⚠  suivi : {message}", file=sys.stderr)
