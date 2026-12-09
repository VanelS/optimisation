"""Normalization of usage tokens from both Google-style and ALM/OpenAI-style metadata."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def extract_usage_counts(raw_usage: Mapping[str, Any] | None) -> dict[str, int | None]:
    """Extract normalized token metrics safely without inventing billed cost or defaults.

    Returns:
        {
            "tokens_in": int | None,
            "tokens_out": int | None,
            "cached_tokens": int | None,
            "reasoning_tokens": int | None,
            "total_tokens": int | None,
        }
    """
    if not isinstance(raw_usage, Mapping):
        return {
            "tokens_in": None,
            "tokens_out": None,
            "cached_tokens": None,
            "reasoning_tokens": None,
            "total_tokens": None,
        }

    def _safe_int(val: Any) -> int | None:
        if type(val) is int and 0 <= val <= 10_000_000:
            return val
        return None

    # Input tokens: promptTokenCount (Vertex/Google) or inputTokens (BPCE GenAI) or prompt_tokens
    tokens_in = _safe_int(raw_usage.get("promptTokenCount"))
    if tokens_in is None:
        tokens_in = _safe_int(raw_usage.get("inputTokens"))
    if tokens_in is None:
        tokens_in = _safe_int(raw_usage.get("prompt_tokens"))

    # Output tokens: candidatesTokenCount or outputTokens or completion_tokens
    tokens_out = _safe_int(raw_usage.get("candidatesTokenCount"))
    if tokens_out is None:
        tokens_out = _safe_int(raw_usage.get("outputTokens"))
    if tokens_out is None:
        tokens_out = _safe_int(raw_usage.get("completion_tokens"))

    # Total tokens: totalTokens or total_tokens
    total_tokens = _safe_int(raw_usage.get("totalTokens"))
    if total_tokens is None:
        total_tokens = _safe_int(raw_usage.get("total_tokens"))

    # Cached tokens: inputTokenDetails.cacheReadTokens or prompt_tokens_details.cached_tokens
    cached_tokens = None
    input_details = raw_usage.get("inputTokenDetails") or raw_usage.get("prompt_tokens_details")
    if isinstance(input_details, Mapping):
        cached_tokens = _safe_int(input_details.get("cacheReadTokens"))
        if cached_tokens is None:
            cached_tokens = _safe_int(input_details.get("cached_tokens"))

    # Reasoning tokens: outputTokenDetails.reasoningTokens or completion_tokens_details.reasoning_tokens
    reasoning_tokens = None
    output_details = raw_usage.get("outputTokenDetails") or raw_usage.get("completion_tokens_details")
    if isinstance(output_details, Mapping):
        reasoning_tokens = _safe_int(output_details.get("reasoningTokens"))
        if reasoning_tokens is None:
            reasoning_tokens = _safe_int(output_details.get("reasoning_tokens"))

    return {
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cached_tokens": cached_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
    }
