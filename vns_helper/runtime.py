"""Task-scoped runtime context: callbacks, structured log routing, and cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import threading
from typing import Literal

from vns_helper.config import SolverConfig, default_solver_config
from vns_helper.models import TabInfo


class SessionCancelled(Exception):
    """Raised when an active exporter session is aborted via a cancellation flag."""


@dataclass
class SolverCallbacks:
    """Optional hooks for streaming logs, status, hold prompts, and cancellation."""

    on_log: Callable[[str, str], None] | None = None
    on_status: Callable[[str], None] | None = None
    on_tabs_detected: Callable[[list[TabInfo]], None] | None = None
    on_exporter_hold: Callable[[str], Awaitable[Literal["resume", "abort"]]] | None = (
        None
    )
    cancel_event: threading.Event | None = None


_ACTIVE_CONFIG: ContextVar[SolverConfig | None] = ContextVar(
    "_ACTIVE_CONFIG", default=None
)
_ACTIVE_CALLBACKS: ContextVar[SolverCallbacks | None] = ContextVar(
    "_ACTIVE_CALLBACKS", default=None
)


@contextmanager
def session_context(
    config: SolverConfig,
    callbacks: SolverCallbacks | None = None,
) -> Iterator[None]:
    """Bind a SolverConfig and SolverCallbacks to the current asyncio task scope."""
    cfg_token = _ACTIVE_CONFIG.set(config)
    cb_token = _ACTIVE_CALLBACKS.set(callbacks)
    try:
        yield
    finally:
        _ACTIVE_CONFIG.reset(cfg_token)
        _ACTIVE_CALLBACKS.reset(cb_token)


def get_active_config() -> SolverConfig:
    """Return the active SolverConfig for the current async task, or defaults."""
    cfg = _ACTIVE_CONFIG.get()
    return cfg if cfg is not None else default_solver_config()


def get_active_callbacks() -> SolverCallbacks | None:
    """Return the active SolverCallbacks for the current async task, if any."""
    return _ACTIVE_CALLBACKS.get()


def classify_log_level(message: str) -> str:
    """Classify a solver log line into a semantic tag for color-coded UI output."""
    stripped = message.lstrip()
    if stripped.startswith("[HOLD]"):
        return "hold"
    if stripped.startswith(("[ERROR]", "[STOP]")):
        return "error"
    if stripped.startswith(("[SAFETY STOP]", "[SAFETY]")):
        return "safety"
    if stripped.startswith(("[WARN]", "[BACKOFF]")):
        return "warn"
    if stripped.startswith("[STEP]"):
        return "step"
    if stripped.startswith(("[VERIFY]", "[DONE]", "[MEMORY]", "[UPLOAD]", "[EXPORT]")):
        return "success"
    if stripped.startswith("[LEARN]"):
        return "session"
    if stripped.startswith(("[ACTION]", "[DOWNLOAD]", "[CONVERT]")):
        return "action"
    if stripped.startswith(("[SESSION]", "[SKIP]", "[SCAN]", "[CLASSIFY]")):
        return "session"
    if stripped.startswith(("[INFO]", "[WAIT]")):
        return "info"
    return "default"


def emit_log(message: str, level: str | None = None) -> None:
    """Route solver output to the active GUI callback or stdout in CLI mode."""
    cb = _ACTIVE_CALLBACKS.get()
    if cb is not None and cb.on_log is not None:
        cb.on_log(level or classify_log_level(message), message)
    else:
        print(message, flush=True)


def emit_status(status_text: str) -> None:
    """Notify the UI of a high-level status change if a callback is registered."""
    cb = _ACTIVE_CALLBACKS.get()
    if cb is not None and cb.on_status is not None:
        cb.on_status(status_text)


def check_cancelled() -> None:
    """Raise SessionCancelled immediately if the active cancellation event is set."""
    cb = _ACTIVE_CALLBACKS.get()
    if cb is not None and cb.cancel_event is not None and cb.cancel_event.is_set():
        raise SessionCancelled("Session aborted by user.")


async def cancellable_sleep(seconds: float) -> None:
    """Sleep in short slices while checking the cancellation flag."""
    if seconds <= 0:
        check_cancelled()
        return
    remaining = float(seconds)
    while remaining > 0:
        check_cancelled()
        chunk = min(0.1, remaining)
        await asyncio.sleep(chunk)
        remaining -= chunk
    check_cancelled()
