"""Point d'entrée du backend - `python -m app.main`.

En v1, une CLI : elle suffit à démontrer un contrôle de bout en bout et sert de
support au « run d'essai à un » avant toute exécution réelle.
"""

import argparse
import json
import logging
import sys
from pathlib import Path

from app import config
from app.core.utils_io import utc_timestamp
from app.main_pipeline_control.graph.builder import build_agent, initial_state, load_params
from app.main_pipeline_control.graph.execute import execute_control

logger = logging.getLogger("hermes")

# Seuil de CLAUDE.md §13.4 : au-delà, on demande et on attend une réponse explicite.
# Un silence n'est pas un accord, donc la commande s'arrête au lieu de continuer.
_COST_CONFIRMATION_THRESHOLD_EUR = 0.20


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.main",
        description="HERMES - système de contrôle de données financières.",
    )
    parser.add_argument("--version", action="version", version=f"HERMES {config.VERSION}")
    subparsers = parser.add_subparsers(dest="commande", required=True)

    run_parser = subparsers.add_parser("run", help="exécute un contrôle sur un jeu de sources")
    run_parser.add_argument("control", type=Path, help="chemin du control_params.json (vNNN.json)")
    run_parser.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="NOM=CHEMIN",
        help="une par source déclarée ; répéter l'option",
    )

    show_parser = subparsers.add_parser("show", help="valide une définition et affiche son résumé")
    show_parser.add_argument("control", type=Path)

    subparsers.add_parser("docs", help="génère la documentation (diagrammes + HTML)")

    resolve_parser = subparsers.add_parser("resolve", help="résout les plages par agent (PAYANT) et écrit une nouvelle version")
    resolve_parser.add_argument("control", type=Path, help="chemin du control_params.json")
    resolve_parser.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="NOM",
        help="ne résoudre que cette source ; répéter l'option. "
        "SANS cette option, toutes les sources sont résolues - le run d'essai à UN "
        "consiste à en nommer une seule (CLAUDE.md §13.1).",
    )
    resolve_parser.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NOM=CHEMIN",
        help="le classeur de chaque source à résoudre",
    )
    resolve_parser.add_argument(
        "--yes",
        action="store_true",
        help="ne pas demander confirmation malgré le coût estimé",
    )

    serve_parser = subparsers.add_parser("serve", help="démarre l'API HTTP")
    serve_parser.add_argument("--host", default=config.API_HOST)
    serve_parser.add_argument("--port", type=int, default=config.API_PORT)
    serve_parser.add_argument("--reload", action="store_true", help="rechargement à chaud (dev)")

    return parser.parse_args(argv)


def _parse_sources(pairs: list[str]) -> dict[str, str]:
    """« crm=data/inputs/crm.xlsx » → {"crm": "data/inputs/crm.xlsx"}."""
    sources: dict[str, str] = {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"--source attend NOM=CHEMIN, reçu : {pair!r}")
        name, _, path = pair.partition("=")
        sources[name.strip()] = path.strip()
    return sources


def command_run(args: argparse.Namespace) -> int:
    """Exécute le graphe et affiche le résultat."""
    params = load_params(args.control)
    sources = _parse_sources(args.source)
    agent = build_agent(args.control)
    state = initial_state(params, sources)

    logger.info("exécution %s de %s@%s", state["run_id"], params.control_id, params.version)
    final = execute_control(agent, state, params)

    summary = {
        "run_id": final["run_id"],
        "control": f"{params.control_id}@{params.version}",
        "statuts": final.get("status_counts"),
        "ko_nouveaux": final.get("n_new_ko"),
        "excel": final.get("excel_path"),
        "envoi": final.get("send_status"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def command_show(args: argparse.Namespace) -> int:
    """Valide une définition sans rien lire."""
    params = load_params(args.control)
    print(
        json.dumps(
            {
                "control_id": params.control_id,
                "version": params.version,
                "label": params.label,
                "sources": list(params.source_names),
                "moteur": params.data_transformation.engine,
                "regles": [r.name for r in params.process_control.rules],
                "statuts": list(params.process_control.declared_statuses),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_docs(args: argparse.Namespace) -> int:
    """Génère les diagrammes et les deux HTML de documentation."""
    del args
    # pylint: disable=import-outside-toplevel
    from app.main_pipeline_control.step4_action.postprocess.docs_builder import build_documentation

    outputs = build_documentation()
    print(json.dumps({name: str(path) for name, path in outputs.items()}, indent=2))
    return 0


def command_resolve(args: argparse.Namespace) -> int:
    """Résout les plages par agent. **PAYANT** - annonce le chiffre avant de dépenser.

    Écrit une NOUVELLE version du contrôle : le bloc `resolution` d'une version
    publiée ne se réécrit jamais, sinon `control_version` cesse de
    désigner quelque chose de stable et l'auditabilité s'effondre.
    """
    # pylint: disable=import-outside-toplevel
    from app import config_pricing
    from app.core import control_store
    from app.main_pipeline_control.step1_data_ingestion.resolution import resolve_source

    params = load_params(args.control)
    inputs = _parse_sources(args.input)
    targets = args.source or [n for n in params.source_names if n in inputs]
    missing = [name for name in targets if name not in inputs]
    if missing:
        raise SystemExit(f"--input manquant pour : {missing}. Attendu : --input NOM=CHEMIN")

    estimated = config_pricing.estimate_resolution_cost(config.LLM_MODEL, len(targets))
    print(
        f"Estimation : {len(targets)} source(s) × "
        f"(~{config_pricing.TOKENS_PER_RESOLUTION_IN} jetons entrée + "
        f"{config_pricing.TOKENS_PER_RESOLUTION_OUT} sortie) sur {config.LLM_MODEL} "
        f"≈ {estimated:.4f} €",
        file=sys.stderr,
    )
    if not args.yes and estimated > _COST_CONFIRMATION_THRESHOLD_EUR:
        print(
            f"Au-delà de {_COST_CONFIRMATION_THRESHOLD_EUR:.2f} €, relancer avec --yes.",
            file=sys.stderr,
        )
        return 2

    run_id = f"resolve-{utc_timestamp()}"
    updated = json.loads(args.control.read_text(encoding="utf-8"))
    outcomes: dict[str, dict[str, object]] = {}
    for name in targets:
        outcome = resolve_source(
            Path(inputs[name]),
            name,
            params.data_ingestion.sources[name],
            db_path=config.get_db_path(),
            cache_root=config.get_untracked_dir() / "cache_llm",
            run_id=run_id,
        )
        updated["data_ingestion"]["sources"][name]["resolution"] = outcome.resolution.model_dump(mode="json")
        outcomes[name] = {
            "lignes": outcome.n_rows_read,
            "cout_eur": round(outcome.cost_eur, 6),
            "cache": outcome.cached,
            "raison": outcome.resolution.rationale,
        }

    created = control_store.save_version(config.get_data_dir() / "controls", params.control_id, updated)
    print(
        json.dumps(
            {"version_creee": created.version, "chemin": str(created.path), "sources": outcomes},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_serve(args: argparse.Namespace) -> int:
    """Démarre l'API. 127.0.0.1 par défaut.

    L'API est authentifiée via SSO MyCompany (OAuth2/OIDC) - toutes les routes métier
    exigent un cookie JWT valide. Le défaut d'écoute locale reste une bonne pratique
    de défense en profondeur, même avec authentification.
    """
    # pylint: disable=import-outside-toplevel
    # Imports locaux : fastapi et uvicorn sont des dépendances de groupe (backend).
    # Remontés en tête, `run` et `show` cesseraient de marcher sans elles.
    import uvicorn

    # 0.0.0.0 n'est pas la boucle locale : c'est l'écoute sur toutes les interfaces, réseau compris.
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        if config.settings.is_dev_mode:
            logger.error(
                "REFUS : IS_DEV_MODE=True avec écoute sur %s. Le mode développement court-circuite l'authentification.",
                args.host,
            )
            return 1
        logger.warning(
            "écoute sur %s - s'assurer que IS_DEV_MODE=False et que l'authentification SSO est correctement configurée.",
            args.host,
        )
    uvicorn.run(
        "app.api.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """Charge l'environnement de façon VISIBLE, puis dispatche."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s | %(message)s")
    config.load_environment()
    args = _parse_args(argv)
    commands = {
        "run": command_run,
        "show": command_show,
        "docs": command_docs,
        "serve": command_serve,
        "resolve": command_resolve,
    }
    return commands[args.commande](args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
