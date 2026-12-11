"""Dedicated background asyncio daemon worker for non-blocking GUI execution."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import threading
from typing import Any, Literal

from vns_helper.runtime import SolverCallbacks


class AsyncExporterWorker:
    """Runs one Lecture Exporter coroutine inside a dedicated background daemon thread."""

    def __init__(
        self,
        *,
        coro_factory: Callable[[SolverCallbacks], Awaitable[Any]],
        on_log: Callable[[str, str], None],
        on_status: Callable[[str], None],
        on_hold_ui: Callable[[str], None],
        on_finished: Callable[[Any, Exception | None], None],
        thread_name: str = "vns-exporter-asyncio",
    ) -> None:
        self._coro_factory = coro_factory
        self._on_log = on_log
        self._on_status = on_status
        self._on_hold_ui = on_hold_ui
        self._on_finished = on_finished

        self.cancel_event = threading.Event()
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[Any] | None = None
        self._pending_hold_future: asyncio.Future[Literal["resume", "abort"]] | None = (
            None
        )
        self._thread = threading.Thread(
            target=self._run_thread,
            name=thread_name,
            daemon=True,
        )

    def start(self) -> None:
        """Start the background asyncio daemon thread."""
        self._thread.start()

    def is_alive(self) -> bool:
        """Return True while the background thread is still running."""
        return self._thread.is_alive()

    def signal_resume_hold(self) -> None:
        """Resume an active `[HOLD]` pause inside the exporter task."""
        with self._lock:
            loop = self._loop
            hold_fut = self._pending_hold_future

        if loop is not None and not loop.is_closed() and hold_fut is not None:
            loop.call_soon_threadsafe(self._resolve_future, hold_fut, "resume")

    def abort(self) -> None:
        """Safely cancel the active asyncio task and unblock any pending `[HOLD]` pause."""
        self.cancel_event.set()
        with self._lock:
            loop = self._loop
            task = self._task
            hold_fut = self._pending_hold_future

        if loop is None or loop.is_closed():
            return

        if hold_fut is not None:
            loop.call_soon_threadsafe(self._resolve_future, hold_fut, "abort")
        if task is not None and not task.done():
            loop.call_soon_threadsafe(task.cancel)

    @staticmethod
    def _resolve_future(future: asyncio.Future, value: object) -> None:
        if not future.done():
            future.set_result(value)

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            self._loop = loop

        result: Any = None
        error: Exception | None = None

        async def _on_exporter_hold(reason: str) -> Literal["resume", "abort"]:
            if self.cancel_event.is_set():
                return "abort"
            fut: asyncio.Future[Literal["resume", "abort"]] = loop.create_future()
            with self._lock:
                self._pending_hold_future = fut
            self._on_hold_ui(reason)
            try:
                return await fut
            finally:
                with self._lock:
                    if self._pending_hold_future is fut:
                        self._pending_hold_future = None

        callbacks = SolverCallbacks(
            on_log=self._on_log,
            on_status=self._on_status,
            on_exporter_hold=_on_exporter_hold,
            cancel_event=self.cancel_event,
        )

        try:
            task = loop.create_task(self._coro_factory(callbacks))
            with self._lock:
                self._task = task
            result = loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            error = exc
        finally:
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
            except Exception:
                pass
            with self._lock:
                self._task = None
                self._pending_hold_future = None
                self._loop = None
            loop.close()
            self._on_finished(result, error)
