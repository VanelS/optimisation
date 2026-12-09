import base64
import json


def json_to_base64(data: dict) -> str:
    """Encode a dictionary as a base64 string."""
    return base64.b64encode(json.dumps(data).encode()).decode()


def str_to_base64(value: str) -> str:
    """Encode a string as a base64 string (conformité RGPD)."""
    return base64.b64encode(value.encode()).decode()
