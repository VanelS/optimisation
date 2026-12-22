"""Reglages poses par l'administrateur : controles desactives, catalogue des modeles de chat, roles qui promeuvent.

Un fichier JSON a cote des controles (`<data>/admin_settings.json`), comme `data/admins.json` :
les controles vivent deja sur ce disque, et une table demanderait une migration.
Fichier absent = rien n'est desactive. Fichier illisible = erreur bruyante : re-exposer en
silence un controle que l'administrateur a coupe serait pire qu'une 500.
"""

import json
import os
import threading
from pathlib import Path
from typing import Any

from app import config

FILE_NAME = "admin_settings.json"
# Modeles cables par l'environnement : cle publique -> libelle. Leurs IDs gateway restent dans la configuration.
CHAT_MODEL_LABELS = {"gpt-5.6-sol": "GPT 5.6 Sol", "claude-sonnet-4.6": "Claude Sonnet 4.6"}
# Forme d'une cle publique de modele (aussi celle de `ChatModelKey` dans app/schemas/ai.py).
MODEL_KEY_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"

_LOCK = threading.Lock()


def _path(data_dir: Path | None) -> Path:
    return (data_dir or config.get_data_dir()) / FILE_NAME


def load(data_dir: Path | None = None) -> dict[str, Any]:
    try:
        raw = json.loads(_path(data_dir).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    return {
        "disabled_controls": sorted({str(item) for item in raw.get("disabled_controls", [])}),
        "disabled_models": sorted({str(item) for item in raw.get("disabled_models", [])}),
        "default_model": raw.get("default_model"),
        # Modeles ajoutes dans la console : {"key", "label", "model_id"} ; l'ID gateway ne sort jamais vers les utilisateurs.
        "custom_models": [{name: str(item[name]) for name in ("key", "label", "model_id")} for item in raw.get("custom_models", [])],
        # Roles qui passent une version en champion (None : jamais regle, tous les roles) et les derniers changements
        # {"at", "by", "roles"} ; lus par `app/services/promotion_rights.py`.
        "promotion_roles": None if raw.get("promotion_roles") is None else [str(item) for item in raw["promotion_roles"]],
        "promotion_roles_changes": [
            {"at": str(item.get("at", "")), "by": str(item.get("by", "")), "roles": [str(role) for role in item.get("roles", [])]}
            for item in raw.get("promotion_roles_changes", [])
        ],
    }


def update(data_dir: Path | None = None, **changes: Any) -> dict[str, Any]:
    """Lecture-modification-ecriture atomique (fichier temporaire puis `os.replace`)."""
    # shortcut: the lock is per process, two workers saving at the same instant keep the last write; move to a table if admins edit concurrently
    with _LOCK:
        data = load(data_dir) | changes
        path = _path(data_dir)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temporary, path)
        return data


def is_control_disabled(control_id: str, data_dir: Path | None = None) -> bool:
    return control_id in load(data_dir)["disabled_controls"]


def chat_models(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Catalogue du chat : les modeles cables par l'environnement, puis ceux ajoutes par l'administrateur."""
    data = load(data_dir)
    wired_ids = (config.settings.hermes_chat_model_gpt_56_sol_id, config.settings.hermes_chat_model_claude_sonnet_46_id)
    models = [
        {"key": key, "label": label, "model_id": model_id, "builtin": True}
        for (key, label), model_id in zip(CHAT_MODEL_LABELS.items(), wired_ids, strict=True)
    ]
    models += [{**item, "builtin": False} for item in data["custom_models"]]
    return [{**item, "enabled": item["key"] not in data["disabled_models"]} for item in models]


def default_chat_model(configured: str, data_dir: Path | None = None) -> str:
    """Modele par defaut effectif : le choix de l'administrateur s'il est propose, sinon le premier propose."""
    data = load(data_dir)
    enabled = [item["key"] for item in chat_models(data_dir) if item["enabled"]]
    for candidate in (data["default_model"], configured):
        if candidate in enabled:
            return candidate
    return enabled[0] if enabled else configured
