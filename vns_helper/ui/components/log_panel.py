"""Collapsible Live Execution Log drawer with structured monospace highlighting."""

from __future__ import annotations

from collections.abc import Callable
import re
import tkinter as tk

import customtkinter as ctk

from vns_helper.ui.components.scrolling import bind_scrollable_textbox
from vns_helper.ui.theme import (
    COLORS,
    LOG_TAG_COLORS,
    RADIUS_CARD,
    RADIUS_CONTROL,
    RADIUS_PILL,
    AppFonts,
    style_button,
)

_PREFIX_RE = re.compile(
    r"^(\s*)(\[(SCAN|CLASSIFY|EXPORT|DOWNLOAD|UPLOAD|CONVERT|DONE|INFO|SKIP|WARN|ERROR|HOLD)\])(.*)$"
)
_SUCCESS_PHRASES = ("done —", "done:", "completed", "lecture export summary", "sent to notebooklm")


class LiveLogPanel(ctk.CTkFrame):
    """Collapsible monospace console drawer with live preview, badge count, and Copy/Clear."""

    def __init__(
        self,
        master: ctk.CTkBaseClass | tk.Misc,
        fonts: AppFonts,
        *,
        on_toggle: Callable[[bool], None] | None = None,
        initially_expanded: bool = False,
    ) -> None:
        super().__init__(
            master,
            fg_color=COLORS["bg_card"],
            corner_radius=RADIUS_CARD,
            border_width=1,
            border_color=COLORS["border"],
        )
        self.fonts = fonts
        self._on_toggle = on_toggle
        self._expanded = bool(initially_expanded)
        self._line_count = 0
        self._user_collapsed_during_run = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)

        # Row 0: Always-visible compact header bar (~34px)
        self.header_frame = ctk.CTkFrame(
            self,
            fg_color="transparent",
            corner_radius=0,
        )
        self.header_frame.grid(row=0, column=0, sticky="ew", padx=12, pady=4)
        self.header_frame.grid_columnconfigure(2, weight=1)

        # Clickable left toggle area (chevron + title + count badge)
        self._toggle_lbl = ctk.CTkLabel(
            self.header_frame,
            text=self._toggle_title_text(),
            font=fonts.small_bold,
            text_color=COLORS["text_primary"],
            cursor="hand2",
        )
        self._toggle_lbl.grid(row=0, column=0, sticky="w", padx=(0, 8))

        self.count_badge = ctk.CTkLabel(
            self.header_frame,
            text="0",
            font=fonts.mono_tiny,
            fg_color=COLORS["bg_input"],
            text_color=COLORS["text_secondary"],
            corner_radius=RADIUS_PILL,
            padx=7,
            pady=1,
            cursor="hand2",
        )
        self.count_badge.grid(row=0, column=1, sticky="w", padx=(0, 10))

        self.preview_label = ctk.CTkLabel(
            self.header_frame,
            text="No log messages yet",
            font=fonts.mono_tiny,
            text_color=COLORS["text_muted"],
            anchor="w",
            cursor="hand2",
        )
        self.preview_label.grid(row=0, column=2, sticky="ew", padx=(0, 10))

        self.feedback_label = ctk.CTkLabel(
            self.header_frame,
            text="",
            font=fonts.tiny,
            text_color=COLORS["success_fg"],
        )
        self.feedback_label.grid(row=0, column=3, padx=(0, 8))

        self.actions_frame = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        self.actions_frame.grid(row=0, column=4, sticky="e")

        self.copy_btn = ctk.CTkButton(
            self.actions_frame,
            text="Copy",
            font=fonts.tiny,
            height=24,
            width=54,
            corner_radius=RADIUS_CONTROL,
            command=self.copy_logs,
        )
        style_button(self.copy_btn, "ghost", enabled=True)
        self.copy_btn.pack(side="left", padx=(0, 6))

        self.clear_btn = ctk.CTkButton(
            self.actions_frame,
            text="Clear",
            font=fonts.tiny,
            height=24,
            width=54,
            corner_radius=RADIUS_CONTROL,
            command=self.clear,
        )
        style_button(self.clear_btn, "ghost", enabled=True)
        self.clear_btn.pack(side="left")

        for clickable in (
            self.header_frame,
            self._toggle_lbl,
            self.count_badge,
            self.preview_label,
        ):
            clickable.bind("<Button-1>", lambda _e: self.toggle(user_initiated=True))

        # Row 1: Monospace console body (shown only when expanded)
        self.body_frame = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        self.body_frame.grid_columnconfigure(0, weight=1)
        self.body_frame.grid_rowconfigure(0, weight=1)

        self.textbox = ctk.CTkTextbox(
            self.body_frame,
            font=fonts.mono_small,
            fg_color=COLORS["bg_console"],
            text_color=COLORS["text_log"],
            corner_radius=RADIUS_CONTROL,
            border_width=1,
            border_color=COLORS["border_subtle"],
            height=60,
            wrap="word",
            state="disabled",
        )
        self.textbox.grid(row=0, column=0, sticky="nsew", padx=12, pady=(2, 10))
        bind_scrollable_textbox(self.body_frame, self.textbox)

        # CTkTextbox.tag_config supports color keys only (never pass `font`).
        for tag_name, tag_opts in LOG_TAG_COLORS.items():
            self.textbox.tag_config(tag_name, **tag_opts)

        self._apply_expanded_widgets()

    def _toggle_title_text(self) -> str:
        chevron = "▾" if self._expanded else "▸"
        return f"{chevron}  Live Execution Log"

    def _apply_expanded_widgets(self) -> None:
        self._toggle_lbl.configure(text=self._toggle_title_text())
        if self._expanded:
            self.body_frame.grid(row=1, column=0, sticky="nsew")
            self.actions_frame.grid()
            self.preview_label.grid_remove()
        else:
            self.body_frame.grid_remove()
            self.actions_frame.grid_remove()
            self.preview_label.grid()

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def notify_run_started(self) -> None:
        """Reset per-run manual collapse override when a new scan or export starts."""
        self._user_collapsed_during_run = False

    def toggle(self, *, user_initiated: bool = True) -> None:
        """Toggle expanded/collapsed state of the log drawer."""
        self.set_expanded(not self._expanded, user_initiated=user_initiated)

    def set_expanded(self, expanded: bool, *, user_initiated: bool = False) -> None:
        """Set drawer expanded state and notify the parent splitter."""
        target = bool(expanded)
        if user_initiated and not target:
            self._user_collapsed_during_run = True
        elif target:
            self._user_collapsed_during_run = False

        if self._expanded == target:
            return
        self._expanded = target
        self._apply_expanded_widgets()
        if self._on_toggle is not None:
            self._on_toggle(self._expanded)

    def get_collapsed_height(self) -> int:
        """Return dynamic DPI-aware height for the slim collapsed bar."""
        try:
            self.header_frame.update_idletasks()
            req = self.header_frame.winfo_reqheight()
            return max(34, req + 12)
        except tk.TclError:
            return 36

    def get_min_expanded_height(self) -> int:
        """Return dynamic DPI-aware minimum height when expanded."""
        return self.get_collapsed_height() + 88

    def append(self, level: str, message: str) -> None:
        """Append a structured, color-highlighted log message and update preview/badge."""
        raw_text = message if message.endswith("\n") else f"{message}\n"
        lines = raw_text.splitlines(keepends=True)

        self.textbox.configure(state="normal")
        last_non_empty = ""
        last_level = level

        for line in lines:
            stripped = line.strip()
            if stripped:
                self._line_count += 1
                last_non_empty = stripped
            self._insert_highlighted_line(level, line)

        self.textbox.see("end")
        self.textbox.configure(state="disabled")

        self.count_badge.configure(text=str(self._line_count))
        if last_non_empty:
            short = (
                last_non_empty
                if len(last_non_empty) <= 115
                else last_non_empty[:112] + "..."
            )
            preview_color = COLORS["text_secondary"]
            lower_line = last_non_empty.lower()
            if last_level == "error" or "[error]" in lower_line:
                preview_color = COLORS["danger_fg"]
            elif last_level in ("warn", "hold") or "[warn]" in lower_line or "[hold]" in lower_line:
                preview_color = COLORS["warning_fg"]
            elif last_level == "success" or "[done]" in lower_line or "done —" in lower_line:
                preview_color = COLORS["success_fg"]
            self.preview_label.configure(text=short, text_color=preview_color)

        # Optionally auto-expand on critical error/hold unless user explicitly collapsed this run.
        if (
            not self._expanded
            and not self._user_collapsed_during_run
            and (level in ("error", "hold") or "[ERROR]" in raw_text or "[HOLD]" in raw_text)
        ):
            self.set_expanded(True, user_initiated=False)

    def _insert_highlighted_line(self, level: str, line: str) -> None:
        stripped = line.strip()
        lower = stripped.lower()

        # Decorative dividers or blank lines stay muted
        if not stripped or set(stripped) <= {"=", "-", "─"}:
            self.textbox.insert("end", line, "meta")
            return

        if line.endswith("\r\n"):
            content_line, line_ending = line[:-2], "\r\n"
        elif line.endswith("\n"):
            content_line, line_ending = line[:-1], "\n"
        else:
            content_line, line_ending = line, ""

        match = _PREFIX_RE.match(content_line)
        if match:
            leading, prefix, kind, rest = match.groups()
            if leading:
                self.textbox.insert("end", leading, "default")
            prefix_tag = f"prefix_{kind.lower()}"
            if prefix_tag not in LOG_TAG_COLORS:
                prefix_tag = "info"
            self.textbox.insert("end", prefix, prefix_tag)

            rest_tag = "default"
            if kind == "ERROR" or level == "error":
                rest_tag = "error"
            elif kind == "WARN" or level == "warn":
                rest_tag = "warn"
            elif kind == "HOLD" or level == "hold":
                rest_tag = "hold"
            elif kind == "DONE" or level == "success" or any(p in rest.lower() for p in _SUCCESS_PHRASES):
                rest_tag = "success"
            elif kind in ("INFO", "SKIP"):
                rest_tag = "meta" if kind == "SKIP" else "default"

            self._insert_with_pipe_metadata(rest + line_ending, rest_tag)
            return

        # Non-prefixed line fallback
        if level == "error":
            tag = "error"
        elif level == "warn":
            tag = "warn"
        elif level == "hold":
            tag = "hold"
        elif level == "success" or any(p in lower for p in _SUCCESS_PHRASES):
            tag = "success"
        elif level in LOG_TAG_COLORS:
            tag = level
        else:
            tag = "default"
        self.textbox.insert("end", line, tag)

    def _insert_with_pipe_metadata(self, text: str, body_tag: str) -> None:
        if " | " not in text or body_tag in ("error", "warn", "hold"):
            self.textbox.insert("end", text, body_tag)
            return
        parts = text.split(" | ")
        for idx, part in enumerate(parts):
            if idx == 0:
                self.textbox.insert("end", part, body_tag)
            else:
                self.textbox.insert("end", " | ", "meta")
                self.textbox.insert("end", part, "meta")

    def clear(self) -> None:
        """Clear all console text and reset badge/preview."""
        self.textbox.configure(state="normal")
        self.textbox.delete("1.0", "end")
        self.textbox.configure(state="disabled")
        self._line_count = 0
        self.count_badge.configure(text="0")
        self.preview_label.configure(
            text="Log cleared",
            text_color=COLORS["text_muted"],
        )
        self._flash_feedback("Cleared")

    def copy_logs(self) -> None:
        """Copy the entire console text buffer to the system clipboard."""
        content = self.textbox.get("1.0", "end-1c")
        root = self.winfo_toplevel()
        root.clipboard_clear()
        root.clipboard_append(content)
        root.update()
        self._flash_feedback("Copied")

    def _flash_feedback(self, text: str) -> None:
        self.feedback_label.configure(text=text)
        self.after(1800, lambda: self.feedback_label.configure(text=""))
