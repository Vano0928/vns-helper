"""Top application header bar showing title and live status pills."""

from __future__ import annotations

import customtkinter as ctk

from vns_helper.ui.theme import COLORS, AppFonts


class HeaderBar(ctk.CTkFrame):
    """Header card with branding and live model and CDP status badges."""

    def __init__(self, master: ctk.CTkBaseClass, fonts: AppFonts) -> None:
        super().__init__(
            master,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
        )
        self.grid_columnconfigure(1, weight=1)

        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w", padx=16, pady=10)

        ctk.CTkLabel(
            left,
            text="VNS Helper",
            font=fonts.title,
            text_color=COLORS["text_primary"],
        ).pack(anchor="w")
        ctk.CTkLabel(
            left,
            text="Lecture Exporter  •  Playwright CDP + Google Gemini & NotebookLM",
            font=fonts.small,
            text_color=COLORS["text_muted"],
        ).pack(anchor="w")

        pills = ctk.CTkFrame(self, fg_color="transparent")
        pills.grid(row=0, column=1, sticky="e", padx=16, pady=10)

        self.model_pill = ctk.CTkLabel(
            pills,
            text="",
            font=fonts.mono_small,
            fg_color=COLORS["bg_subcard"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            padx=10,
            pady=5,
        )
        self.model_pill.pack(side="left", padx=(0, 8))

        self.cdp_pill = ctk.CTkLabel(
            pills,
            text="● CDP: Checking...",
            font=fonts.small,
            fg_color=COLORS["bg_subcard"],
            text_color=COLORS["text_muted"],
            corner_radius=8,
            padx=10,
            pady=5,
        )
        self.cdp_pill.pack(side="left")

    def set_model(self, model_name: str, reasoning_enabled: bool = False) -> None:
        """Update the active Gemini model and reasoning status badge."""
        cleaned = model_name.strip() or "gemini-3.5-flash-lite"
        reasoning_tag = "Reasoning: ON" if reasoning_enabled else "Reasoning: OFF"
        self.model_pill.configure(text=f"Model: {cleaned}  •  {reasoning_tag}")

    def set_cdp_checking(self) -> None:
        """Indicate an in-progress Chrome CDP probe."""
        self.cdp_pill.configure(
            text="● CDP: Checking...",
            text_color=COLORS["warning"],
            fg_color=COLORS["warning_bg"],
        )

    def set_cdp_status(self, connected: bool, tab_count: int) -> None:
        """Display Chrome CDP connection state and open VNS course tab count."""
        if connected:
            self.cdp_pill.configure(
                text=f"● CDP: Connected ({tab_count} course tab{'s' if tab_count != 1 else ''})",
                text_color=COLORS["success"],
                fg_color=COLORS["success_bg"],
            )
        else:
            self.cdp_pill.configure(
                text="● CDP: Disconnected",
                text_color=COLORS["danger"],
                fg_color=COLORS["danger_bg"],
            )
