"""Independent, default-off preparation and audited submission gates."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class AssistantSettings:
    enabled: bool = False
    confirmation_enabled: bool = False
    audited_controls: frozenset[str] = frozenset()
    max_source_bytes: int = 8 * 1024 * 1024
    max_total_bytes: int = 16 * 1024 * 1024
    max_snapshot_bytes: int = 256 * 1024 * 1024
    max_unzipped_bytes: int = 32 * 1024 * 1024
    max_rows: int = 100_000
    max_columns: int = 256
    preparation_ttl_seconds: int = 1800
    chat_enabled: bool = False
    max_message_chars: int = 4000
    max_history_chars: int = 12000
    max_context_chars: int = 48000
    max_output_chars: int = 8000
    max_tool_result_chars: int = 6000
    max_tool_calls: int = 4
    max_provider_calls: int = 5
    max_output_tokens: int = 2048
    max_input_tokens: int = 60000
    chat_timeout_seconds: int = 60


_ENV_LOADED = False


def get_assistant_settings() -> AssistantSettings:
    global _ENV_LOADED
    if not _ENV_LOADED:
        env_file = Path(__file__).resolve().parents[3] / ".env"
        if env_file.exists():
            load_dotenv(env_file, override=False)
        _ENV_LOADED = True
    defaults = AssistantSettings()
    values = {}
    for name in defaults.__dataclass_fields__:
        raw = os.getenv(f"HERMES_ASSISTANT_{name.upper()}")
        if name in {"enabled", "confirmation_enabled", "chat_enabled"}:
            values[name] = (raw or "false").strip().lower() == "true"
        elif name == "audited_controls":
            references = frozenset(part.strip() for part in (raw or "").split(",") if part.strip())
            if any(not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}@v[0-9]{3}", ref) for ref in references):
                raise ValueError("Audited controls require explicit control@version references.")
            values[name] = references
        else:
            value = int(raw) if raw is not None else getattr(defaults, name)
            if not 1 <= value <= getattr(defaults, name):
                raise ValueError("Assistant limits may only be reduced from safe defaults.")
            values[name] = value
    return AssistantSettings(**values)
