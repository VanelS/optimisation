import base64
def str_to_base64(value: str) -> str:
    """Encode a string as a base64 string (conformité RGPD)."""
    return base64.b64encode(value.encode()).decode()
