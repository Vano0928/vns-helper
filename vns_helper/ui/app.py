"""Root CustomTkinter desktop application coordinating Lecture Exporter and Settings."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import tkinter as tk
from typing import Any

import customtkinter as ctk

from vns_helper.browser.cdp import inspect_cdp_course_tabs
from vns_helper.config import (
    DEFAULT_ENV_EXAMPLE_PATH,
    DEFAULT_ENV_PATH,
    PROJECT_DIR,
    load_env_settings,
)
from vns_helper.exporter.models import ExportResult
from vns_helper.exporter.pipeline import (
    export_selected_course,
    resolve_course_download_dir,
    scan_and_classify_course,
)
from vns_helper.models import TabInfo
from vns_helper.ui.components import HeaderBar
from vns_helper.ui.tabs import LectureExporterTab, SettingsTab
from vns_helper.ui.theme import COLORS, AppFonts
from vns_helper.ui.worker import AsyncExporterWorker


def _open_directory_in_explorer(target_dir: Path) -> None:
    """Open a local directory in the native OS file manager."""
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(target_dir))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target_dir)])
    else:
        subprocess.Popen(["xdg-open", str(target_dir)])


class VNSHelperApp(ctk.CTk):
    """Native CustomTkinter desktop GUI for VNS Helper — Lecture Exporter."""

    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("VNS Helper — Lecture Exporter")
        self.configure(fg_color=COLORS["bg_app"])
        self.geometry("1220x820")
        self.minsize(980, 640)

        self._closing = False
        self._close_requested = False
        self._exporter_worker: AsyncExporterWorker | None = None
        self._exporter_running = False
        self._exporter_held_active = False
        self._exporter_task_kind: str = ""

        self._cdp_check_in_flight = False
        self._active_tab = "Lecture Exporter"

        self.fonts = AppFonts.create()
        initial_cfg = load_env_settings(DEFAULT_ENV_PATH, DEFAULT_ENV_EXAMPLE_PATH)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)

        self.header = HeaderBar(
            self,
            self.fonts,
            on_tab_change=self._switch_tab,
            on_open_settings=lambda: self._switch_tab("Settings"),
            on_refresh_cdp=lambda: self._trigger_cdp_check(log_result=True),
        )
        self.header.grid(row=0, column=0, sticky="ew")

        self._page_host = ctk.CTkFrame(
            self, fg_color=COLORS["bg_app"], corner_radius=0, border_width=0
        )
        self._page_host.grid(row=1, column=0, sticky="nsew")
        self._page_host.grid_columnconfigure(0, weight=1)
        self._page_host.grid_rowconfigure(0, weight=1)

        self._exporter_page = ctk.CTkFrame(
            self._page_host, fg_color=COLORS["bg_app"], corner_radius=0
        )
        self._settings_page = ctk.CTkFrame(
            self._page_host, fg_color=COLORS["bg_app"], corner_radius=0
        )

        self.exporter_tab = LectureExporterTab(
            self._exporter_page,
            self.fonts,
            initial_cfg,
            on_scan_tabs=lambda: self._trigger_cdp_check(log_result=True),
            on_scan_classify=self._start_course_scan,
            on_export_selected=self._start_course_export,
            on_resume_hold=self._resume_exporter_hold,
            on_stop=self._stop_exporter_task,
            on_open_folder=self._open_exporter_folder,
            on_open_settings=lambda: self._switch_tab("Settings"),
        )
        self.settings_tab = SettingsTab(
            self._settings_page,
            self.fonts,
            initial_cfg,
            on_test_cdp=lambda: self._trigger_cdp_check(log_result=False),
            on_settings_changed=self._sync_ui_from_settings,
            on_log=self._broadcast_settings_log,
        )

        self._exporter_page.grid(row=0, column=0, sticky="nsew")
        self._settings_page.grid(row=0, column=0, sticky="nsew")
        self._settings_page.grid_remove()

        self._sync_ui_from_settings()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Trigger non-blocking Chrome CDP check shortly after launch.
        self.after(300, lambda: self._trigger_cdp_check(log_result=False))
        # Lightweight poll so SIGINT (Ctrl+C) closes the GUI cleanly on the main thread.
        self.after(150, self._poll_close_request)

    def _switch_tab(self, tab_name: str) -> None:
        """Switch the active workspace view from the header segmented control."""
        target = "Settings" if tab_name == "Settings" else "Lecture Exporter"
        self._active_tab = target
        self.header.set_active_tab(target)
        if target == "Settings":
            self._exporter_page.grid_remove()
            self._settings_page.grid()
        else:
            self._settings_page.grid_remove()
            self._exporter_page.grid()
            self.after_idle(self.exporter_tab.splitter.relayout)

    # ------------------------------------------------------------------
    # Thread-Safe Main-Thread Dispatch & Worker Guard
    # ------------------------------------------------------------------

    def _safe_ui(self, callback: Callable[[], None]) -> None:
        """Schedule a callable onto the CustomTkinter main thread safely."""
        if self._closing:
            return

        def _guarded() -> None:
            if self._closing:
                return
            try:
                callback()
            except tk.TclError:
                pass

        try:
            self.after(0, _guarded)
        except (tk.TclError, RuntimeError):
            pass

    def _broadcast_settings_log(self, level: str, message: str) -> None:
        self.exporter_tab.log_panel.append(level, message)

    def _is_worker_busy(self) -> tuple[bool, str]:
        if self._exporter_running or (
            self._exporter_worker is not None and self._exporter_worker.is_alive()
        ):
            return True, f"Lecture Exporter ({self._exporter_task_kind or 'task'})"
        return False, ""

    # ------------------------------------------------------------------
    # Reactive UI Synchronization
    # ------------------------------------------------------------------

    def _sync_ui_from_settings(self) -> None:
        has_key = self.settings_tab.has_api_key()
        self.header.set_model(
            self.settings_tab.get_model_name(),
            reasoning_enabled=self.settings_tab.is_reasoning_enabled(),
        )
        self.exporter_tab.set_api_key_warning_visible(not has_key)

        cfg, err = self.settings_tab.build_config()
        if err is None and cfg is not None:
            self.exporter_tab.apply_settings_defaults(cfg)

        self._refresh_controls()

    def _refresh_controls(self) -> None:
        has_key = self.settings_tab.has_api_key()
        self.exporter_tab.update_control_states(
            has_api_key=has_key,
            running=self._exporter_running,
            held_active=self._exporter_held_active,
        )

    # ------------------------------------------------------------------
    # Non-Blocking Chrome CDP Connection & Course Tab Probes
    # ------------------------------------------------------------------

    def _trigger_cdp_check(self, *, log_result: bool = False) -> None:
        if self._closing or self._cdp_check_in_flight:
            return
        self._cdp_check_in_flight = True
        cdp_url = self.settings_tab.get_cdp_url()

        self.header.set_cdp_checking()
        self.settings_tab.set_cdp_checking()
        self.exporter_tab.set_scanning_tabs_state(True)

        def _probe_worker() -> None:
            try:
                connected, course_tabs, detail = asyncio.run(
                    inspect_cdp_course_tabs(cdp_url)
                )
            except Exception as exc:
                connected, course_tabs, detail = False, [], f"Disconnected ({exc})"

            self._safe_ui(
                lambda: self._on_cdp_check_done(
                    connected, course_tabs, detail, log_result=log_result
                )
            )

        threading.Thread(
            target=_probe_worker, name="vns-cdp-probe", daemon=True
        ).start()

    def _on_cdp_check_done(
        self,
        connected: bool,
        course_tabs: list[TabInfo],
        detail: str,
        *,
        log_result: bool = False,
    ) -> None:
        self._cdp_check_in_flight = False
        self.header.set_cdp_status(connected, len(course_tabs))
        self.settings_tab.set_cdp_result(connected, detail)
        self.exporter_tab.set_scanning_tabs_state(False)
        self.exporter_tab.set_course_tabs(course_tabs if connected else [])
        if log_result:
            if connected:
                self.exporter_tab.log_panel.append("info", f"[INFO] {detail}.")
            else:
                self.exporter_tab.log_panel.append(
                    "warn", f"[WARN] Chrome CDP check: {detail}"
                )

    # ------------------------------------------------------------------
    # Lecture Exporter Lifecycle Controls
    # ------------------------------------------------------------------

    def _start_course_scan(self) -> None:
        busy, active_name = self._is_worker_busy()
        if busy:
            self.exporter_tab.log_panel.append(
                "warn",
                f"[WARN] Cannot scan course while {active_name} is running. "
                "Wait for it to finish or click Stop first.",
            )
            self.exporter_tab.set_status_text(
                f"Busy — {active_name} active", running=False
            )
            return

        cfg, err = self.settings_tab.build_config()
        if err or cfg is None:
            self.exporter_tab.log_panel.append(
                "error", f"[ERROR] Invalid settings: {err}"
            )
            self._switch_tab("Settings")
            self.settings_tab.set_feedback(f"Validation error: {err}", is_error=True)
            return

        if not cfg.api_key:
            self.exporter_tab.log_panel.append(
                "error", "[ERROR] GEMINI_API_KEY is empty. Configure it in Settings."
            )
            self._switch_tab("Settings")
            return

        course_url = self.exporter_tab.get_selected_course_url()
        self._exporter_running = True
        self._exporter_held_active = False
        self._exporter_task_kind = "Scan & Classify"
        self.exporter_tab.log_panel.notify_run_started()
        self._refresh_controls()
        self.exporter_tab.set_status_text(
            "Scanning & classifying course...", running=True
        )
        self.exporter_tab.log_panel.append(
            "session",
            f"\n[SCAN] Starting Course Scan & Classify | Target: {course_url or 'Active Tab'} | "
            f"Model: {cfg.model_name}",
        )

        self._exporter_worker = AsyncExporterWorker(
            coro_factory=lambda cbs: scan_and_classify_course(
                cfg,
                course_url=course_url,
                callbacks=cbs,
            ),
            on_log=lambda lvl, msg: self._safe_ui(
                lambda: self.exporter_tab.log_panel.append(lvl, msg)
            ),
            on_status=lambda text: self._safe_ui(
                lambda: self.exporter_tab.set_status_text(
                    text, running=self._exporter_running
                )
            ),
            on_hold_ui=lambda reason: self._safe_ui(
                lambda: self._enter_exporter_hold_state(reason)
            ),
            on_finished=lambda res, exc: self._safe_ui(
                lambda: self._on_course_scan_finished(res, exc)
            ),
            thread_name="vns-exporter-scan",
        )
        self._exporter_worker.start()

    def _on_course_scan_finished(self, result: Any, error: Exception | None) -> None:
        aborted = (
            self._exporter_worker is not None
            and self._exporter_worker.cancel_event.is_set()
        )
        self._exporter_running = False
        self._exporter_held_active = False
        self._exporter_worker = None
        self._exporter_task_kind = ""

        if error is not None:
            self.exporter_tab.log_panel.append("error", f"[ERROR] Scan failed: {error}")
            self.exporter_tab.set_status_text("Scan failed — see log", running=False)
        elif aborted or result is None:
            self.exporter_tab.set_status_text("Aborted", running=False)
        else:
            outline, review_items, topic_sections, existing_manifest = result
            cfg, _ = self.settings_tab.build_config()
            if cfg is not None:
                self.exporter_tab.set_last_course_dir(
                    resolve_course_download_dir(cfg, outline.course_title)
                )
            self.exporter_tab.set_scan_results(
                outline,
                review_items,
                topic_sections,
                existing_manifest=existing_manifest,
            )
            self.exporter_tab.set_status_text(
                f"Ready for review ({len(review_items)} items)", running=False
            )

        self._refresh_controls()

    def _start_course_export(self) -> None:
        busy, active_name = self._is_worker_busy()
        if busy:
            self.exporter_tab.log_panel.append(
                "warn",
                f"[WARN] Cannot start export while {active_name} is running. "
                "Wait for it to finish or click Stop first.",
            )
            self.exporter_tab.set_status_text(
                f"Busy — {active_name} active", running=False
            )
            return

        outline = self.exporter_tab.get_outline()
        if outline is None:
            self.exporter_tab.log_panel.append(
                "warn", "[WARN] Scan a VNS course first using 'Scan & Classify'."
            )
            return

        cfg, err = self.settings_tab.build_config()
        if err or cfg is None:
            self.exporter_tab.log_panel.append(
                "error", f"[ERROR] Invalid settings: {err}"
            )
            self._switch_tab("Settings")
            self.settings_tab.set_feedback(f"Validation error: {err}", is_error=True)
            return

        selected_items = self.exporter_tab.get_selected_items()
        include_outline = self.exporter_tab.is_include_topic_outline()
        download_only = self.exporter_tab.is_download_only()
        delete_after = self.exporter_tab.is_delete_after_upload()
        notebook_title = self.exporter_tab.get_notebook_title() or outline.course_title
        existing_url = self.exporter_tab.get_existing_notebook_url() or None
        prompt_text = (
            None if download_only else self.exporter_tab.get_resolved_starter_prompt()
        )
        topic_sections = self.exporter_tab.get_lecture_topic_sections()

        if not selected_items and not include_outline:
            self.exporter_tab.log_panel.append(
                "warn",
                "[WARN] Select at least one resource (or enable Topic Questions .md) before exporting.",
            )
            return

        self._exporter_running = True
        self._exporter_held_active = False
        self._exporter_task_kind = "Download" if download_only else "NotebookLM Export"
        self.exporter_tab.log_panel.notify_run_started()
        self._refresh_controls()
        self.exporter_tab.set_status_text(
            (
                "Downloading selected files..."
                if download_only
                else "Exporting to NotebookLM..."
            ),
            running=True,
        )
        self.exporter_tab.log_panel.append(
            "session",
            f"\n[EXPORT] Starting {self._exporter_task_kind} | Course: {outline.course_title!r} | "
            f"Selected: {len(selected_items)} | Title: {notebook_title!r}",
        )

        self._exporter_worker = AsyncExporterWorker(
            coro_factory=lambda cbs: export_selected_course(
                cfg,
                outline=outline,
                selected_items=selected_items,
                lecture_topic_sections=topic_sections,
                notebook_title=notebook_title,
                existing_notebook_url=existing_url,
                include_topic_outline=include_outline,
                download_only=download_only,
                delete_after_upload=delete_after,
                prompt_text=prompt_text,
                callbacks=cbs,
            ),
            on_log=lambda lvl, msg: self._safe_ui(
                lambda: self.exporter_tab.log_panel.append(lvl, msg)
            ),
            on_status=lambda text: self._safe_ui(
                lambda: self.exporter_tab.set_status_text(
                    text, running=self._exporter_running
                )
            ),
            on_hold_ui=lambda reason: self._safe_ui(
                lambda: self._enter_exporter_hold_state(reason)
            ),
            on_finished=lambda res, exc: self._safe_ui(
                lambda: self._on_course_export_finished(res, exc)
            ),
            thread_name="vns-exporter-upload",
        )
        self._exporter_worker.start()

    def _enter_exporter_hold_state(self, _reason: str) -> None:
        if not self._exporter_running:
            return
        self._exporter_held_active = True
        self.exporter_tab.set_status_text(
            "[HOLD] Action required in Chrome — click 'Resume' or 'Stop'",
            running=True,
        )
        self._refresh_controls()

    def _resume_exporter_hold(self) -> None:
        if (
            not self._exporter_running
            or self._exporter_worker is None
            or not self._exporter_held_active
        ):
            return
        self._exporter_held_active = False
        self._refresh_controls()
        self.exporter_tab.set_status_text("Resuming export...", running=True)
        self._exporter_worker.signal_resume_hold()

    def _stop_exporter_task(self) -> None:
        if not self._exporter_running or self._exporter_worker is None:
            return
        self.exporter_tab.set_status_text("Stopping export...", running=True)
        self.exporter_tab.log_panel.append(
            "warn", "[INFO] Stop requested — cancelling active exporter task..."
        )
        self._exporter_held_active = False
        self._refresh_controls()
        self._exporter_worker.abort()

    def _on_course_export_finished(self, result: Any, error: Exception | None) -> None:
        aborted = (
            self._exporter_worker is not None
            and self._exporter_worker.cancel_event.is_set()
        )
        self._exporter_running = False
        self._exporter_held_active = False
        self._exporter_worker = None
        self._exporter_task_kind = ""

        if isinstance(result, ExportResult):
            self.exporter_tab.set_last_course_dir(result.download_dir)

        if error is not None:
            self.exporter_tab.log_panel.append(
                "error", f"[ERROR] Export failed: {error}"
            )
            self.exporter_tab.set_status_text("Error — see log", running=False)
        elif aborted or (
            isinstance(result, ExportResult) and result.status == "aborted"
        ):
            self.exporter_tab.set_status_text("Aborted", running=False)
        elif isinstance(result, ExportResult) and result.status == "downloaded":
            self.exporter_tab.set_status_text(
                f"Downloaded ({result.downloaded_count} files)", running=False
            )
        elif isinstance(result, ExportResult) and result.status == "completed":
            self.exporter_tab.set_status_text(
                f"Completed ({result.uploaded_count} uploaded)", running=False
            )
        else:
            self.exporter_tab.set_status_text("Finished", running=False)

        self._refresh_controls()

    def _open_exporter_folder(self) -> None:
        target = self.exporter_tab.get_last_course_dir()
        if target is None:
            cfg, _ = self.settings_tab.build_config()
            base_raw = cfg.exporter_download_dir if cfg is not None else "./downloads"
            base = Path(base_raw)
            target = base if base.is_absolute() else (PROJECT_DIR / base).resolve()
        try:
            _open_directory_in_explorer(target)
        except OSError as exc:
            self.exporter_tab.log_panel.append(
                "error", f"[ERROR] Could not open folder {target}: {exc}"
            )

    # ------------------------------------------------------------------
    # Window Teardown
    # ------------------------------------------------------------------

    def request_close(self) -> None:
        """Signal-safe request to close the application on the next Tk poll."""
        self._close_requested = True

    def _poll_close_request(self) -> None:
        if self._closing:
            return
        if self._close_requested:
            self._on_close()
            return
        try:
            self.after(150, self._poll_close_request)
        except tk.TclError:
            pass

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._exporter_worker is not None and self._exporter_worker.is_alive():
            self._exporter_worker.abort()
        try:
            for after_id in self.tk.splitlist(self.tk.call("after", "info")):
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
        except tk.TclError:
            pass
        try:
            self.quit()
        except tk.TclError:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass


def launch_gui() -> None:
    """Create and run the CustomTkinter desktop GUI event loop."""
    app: VNSHelperApp | None = None
    previous_sigint_handler: Any = None
    sigint_installed = False

    def _handle_sigint(_signum: int, _frame: Any) -> None:
        if app is not None:
            app.request_close()
        else:
            raise KeyboardInterrupt

    if threading.current_thread() is threading.main_thread():
        previous_sigint_handler = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, _handle_sigint)
        sigint_installed = True

    try:
        app = VNSHelperApp()
        app.mainloop()
    except KeyboardInterrupt:
        if app is not None:
            app._on_close()
    finally:
        if sigint_installed:
            signal.signal(signal.SIGINT, previous_sigint_handler)
