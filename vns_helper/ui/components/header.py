"""Unified compact top header bar with branding, centered tab switcher, and status pills."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk

import customtkinter as ctk

from vns_helper.ui.components.tooltip import HoverTooltip
from vns_helper.ui.theme import COLORS, RADIUS_CONTROL, RADIUS_PILL, AppFonts


class HeaderBar(ctk.CTkFrame):
    """Full-width compact header (~52px) with segmented tab switcher and clickable status pills."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        fonts: AppFonts,
        *,
        on_tab_change: Callable[[str], None] | None = None,
        on_open_settings: Callable[[], None] | None = None,
        on_refresh_cdp: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(
            master,
            fg_color=COLORS["bg_header"],
            corner_radius=0,
            border_width=0,
        )
        self._on_tab_change = on_tab_change
        self._on_open_settings = on_open_settings
        self._on_refresh_cdp = on_refresh_cdp

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=0)

        inner = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        inner.grid(row=0, column=0, sticky="ew", padx=16, pady=6)
        inner.grid_columnconfigure(0, weight=1, uniform="hdr_side")
        inner.grid_columnconfigure(1, weight=0)
        inner.grid_columnconfigure(2, weight=1, uniform="hdr_side")

        # Left: Branding
        left = ctk.CTkFrame(inner, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            left,
            text="VNS Helper",
            font=fonts.title,
            text_color=COLORS["text_primary"],
        ).pack(side="left")

        ctk.CTkLabel(
            left,
            text="·",
            font=fonts.body_bold,
            text_color=COLORS["text_muted"],
        ).pack(side="left", padx=6)

        ctk.CTkLabel(
            left,
            text="Lecture Exporter",
            font=fonts.small,
            text_color=COLORS["text_secondary"],
        ).pack(side="left", pady=(1, 0))

        # Center: Segmented Tab Switcher
        self.tab_switcher = ctk.CTkSegmentedButton(
            inner,
            values=["Lecture Exporter", "Settings"],
            font=fonts.small_bold,
            height=30,
            corner_radius=RADIUS_CONTROL,
            border_width=2,
            fg_color=COLORS["bg_input"],
            selected_color=COLORS["accent"],
            selected_hover_color=COLORS["accent_hover"],
            unselected_color=COLORS["bg_input"],
            unselected_hover_color=COLORS["bg_hover"],
            text_color=COLORS["text_primary"],
            command=self._handle_tab_click,
        )
        self.tab_switcher.set("Lecture Exporter")
        self.tab_switcher.grid(row=0, column=1, padx=12)
        for btn in getattr(self.tab_switcher, "_buttons_dict", {}).values():
            try:
                btn.configure(cursor="hand2")
            except (tk.TclError, ValueError):
                pass

        # Right: Clickable Model & CDP Status Pills
        pills = ctk.CTkFrame(inner, fg_color="transparent")
        pills.grid(row=0, column=2, sticky="e")

        self.model_pill = ctk.CTkButton(
            pills,
            text="Model: ...",
            font=fonts.mono_tiny,
            height=26,
            width=40,
            corner_radius=RADIUS_PILL,
            fg_color=COLORS["bg_input"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            cursor="hand2",
            command=self._handle_model_click,
        )
        self.model_pill.pack(side="left", padx=(0, 8))
        HoverTooltip(self.model_pill, "Click to configure Gemini model & reasoning in Settings")

        self.cdp_pill = ctk.CTkButton(
            pills,
            text="● CDP: Checking...",
            font=fonts.small_bold,
            height=26,
            width=40,
            corner_radius=RADIUS_PILL,
            fg_color=COLORS["warning_bg"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["warning_fg"],
            cursor="hand2",
            command=self._handle_cdp_click,
        )
        self.cdp_pill.pack(side="left")
        HoverTooltip(self.cdp_pill, "Click to refresh Chrome CDP connection and open course tabs")

        # Bottom 1px hairline divider
        ctk.CTkFrame(
            self,
            height=1,
            fg_color=COLORS["border"],
            corner_radius=0,
        ).grid(row=1, column=0, sticky="ew")

    def _handle_tab_click(self, value: str) -> None:
        if self._on_tab_change is not None:
            self._on_tab_change(value)

    def _handle_model_click(self) -> None:
        if self._on_open_settings is not None:
            self._on_open_settings()

    def _handle_cdp_click(self) -> None:
        if self._on_refresh_cdp is not None:
            self._on_refresh_cdp()

    def set_active_tab(self, tab_name: str) -> None:
        """Synchronize the segmented tab control selection programmatically."""
        if self.tab_switcher.get() != tab_name:
            self.tab_switcher.set(tab_name)

    def set_model(self, model_name: str, reasoning_enabled: bool = False) -> None:
        """Update the active Gemini model and reasoning status badge."""
        cleaned = model_name.strip() or "gemini-3.5-flash-lite"
        reasoning_tag = "Reasoning: ON" if reasoning_enabled else "Reasoning: OFF"
        self.model_pill.configure(text=f"Model: {cleaned} • {reasoning_tag}")

    def set_cdp_checking(self) -> None:
        """Indicate an in-progress Chrome CDP probe."""
        self.cdp_pill.configure(
            text="● CDP: Checking...",
            text_color=COLORS["warning_fg"],
            fg_color=COLORS["warning_bg"],
            hover_color="#3A2B16",
            border_color="#4A3518",
        )

    def set_cdp_status(self, connected: bool, tab_count: int) -> None:
        """Display Chrome CDP connection state and open VNS course tab count."""
        if connected:
            noun = "tab" if tab_count == 1 else "tabs"
            self.cdp_pill.configure(
                text=f"● CDP: Connected ({tab_count} {noun})",
                text_color=COLORS["success_fg"],
                fg_color=COLORS["success_bg"],
                hover_color="#193728",
                border_color="#1F4A33",
            )
        else:
            self.cdp_pill.configure(
                text="● CDP: Disconnected",
                text_color=COLORS["danger_fg"],
                fg_color=COLORS["danger_bg"],
                hover_color="#3C1C20",
                border_color="#4D2127",
            )
