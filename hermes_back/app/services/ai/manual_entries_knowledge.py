"""Base de connaissances de la catégorisation, consultable par le chatbot des écritures manuelles.

Trois sources, lues depuis les fichiers déjà utilisés par l'arbitrage IA du pipeline (même dossier
``data/controls/manual_entries_categorization``), pour que le chatbot et l'arbitrage s'appuient sur les mêmes
définitions :

* ``categorization_knowledge.json`` : taxonomie (macros, sous-macros, définitions, périmètre PnL / bilan) ;
* ``accounting_event_glossary.json`` : libellé de chaque event code et scénarios de référence ;
* ``acronyms.json`` (facultatif) : liste des acronymes. À défaut, une clé ``acronyms`` de
  ``categorization_knowledge.json`` est lue. Formats acceptés : ``{"acronyms": {"DATR": "définition"}}``,
  ``{"acronyms": [{"acronym": "DATR", "definition": "..."}]}``, avec une clé ``source`` facultative.

``load_knowledge`` fait les lectures disque ; le reste est pur. Un fichier absent ou illisible n'empêche pas les
autres d'être consultés : il est listé dans ``missing`` et l'outil le dit, sans inventer de contenu.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz, process

logger = logging.getLogger(__name__)

KNOWLEDGE_FILE = "categorization_knowledge.json"
EVENT_GLOSSARY_FILE = "accounting_event_glossary.json"
ACRONYMS_FILE = "acronyms.json"
_MAX_FILE_BYTES = 16 * 1024 * 1024
_MAX_TEXT = 600
_FUZZY_MIN_SCORE = 75.0
_ACRONYM_MIN_SCORE = 80.0


def _folded(text: object) -> str:
    raw = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", raw.casefold()).strip()


def _short(text: object) -> str:
    value = " ".join(str(text).split()) if text is not None else ""
    return value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + "…"


def _source_label(source: object, row: object = None) -> str:
    """Description lisible d'une source (fichier, feuille, colonnes, ligne), quelle que soit la forme de ses clés."""
    parts = []
    if isinstance(source, Mapping):
        parts = [f"{key} {value}" for key, value in source.items() if isinstance(value, (str, int, float)) and str(value).strip()]
    elif isinstance(source, str) and source.strip():
        parts = [source.strip()]
    if row is not None and str(row).strip():
        parts.append(f"ligne {row}")
    return ", ".join(parts) if parts else "source non précisée"


@dataclass(frozen=True)
class Submacro:
    name: str
    definition: str = ""
    scope_pnl_bs: str = ""
    desk_contexts: str = ""


@dataclass(frozen=True)
class Macro:
    name: str
    description: str = ""
    notes: str = ""
    submacros: tuple[Submacro, ...] = ()


@dataclass(frozen=True)
class EventCode:
    code: str
    label: str
    source: str
    contexts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Acronym:
    acronym: str
    definition: str
    source: str


@dataclass(frozen=True)
class KnowledgeBase:
    macros: tuple[Macro, ...] = ()
    events: Mapping[str, EventCode] = field(default_factory=dict)
    acronyms: Mapping[str, Acronym] = field(default_factory=dict)
    missing: tuple[str, ...] = ()

    # --- event codes -------------------------------------------------------
    def event(self, code: str) -> EventCode | None:
        """Event code exact (espaces et casse ignorés) ; jamais un code approché."""
        wanted = code.strip()
        found = self.events.get(wanted)
        if found is not None:
            return found
        return next((event for key, event in self.events.items() if key.casefold() == wanted.casefold()), None)

    def search_events(self, query: str, limit: int = 10) -> list[EventCode]:
        exact = self.event(query)
        if exact is not None:
            return [exact]
        choices = {code: _folded(f"{code} {event.label}") for code, event in self.events.items()}
        found = process.extract(_folded(query), choices, scorer=fuzz.WRatio, limit=limit, score_cutoff=_FUZZY_MIN_SCORE)
        return [self.events[str(key)] for _, _, key in found]

    # --- acronymes -----------------------------------------------------------
    def search_acronyms(self, query: str, limit: int = 10) -> list[Acronym]:
        wanted = query.strip().casefold()
        exact = [item for key, item in self.acronyms.items() if key.casefold() == wanted]
        if exact:
            return exact
        by_name = process.extract(
            _folded(query), {key: _folded(key) for key in self.acronyms}, scorer=fuzz.ratio, limit=limit, score_cutoff=_ACRONYM_MIN_SCORE
        )
        by_definition = process.extract(
            _folded(query),
            {key: _folded(item.definition) for key, item in self.acronyms.items()},
            scorer=fuzz.partial_ratio,
            limit=limit,
            score_cutoff=90.0,
        )
        keys = list(dict.fromkeys(str(key) for _, _, key in [*by_name, *by_definition]))
        return [self.acronyms[key] for key in keys[:limit]]

    # --- taxonomie -----------------------------------------------------------
    def macro(self, name: str) -> Macro | None:
        wanted = _folded(name)
        return next((macro for macro in self.macros if _folded(macro.name) == wanted), None)

    def search_taxonomy(self, query: str, limit: int = 10) -> list[tuple[Macro, Submacro | None]]:
        """Macros et sous-macros dont le nom ressemble à ``query`` ou dont la définition le contient."""
        wanted = _folded(query)
        matches: list[tuple[float, Macro, Submacro | None]] = []
        for macro in self.macros:
            score = float(fuzz.WRatio(wanted, _folded(macro.name)))
            if wanted and wanted in _folded(f"{macro.description} {macro.notes}"):
                score = max(score, 80.0)
            if score >= _FUZZY_MIN_SCORE:
                matches.append((score, macro, None))
            for submacro in macro.submacros:
                sub_score = float(fuzz.WRatio(wanted, _folded(submacro.name)))
                if wanted and wanted in _folded(submacro.definition):
                    sub_score = max(sub_score, 78.0)
                if sub_score >= _FUZZY_MIN_SCORE:
                    matches.append((sub_score, macro, submacro))
        matches.sort(key=lambda item: (-item[0], item[1].name, item[2].name if item[2] else ""))
        return [(macro, submacro) for _, macro, submacro in matches[:limit]]


# ---------------------------------------------------------------------------
# Lecture des fichiers
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> Any:
    if path.stat().st_size > _MAX_FILE_BYTES:
        raise ValueError("fichier de connaissance trop volumineux")
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _macros(data: Any) -> tuple[Macro, ...]:
    categories = data.get("categories") if isinstance(data, Mapping) else None
    if not isinstance(categories, Mapping):
        return ()
    macros = []
    for name, raw in sorted(categories.items()):
        if not isinstance(raw, Mapping):
            continue
        raw_definitions = raw.get("submacro_categories")
        definitions: Mapping[str, Any] = raw_definitions if isinstance(raw_definitions, Mapping) else {}
        names = set(definitions)
        known = raw.get("known_submacros_from_rules")
        if isinstance(known, list):
            names.update(str(item) for item in known if not str(item).startswith(("{dynamic:", "{expression_v1:")))
        submacros = []
        for submacro in sorted(names):
            raw_detail = definitions.get(submacro)
            detail: Mapping[str, Any] = raw_detail if isinstance(raw_detail, Mapping) else {}
            contexts = detail.get("desk_contexts")
            submacros.append(
                Submacro(
                    name=str(submacro),
                    definition=_short(detail.get("definition", "")),
                    scope_pnl_bs=_short(detail.get("scope_pnl_bs", "")),
                    desk_contexts=_short(json.dumps(contexts, ensure_ascii=False)) if contexts else "",
                )
            )
        macros.append(Macro(str(name), _short(raw.get("description", "")), _short(raw.get("notes", "")), tuple(submacros)))
    return tuple(macros)


def _context_text(context: Mapping[str, Any], code: str) -> str:
    roles = [
        label
        for key, label in (("opening_code", "ouverture"), ("amortization_code", "amortissement"), ("closing_code", "clôture"))
        if context.get(key) == code
    ]
    details = [
        f"{key} {value}"
        for key, value in context.items()
        if key not in ("opening_code", "amortization_code", "closing_code") and isinstance(value, (str, int, float)) and str(value).strip()
    ]
    chain = " → ".join(str(context.get(key) or "?") for key in ("opening_code", "amortization_code", "closing_code"))
    return _short(f"rôle {', '.join(roles) or 'non précisé'} dans le scénario {chain}" + (f" ({'; '.join(details)})" if details else ""))


def _events(data: Any) -> dict[str, EventCode]:
    if not isinstance(data, Mapping) or not isinstance(data.get("events"), Mapping):
        return {}
    source = data.get("source")
    raw_contexts = data.get("event_contexts")
    contexts = [context for context in raw_contexts if isinstance(context, Mapping)] if isinstance(raw_contexts, list) else []
    events = {}
    for code, definition in data["events"].items():
        if not isinstance(definition, Mapping):
            continue
        code_text = str(code).strip()
        mentions = tuple(
            _context_text(context, code_text)
            for context in contexts
            if code_text in (context.get("opening_code"), context.get("amortization_code"), context.get("closing_code"))
        )
        events[code_text] = EventCode(
            code_text, _short(definition.get("label", "")), _source_label(source, definition.get("row")), mentions
        )
    return events


def _acronyms(data: Any, fallback_source: str) -> dict[str, Acronym]:
    if not isinstance(data, Mapping):
        return {}
    raw = data.get("acronyms")
    source = _source_label(data.get("source")) if data.get("source") else fallback_source
    pairs: list[tuple[Any, Any]] = []
    if isinstance(raw, Mapping):
        pairs = list(raw.items())
    elif isinstance(raw, list):
        pairs = [(item.get("acronym"), item.get("definition")) for item in raw if isinstance(item, Mapping)]
    return {
        str(name).strip(): Acronym(str(name).strip(), _short(definition), source)
        for name, definition in pairs
        if isinstance(name, str) and name.strip() and isinstance(definition, str) and definition.strip()
    }


def load_knowledge(directory: Path) -> KnowledgeBase:
    """Lit les trois sources de ``directory`` ; chaque fichier absent ou illisible est noté dans ``missing``."""
    missing: list[str] = []
    knowledge_data: Any = None
    loaded: dict[str, Any] = {}
    for name in (KNOWLEDGE_FILE, EVENT_GLOSSARY_FILE, ACRONYMS_FILE):
        path = directory / name
        if not path.is_file():
            missing.append(name)
            continue
        try:
            loaded[name] = _read_json(path)
        except (OSError, ValueError) as exc:
            logger.warning("Fichier de connaissance illisible (%s) : %s", name, type(exc).__name__)
            missing.append(name)
    knowledge_data = loaded.get(KNOWLEDGE_FILE)
    acronyms = _acronyms(loaded.get(ACRONYMS_FILE), ACRONYMS_FILE) or _acronyms(knowledge_data, KNOWLEDGE_FILE)
    if ACRONYMS_FILE in missing and acronyms:
        missing.remove(ACRONYMS_FILE)  # la liste vient de la base de connaissances
    return KnowledgeBase(
        macros=_macros(knowledge_data),
        events=_events(loaded.get(EVENT_GLOSSARY_FILE)),
        acronyms=acronyms,
        missing=tuple(missing),
    )
