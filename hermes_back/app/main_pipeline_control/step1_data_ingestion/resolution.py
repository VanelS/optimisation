"""L'agent de résolution de plage — le SEUL appel LLM du nœud 1.

Les quatre obligations de CLAUDE.md §13 sont ici, et aucune n'est décorative :

1. **Run d'essai à un** — `resolve_source` résout UNE source ; la CLI `resolve`
   accepte `--source` pour n'en faire qu'une, et c'est ce qu'on lance en premier.
2. **Sauvegarde avant parsing** — la réponse brute est écrite dans le cache DÈS sa
   réception, avant toute validation. Parser d'abord fait perdre une réponse payée.
3. **Reprise** — la clé de cache est consultée avant chaque appel ; une relance ne
   repaie que ce qui n'a pas abouti.
4. **Plafond** — `budget.check_before_spending` refuse AVANT l'appel. Après,
   l'argent est parti.

**L'agent PROPOSE, le code MESURE.** `header_signature` et `expected_row_count` ne
viennent jamais du modèle : ils sont calculés en lisant réellement la plage proposée.
Un garde-fou dont la valeur de référence est hallucinée ne garde rien — il validerait
n'importe quel fichier futur contre un chiffre inventé.
"""
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from app import config, config_pricing
from app.core import budget, prompts
from app.core.llm_cache import LlmCache
from app.core.utils_hash import compute_header_signature, llm_cache_key, sha256_file
from app.core.utils_io import now_iso
from app.main_pipeline_control.models.control_params import Anchor, EndRule, ResolutionParams, SourceParams
from app.main_pipeline_control.step1_data_ingestion import workbook_tools
from app.main_pipeline_control.step1_data_ingestion.excel import AnchoredReading, BlockEnd, read_anchored
logger = logging.getLogger(__name__)
PROMPT_FAMILY: Final = "resolve_range"
_PROMPTS_ROOT: Final = Path(__file__).resolve().parent / "prompts"
TERMINAL_TOOL: Final = "propose_range"
class ResolutionFailedError(RuntimeError):
    """L'agent n'a pas produit de plage exploitable.

    Levé plutôt que retombé sur un défaut : une plage inventée pour « réussir » fait
    lire de travers en silence, ce qui est exactement le mode d'échec que tout le
    nœud 1 cherche à fermer.
    """
TOOL_SCHEMAS: Final[list[dict[str, Any]]] = [
    {
        "name": "list_sheets",
        "description": "Noms et dimensions de chaque feuille du classeur.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "peek_range",
        "description": "Aperçu textuel d'une feuille, borné à 30 lignes × 15 colonnes.",
        "parameters": {
            "type": "object",
            "properties": {
                "sheet": {"type": "string"},
                "first_row": {"type": "integer", "minimum": 1},
                "first_col": {"type": "integer", "minimum": 1},
            },
            "required": ["sheet"],
        },
    },
    {
        "name": "find_cells",
        "description": "Cellules dont le texte contient le motif, en références Excel.",
        "parameters": {
            "type": "object",
            "properties": {"sheet": {"type": "string"}, "pattern": {"type": "string"}},
            "required": ["sheet", "pattern"],
        },
    },
    {
        "name": "describe_types",
        "description": "Type inféré par colonne sur une plage de lignes.",
        "parameters": {
            "type": "object",
            "properties": {
                "sheet": {"type": "string"},
                "first_row": {"type": "integer", "minimum": 1},
                "last_row": {"type": "integer", "minimum": 1},
            },
            "required": ["sheet", "first_row", "last_row"],
        },
    },
    {
        "name": TERMINAL_TOOL,
        "description": "OUTIL TERMINAL : propose la plage retenue et arrête l'exploration.",
        "parameters": {
            "type": "object",
            "properties": {
                "sheet": {"type": "string"},
                "first_data_row": {"type": "integer", "minimum": 1},
                "first_col": {"type": "string"},
                "last_col": {"type": "string"},
                "header_rows": {"type": "integer", "minimum": 1, "maximum": 5},
                "end_kind": {"type": "string", "enum": ["until_blank", "fixed_row"]},
                "last_row": {"type": ["integer", "null"]},
                "exclude_pattern": {"type": ["string", "null"]},
                "rationale": {"type": "string"},
            },
            "required": ["sheet", "first_data_row", "first_col", "last_col", "rationale"],
        },
    },
]
@dataclass(frozen=True)
class ResolutionOutcome:
    """Ce qu'une résolution produit : le bloc à écrire, et ce qu'elle a coûté."""
    resolution: ResolutionParams
    n_rows_read: int
    cost_eur: float
    cached: bool
    n_llm_calls: int
def _run_tool(path: Path, name: str, arguments: dict[str, Any]) -> str:
    """Exécute un outil de lecture. Aucun n'écrit, aucun n'atteint le réseau."""
    if name == "list_sheets":
        return json.dumps([vars(s) for s in workbook_tools.list_sheets(path)], ensure_ascii=False)
    if name == "peek_range":
        return workbook_tools.peek_range(
            path,
            str(arguments["sheet"]),
            int(arguments.get("first_row", 1)),
            int(arguments.get("first_col", 1)),
        )
    if name == "find_cells":
        return json.dumps(
            workbook_tools.find_cells(path, str(arguments["sheet"]), str(arguments["pattern"])),
            ensure_ascii=False,
        )
    if name == "describe_types":
        return json.dumps(
            workbook_tools.describe_types(
                path,
                str(arguments["sheet"]),
                int(arguments["first_row"]),
                int(arguments["last_row"]),
            ),
            ensure_ascii=False,
        )
    return f"outil inconnu : {name!r}"
def _converse(model: Any, path: Path, messages: list[Any], max_iterations: int) -> dict[str, Any]:
    """Boucle BORNÉE d'appels d'outils, jusqu'à l'outil terminal.

    Une boucle explicite plutôt qu'un exécuteur d'agent tout fait : on voit le
    plafond d'itérations, on voit chaque appel, et on peut compter les jetons. Un
    exécuteur opaque rend ces trois choses invisibles — or ce sont exactement les
    trois que §13 demande de surveiller.
    """
    from langchain_core.messages import ToolMessage  # pylint: disable=import-outside-toplevel
    usage = {"tokens_in": 0, "tokens_out": 0, "n_calls": 0}
    for _ in range(max_iterations):
        response = model.invoke(messages)
        usage["n_calls"] += 1
        metadata = getattr(response, "usage_metadata", None) or {}
        usage["tokens_in"] += int(metadata.get("input_tokens", 0))
        usage["tokens_out"] += int(metadata.get("output_tokens", 0))
        messages.append(response)
        tool_calls = list(getattr(response, "tool_calls", []) or [])
        if not tool_calls:
            raise ResolutionFailedError(
                f"l'agent a répondu sans appeler d'outil. La plage doit être proposée par {TERMINAL_TOOL!r}, jamais en texte libre."
            )
        for call in tool_calls:
            if call["name"] == TERMINAL_TOOL:
                return {"proposal": dict(call["args"]), "usage": usage}
            messages.append(
                ToolMessage(
                    content=_run_tool(path, call["name"], dict(call["args"])),
                    tool_call_id=call["id"],
                )
            )
    raise ResolutionFailedError(
        f"plafond de {max_iterations} itérations atteint sans proposition "
        "(INGESTION_AGENT_MAX_ITERATIONS). Le classeur est probablement trop "
        "inhabituel pour une résolution automatique : saisir la plage à la main."
    )
def _converse_openai_compatible(path: Path, system: str, user: str, max_iterations: int) -> dict[str, Any]:
    """La même boucle bornée, en appels d'outils natifs sur l'endpoint OpenAI-compatible.

    Même contrat que `_converse` : la proposition de l'outil terminal et les jetons consommés.
    """
    from app.core.openai_compatible import OpenAICompatibleAgent, OpenAICompatibleLLM  # pylint: disable=import-outside-toplevel

    def reader(name: str) -> Any:
        return lambda **arguments: _run_tool(path, name, arguments)

    agent = OpenAICompatibleAgent(
        OpenAICompatibleLLM(),
        {schema["name"]: reader(schema["name"]) for schema in TOOL_SCHEMAS},
        schemas=TOOL_SCHEMAS,
        system_prompt=system,
        max_iterations=max_iterations,
        temperature=config.TEMPERATURE,
    )
    for event in agent.stream(user):
        # Des arguments vides ou illisibles ne sont pas une proposition : l'agent renvoie l'erreur au modèle.
        if event["type"] == "tool_call" and event["name"] == TERMINAL_TOOL and event["arguments"]:
            usage = {"tokens_in": agent.usage["prompt_tokens"], "tokens_out": agent.usage["completion_tokens"], "n_calls": agent.usage["calls"]}
            return {"proposal": dict(event["arguments"]), "usage": usage}
        if event["type"] == "error":
            raise ResolutionFailedError(f"appel LLM en échec pendant la résolution : {event['message']}")
    raise ResolutionFailedError(
        f"l'agent a terminé sans proposition ({max_iterations} itérations au plus, INGESTION_AGENT_MAX_ITERATIONS). "
        f"La plage doit être proposée par {TERMINAL_TOOL!r}, jamais en texte libre."
    )
def _measure(path: Path, proposal: dict[str, Any], header_rows: int) -> tuple[Any, list[int]]:
    """Lit RÉELLEMENT la plage proposée. C'est ce qui transforme une proposition en
    garde-fou : sans lecture, `expected_row_count` serait un chiffre inventé."""
    kind = str(proposal.get("end_kind") or "until_blank")
    reading = AnchoredReading(
        sheet=str(proposal["sheet"]),
        first_data_row=int(proposal["first_data_row"]),
        first_col=str(proposal["first_col"]).upper(),
        last_col=str(proposal["last_col"]).upper(),
        header_rows=header_rows,
        end=BlockEnd(
            kind=kind,
            # `last_row` n'est transmis QUE pour « fixed_row » : avec « until_blank »
            # il serait une seconde règle de fin concurrente, et `BlockEnd` le refuse.
            # Un modèle qui renvoie les deux se corrige ici plutôt que de faire lever.
            last_row=int(proposal["last_row"]) if kind == "fixed_row" else None,
            exclude_pattern=proposal.get("exclude_pattern"),
        ),
    )
    return read_anchored(path, reading)
def _build_resolution(proposal: dict[str, Any], columns: list[str], n_rows: int, model_name: str, mode: str) -> ResolutionParams:
    """Assemble le bloc `resolution`. Les deux gardes sont MESURÉS, pas proposés."""
    return ResolutionParams(
        mode=mode,  # type: ignore[arg-type]
        resolved_at=now_iso(),
        resolved_by=model_name,
        anchor=Anchor(
            sheet=str(proposal["sheet"]),
            first_data_row=int(proposal["first_data_row"]),
            first_col=str(proposal["first_col"]).upper(),
            last_col=str(proposal["last_col"]).upper(),
        ),
        end_rule=EndRule(
            kind=str(proposal.get("end_kind") or "until_blank"),  # type: ignore[arg-type]
            last_row=proposal.get("last_row"),
            exclude_rows_matching=proposal.get("exclude_pattern"),
        ),
        header_signature=f"sha256:{compute_header_signature(columns)}",
        expected_row_count=n_rows,
        rationale=str(proposal.get("rationale") or ""),
    )
def resolve_source(
    path: Path,
    source_name: str,
    params: SourceParams,
    *,
    db_path: Path,
    cache_root: Path,
    run_id: str,
    mode: str = "frozen",
) -> ResolutionOutcome:
    """Résout la plage d'UNE source. Le run d'essai à un, c'est exactement ça.

    Rend le bloc `resolution` prêt à être écrit dans une nouvelle version du
    contrôle — jamais dans la version en cours (§6.2).
    """
    if not params.instruction:
        raise ResolutionFailedError(
            f"source {source_name!r} : aucune `instruction`. L'agent de résolution a "
            "besoin d'une consigne en français décrivant ce qu'il faut lire."
        )
    prompt_set = prompts.load_prompts(PROMPT_FAMILY, root=_PROMPTS_ROOT)
    model_name = config.LLM_MODEL
    key = llm_cache_key(
        input_sha=sha256_file(path),
        instruction=params.instruction,
        prompt_set_sha=prompt_set.sha256,
        model=model_name,
        temperature=config.TEMPERATURE,
    )
    cache = LlmCache(cache_root)
    hit = cache.get(key)
    if hit is not None:
        logger.info("résolution %s servie par le cache (0 €)", source_name)
        proposal = json.loads(hit.raw)
        usage = {"tokens_in": 0, "tokens_out": 0, "n_calls": 0}
        cached = True
    else:
        proposal, usage = _call_agent(path, source_name, params, prompt_set=prompt_set, db_path=db_path, run_id=run_id)
        cached = False
        # OBLIGATION 2 : écrit AVANT tout parsing. Si `_measure` lève juste après,
        # la réponse payée est acquise et la relance ne la repaiera pas.
        cache.put(
            key,
            json.dumps(proposal, ensure_ascii=False),
            model=model_name,
            tokens_in=usage["tokens_in"],
            tokens_out=usage["tokens_out"],
            cost_eur=config_pricing.cost_eur(model_name, tokens_in=usage["tokens_in"], tokens_out=usage["tokens_out"]),
        )
    header_rows = int(proposal.get("header_rows") or params.header.rows)
    data, _ = _measure(path, proposal, header_rows)
    resolution = _build_resolution(proposal, [str(c) for c in data.columns], len(data), model_name, mode)
    cost = config_pricing.cost_eur(model_name, tokens_in=usage["tokens_in"], tokens_out=usage["tokens_out"])
    budget.record_call(
        db_path,
        run_id=run_id,
        model=model_name,
        purpose=f"resolve_range/{source_name}",
        tokens_in=usage["tokens_in"],
        tokens_out=usage["tokens_out"],
        cost_eur=cost,
        cached=cached,
    )
    return ResolutionOutcome(
        resolution=resolution,
        n_rows_read=len(data),
        cost_eur=0.0 if cached else cost,
        cached=cached,
        n_llm_calls=int(usage["n_calls"]),
    )
def _call_agent(
    path: Path,
    source_name: str,
    params: SourceParams,
    *,
    prompt_set: prompts.PromptSet,
    db_path: Path,
    run_id: str,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Vérifie le budget, PUIS appelle. Jamais l'inverse."""
    # pylint: disable=import-outside-toplevel
    from langchain_core.messages import HumanMessage, SystemMessage
    from app.core.llm import build_chat_model
    estimated = config_pricing.estimate_resolution_cost(config.LLM_MODEL, 1)
    budget.check_before_spending(
        db_path,
        run_id=run_id,
        estimated_eur=estimated,
        limits=budget.BudgetLimits(
            per_run=config.get_budget_max_eur_per_run(),
            per_day=config.get_budget_max_eur_per_day(),
        ),
    )
    logger.info(
        "résolution %s : ~%.4f € estimés (%d jetons entrée + %d sortie, %s)",
        source_name,
        estimated,
        config_pricing.TOKENS_PER_RESOLUTION_IN,
        config_pricing.TOKENS_PER_RESOLUTION_OUT,
        config.LLM_MODEL,
    )
    messages: list[Any] = [
        SystemMessage(content=prompt_set.render("system")),
        HumanMessage(
            content=prompt_set.render(
                "user",
                source_name=source_name,
                instruction=params.instruction,
                header_rows=params.header.rows,
                sheet=params.sheet or "(non précisée)",
                workbook_summary=workbook_tools.workbook_summary(path),
            )
        ),
    ]
    if config.settings.use_openai_compatible:
        result = _converse_openai_compatible(path, messages[0].content, messages[1].content, config.INGESTION_AGENT_MAX_ITERATIONS)
    else:
        model = build_chat_model().bind_tools(TOOL_SCHEMAS)
        result = _converse(model, path, messages, config.INGESTION_AGENT_MAX_ITERATIONS)
    return result["proposal"], result["usage"]
