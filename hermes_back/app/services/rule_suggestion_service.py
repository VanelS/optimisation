"""Compatibility alias for the relocated rule suggestion service."""
import sys
from app.services.ai import rule_suggestion_service as _implementation
sys.modules[__name__] = _implementation
