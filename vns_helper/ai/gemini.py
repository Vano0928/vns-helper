"""Gemini API error classification, retry/backoff, and ThinkingConfig helpers."""

from __future__ import annotations

import random

from google.genai import types

from vns_helper.config import (
    RETRY_BASE_DELAY_SEC,
    RETRY_MAX_DELAY_SEC,
    RETRY_RATE_LIMIT_BASE_DELAY_SEC,
)


def is_non_retryable_api_error(exc: Exception) -> bool:
    """Return True for permanent API config/auth errors where retrying won't help."""
    msg = str(exc).lower()
    permanent_markers = (
        "401",
        "403",
        "404",
        "not_found",
        "permission_denied",
        "api_key_invalid",
        "invalid_argument",
    )
    return any(marker in msg for marker in permanent_markers)


def is_rate_limit_or_overload_error(exc: Exception) -> bool:
    """Return True for rate-limit (429) or transient service overload (503) errors."""
    msg = str(exc).lower()
    markers = (
        "429",
        "resource_exhausted",
        "rate limit",
        "quota",
        "503",
        "unavailable",
        "overloaded",
    )
    return any(marker in msg for marker in markers)


def compute_backoff_delay(attempt: int, is_rate_limit: bool = False) -> float:
    """Calculate exponential backoff delay with jitter for a 1-based failed attempt."""
    base = RETRY_RATE_LIMIT_BASE_DELAY_SEC if is_rate_limit else RETRY_BASE_DELAY_SEC
    delay = base * (2 ** (attempt - 1))
    jitter = random.uniform(0.0, 0.5)
    return min(delay + jitter, RETRY_MAX_DELAY_SEC)


def _resolve_thinking_level(name: str) -> object:
    """Resolve a ThinkingLevel enum member when available, else uppercase string."""
    enum_cls = getattr(types, "ThinkingLevel", None)
    if enum_cls is not None and hasattr(enum_cls, name):
        return getattr(enum_cls, name)
    return name


def build_thinking_config(
    model: str, enable_reasoning: bool
) -> types.ThinkingConfig | None:
    """Build a model-appropriate ``types.ThinkingConfig`` for Gemini 3+/4+ models.

    - ``gemini-3.5-flash-lite`` (and other flash-lite / 3.0–3.7 flash models) use
      ``MINIMAL`` when reasoning is disabled and ``MEDIUM`` when enabled.
    - ``gemini-3.8-flash`` (and ``pro`` / Gemini 4+ models) do not accept ``MINIMAL``;
      they use ``LOW`` when reasoning is disabled and ``MEDIUM`` when enabled.
    - Non-thinking models return ``None``.
    """
    lower = model.strip().lower()

    if any(prefix in lower for prefix in ("gemini-3", "gemini-4")):
        if enable_reasoning:
            return types.ThinkingConfig(
                thinking_level=_resolve_thinking_level("MEDIUM")
            )

        supports_minimal = (
            "flash-lite" in lower
            or any(
                tag in lower
                for tag in (
                    "gemini-3.0-flash",
                    "gemini-3-flash",
                    "gemini-3.5-flash",
                    "gemini-3.7-flash",
                )
            )
        ) and "pro" not in lower
        off_level = "MINIMAL" if supports_minimal else "LOW"
        return types.ThinkingConfig(thinking_level=_resolve_thinking_level(off_level))

    return None
