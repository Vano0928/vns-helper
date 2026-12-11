"""Centralized cool-slate dark design tokens, typography, badges, and widget helpers."""

from __future__ import annotations

from dataclasses import dataclass
import sys
import tkinter as tk
from tkinter import font as tkfont
from typing import Any

import customtkinter as ctk

# Single cohesive cool-slate dark palette (Linear / GitHub Dark / VS Code inspired)
COLORS: dict[str, str] = {
    # Surfaces
    "bg_app": "#0F1117",
    "bg_header": "#12161D",
    "bg_footer": "#12161D",
    "bg_card": "#161B22",
    "bg_subcard": "#12161D",
    "bg_console": "#0D1117",
    "bg_input": "#1F2630",
    "bg_hover": "#28313E",
    # Table rows
    "row_bg": "#161B22",
    "row_alt": "#181E27",
    "row_hover": "#1C222B",
    "row_selected": "#192334",
    "row_selected_hover": "#1F2B3F",
    "row_divider": "#212733",
    # Borders
    "border": "#2A323F",
    "border_subtle": "#212733",
    "border_focus": "#3B82F6",
    # Text
    "text_primary": "#E6EDF3",
    "text_secondary": "#8B949E",
    "text_muted": "#56606D",
    "text_log": "#C9D1D9",
    # Primary accent (Blue)
    "accent": "#3B82F6",
    "accent_hover": "#2563EB",
    "accent_text": "#FFFFFF",
    "accent_badge_bg": "#16243D",
    "accent_badge_fg": "#60A5FA",
    # Success (Green)
    "success": "#16A34A",
    "success_hover": "#15803D",
    "success_text": "#FFFFFF",
    "success_bg": "#12281D",
    "success_fg": "#4ADE80",
    # Warning (Amber)
    "warning": "#B45309",
    "warning_hover": "#92400E",
    "warning_text": "#FFFFFF",
    "warning_bg": "#2A1F10",
    "warning_fg": "#FBBF24",
    # Danger (Red)
    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "danger_text": "#FFFFFF",
    "danger_bg": "#2B1417",
    "danger_fg": "#F87171",
    # Disabled controls (strict WCAG-safe flat muted surface)
    "disabled_bg": "#1D232C",
    "disabled_border": "#2A323F",
    "disabled_fg": "#56606D",
    # Secondary / Ghost buttons
    "secondary_bg": "#1F2630",
    "secondary_hover": "#28313E",
    "secondary_fg": "#E6EDF3",
    "ghost_hover": "#222A35",
    # Legacy aliases kept for any external callers
    "hold_btn": "#B45309",
    "hold_btn_hover": "#92400E",
    "neutral_btn": "#1F2630",
    "neutral_btn_hover": "#28313E",
}

RADIUS_CARD = 10
RADIUS_CONTROL = 6
RADIUS_PILL = 999

# Monospace log text tags (CTkTextbox.tag_config supports color keys only)
LOG_TAG_COLORS: dict[str, dict[str, str]] = {
    "default": {"foreground": "#C9D1D9"},
    "meta": {"foreground": "#8B949E"},
    "info": {"foreground": "#C9D1D9"},
    "session": {"foreground": "#93C5FD"},
    "step": {"foreground": "#38BDF8"},
    "action": {"foreground": "#7DD3FC"},
    "success": {"foreground": "#4ADE80"},
    "warn": {"foreground": "#FBBF24"},
    "safety": {"foreground": "#FCD34D"},
    "hold": {"foreground": "#FDE68A", "background": "#451A03"},
    "error": {"foreground": "#F87171"},
    # Structured prefix tags
    "prefix_scan": {"foreground": "#60A5FA"},
    "prefix_classify": {"foreground": "#A78BFA"},
    "prefix_export": {"foreground": "#38BDF8"},
    "prefix_download": {"foreground": "#38BDF8"},
    "prefix_upload": {"foreground": "#38BDF8"},
    "prefix_convert": {"foreground": "#38BDF8"},
    "prefix_done": {"foreground": "#4ADE80"},
    "prefix_info": {"foreground": "#8B949E"},
    "prefix_skip": {"foreground": "#8B949E"},
    "prefix_warn": {"foreground": "#FBBF24"},
    "prefix_error": {"foreground": "#F87171"},
    "prefix_hold": {"foreground": "#FDE68A", "background": "#451A03"},
}

# Quiz Solver session summary status badge styles: status_key -> (label, text_color, bg_color)
STATUS_BADGES: dict[str, tuple[str, str, str]] = {
    "submitted": ("Completed", "#4ADE80", "#12281D"),
    "ready_for_manual_submit": ("Manual Review", "#60A5FA", "#16243D"),
    "hold_unanswered": ("[HOLD]", "#FBBF24", "#2A1F10"),
    "error": ("Error", "#F87171", "#2B1417"),
    "skipped": ("Skipped", "#8B949E", "#1E242E"),
    "already_reviewed": ("Reviewed", "#5EEAD4", "#12292A"),
}

# Lecture Exporter review decision pill styles: key -> (label, text_color, bg_color)
EXPORTER_DECISION_BADGES: dict[str, tuple[str, str, str]] = {
    "keep": ("Keep", "#4ADE80", "#12281D"),
    "optional": ("Optional", "#FBBF24", "#2A1F10"),
    "duplicate": ("Duplicate", "#C4B5FD", "#231A38"),
    "skip": ("Skipped", "#8B949E", "#1E242E"),
}

# Lecture Exporter format badge styles: file_hint -> (label, text_color, bg_color)
FORMAT_BADGES: dict[str, tuple[str, str, str]] = {
    "pdf": ("PDF", "#FCA5A5", "#2B181C"),
    "pptx": ("PPTX", "#FDBA74", "#2B1E14"),
    "ppt": ("PPT", "#FDBA74", "#2B1E14"),
    "google_slides": ("SLIDES", "#FDBA74", "#2B1E14"),
    "docx": ("DOCX", "#93C5FD", "#162438"),
    "doc": ("DOC", "#93C5FD", "#162438"),
    "google_drive": ("DRIVE", "#93C5FD", "#162438"),
    "md": ("MD", "#5EEAD4", "#12292A"),
    "txt": ("TXT", "#5EEAD4", "#12292A"),
    "image": ("IMG", "#D8B4FE", "#241935"),
    "archive": ("ZIP", "#94A3B8", "#1E242E"),
    "code": ("CODE", "#94A3B8", "#1E242E"),
    "xlsx": ("XLSX", "#86EFAC", "#12281D"),
}

MODE_ALL_TABS = "All Open VNS Tabs"
MODE_URL_LIST = "URL List"
MODE_ACTIVE_TAB = "Active Tab"


def _resolve_ui_font_family() -> str:
    if sys.platform == "win32":
        return "Segoe UI"
    if sys.platform == "darwin":
        return "SF Pro Text"
    return "DejaVu Sans"


def _resolve_mono_font_family() -> str:
    try:
        available = set(tkfont.families())
    except tk.TclError:
        available = set()
    if sys.platform == "win32":
        for candidate in ("Cascadia Mono", "Consolas", "Courier New"):
            if candidate in available:
                return candidate
        return "Consolas"
    if sys.platform == "darwin":
        for candidate in ("SF Mono", "Menlo", "Monaco"):
            if candidate in available:
                return candidate
        return "Menlo"
    for candidate in ("JetBrains Mono", "DejaVu Sans Mono", "Liberation Mono"):
        if candidate in available:
            return candidate
    return "DejaVu Sans Mono"


@dataclass(frozen=True)
class AppFonts:
    """Shared CustomTkinter and native Tk font collection."""

    ui_family: str
    mono_family: str
    title: ctk.CTkFont
    section: ctk.CTkFont
    body: ctk.CTkFont
    body_bold: ctk.CTkFont
    small: ctk.CTkFont
    small_bold: ctk.CTkFont
    tiny: ctk.CTkFont
    mono: ctk.CTkFont
    mono_small: ctk.CTkFont
    mono_tiny: ctk.CTkFont
    # Native Tk fonts for high-performance flat table cells and exact text measurement
    tk_row_title: tkfont.Font
    tk_row_meta: tkfont.Font
    tk_row_badge: tkfont.Font
    tk_row_mono: tkfont.Font
    tk_header: tkfont.Font

    @classmethod
    def create(cls) -> AppFonts:
        """Instantiate standard UI and monospace fonts after root creation."""
        ui = _resolve_ui_font_family()
        mono = _resolve_mono_font_family()
        return cls(
            ui_family=ui,
            mono_family=mono,
            title=ctk.CTkFont(family=ui, size=15, weight="bold"),
            section=ctk.CTkFont(family=ui, size=13, weight="bold"),
            body=ctk.CTkFont(family=ui, size=12),
            body_bold=ctk.CTkFont(family=ui, size=12, weight="bold"),
            small=ctk.CTkFont(family=ui, size=11),
            small_bold=ctk.CTkFont(family=ui, size=11, weight="bold"),
            tiny=ctk.CTkFont(family=ui, size=10),
            mono=ctk.CTkFont(family=mono, size=12),
            mono_small=ctk.CTkFont(family=mono, size=11),
            mono_tiny=ctk.CTkFont(family=mono, size=10),
            tk_row_title=tkfont.Font(family=ui, size=10),
            tk_row_meta=tkfont.Font(family=ui, size=9),
            tk_row_badge=tkfont.Font(family=ui, size=8, weight="bold"),
            tk_row_mono=tkfont.Font(family=mono, size=8, weight="bold"),
            tk_header=tkfont.Font(family=ui, size=9, weight="bold"),
        )


def style_button(
    button: ctk.CTkButton,
    variant: str,
    *,
    enabled: bool = True,
) -> None:
    """Apply consistent enabled/disabled button styling with strict WCAG AA contrast."""
    if not enabled:
        button.configure(
            state="disabled",
            fg_color=COLORS["disabled_bg"],
            hover_color=COLORS["disabled_bg"],
            border_color=COLORS["disabled_border"],
            border_width=1,
            text_color=COLORS["disabled_fg"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="",
        )
        return

    if variant == "primary":
        button.configure(
            state="normal",
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            border_width=0,
            border_color=COLORS["accent"],
            text_color=COLORS["accent_text"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="hand2",
        )
    elif variant == "success":
        button.configure(
            state="normal",
            fg_color=COLORS["success"],
            hover_color=COLORS["success_hover"],
            border_width=0,
            border_color=COLORS["success"],
            text_color=COLORS["success_text"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="hand2",
        )
    elif variant == "warning":
        button.configure(
            state="normal",
            fg_color=COLORS["warning"],
            hover_color=COLORS["warning_hover"],
            border_width=0,
            border_color=COLORS["warning"],
            text_color=COLORS["warning_text"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="hand2",
        )
    elif variant == "danger":
        button.configure(
            state="normal",
            fg_color=COLORS["danger"],
            hover_color=COLORS["danger_hover"],
            border_width=0,
            border_color=COLORS["danger"],
            text_color=COLORS["danger_text"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="hand2",
        )
    elif variant == "ghost":
        button.configure(
            state="normal",
            fg_color="transparent",
            hover_color=COLORS["ghost_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="hand2",
        )
    elif variant == "subtle":
        button.configure(
            state="normal",
            fg_color="transparent",
            hover_color=COLORS["ghost_hover"],
            border_width=0,
            border_color=COLORS["bg_card"],
            text_color=COLORS["text_secondary"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="hand2",
        )
    else:  # "secondary"
        button.configure(
            state="normal",
            fg_color=COLORS["secondary_bg"],
            hover_color=COLORS["secondary_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["secondary_fg"],
            text_color_disabled=COLORS["disabled_fg"],
            cursor="hand2",
        )


def entry_kwargs(font: ctk.CTkFont, **extra: Any) -> dict[str, Any]:
    """Return consistent neutral cool-slate styling kwargs for CTkEntry."""
    opts: dict[str, Any] = {
        "font": font,
        "corner_radius": RADIUS_CONTROL,
        "border_width": 1,
        "border_color": COLORS["border"],
        "fg_color": COLORS["bg_input"],
        "text_color": COLORS["text_primary"],
        "placeholder_text_color": COLORS["text_muted"],
    }
    opts.update(extra)
    return opts


def combobox_kwargs(font: ctk.CTkFont, **extra: Any) -> dict[str, Any]:
    """Return consistent neutral dark input styling kwargs for CTkComboBox dropdowns."""
    opts: dict[str, Any] = {
        "font": font,
        "dropdown_font": font,
        "corner_radius": RADIUS_CONTROL,
        "border_width": 1,
        "border_color": COLORS["border"],
        "fg_color": COLORS["bg_input"],
        "button_color": COLORS["bg_input"],
        "button_hover_color": COLORS["bg_hover"],
        "dropdown_fg_color": COLORS["bg_card"],
        "dropdown_hover_color": COLORS["bg_hover"],
        "dropdown_text_color": COLORS["text_primary"],
        "text_color": COLORS["text_primary"],
        "text_color_disabled": COLORS["disabled_fg"],
    }
    opts.update(extra)
    return opts


def checkbox_kwargs(font: ctk.CTkFont, **extra: Any) -> dict[str, Any]:
    """Return consistent styling kwargs for CTkCheckBox."""
    opts: dict[str, Any] = {
        "font": font,
        "text_color": COLORS["text_primary"],
        "fg_color": COLORS["accent"],
        "hover_color": COLORS["accent_hover"],
        "border_color": COLORS["border"],
        "checkmark_color": COLORS["accent_text"],
        "corner_radius": 4,
        "border_width": 1,
        "checkbox_width": 16,
        "checkbox_height": 16,
    }
    opts.update(extra)
    return opts


def bind_focus_border(widget: ctk.CTkEntry | ctk.CTkComboBox) -> None:
    """Highlight an entry/combobox border in accent blue while focused."""
    inner = getattr(widget, "_entry", None)
    if inner is None:
        return

    def _on_in(_event: tk.Event) -> None:
        try:
            widget.configure(border_color=COLORS["border_focus"])
        except tk.TclError:
            pass

    def _on_out(_event: tk.Event) -> None:
        try:
            widget.configure(border_color=COLORS["border"])
        except tk.TclError:
            pass

    inner.bind("<FocusIn>", _on_in, add="+")
    inner.bind("<FocusOut>", _on_out, add="+")


def make_combobox_clickable(combo: ctk.CTkComboBox) -> None:
    """Allow clicking anywhere on a readonly CTkComboBox to open its dropdown."""
    try:
        combo.configure(cursor="hand2")
    except tk.TclError:
        pass
    inner = getattr(combo, "_entry", None)
    if inner is not None:
        try:
            inner.configure(cursor="hand2")
        except tk.TclError:
            pass

        def _open_menu(event: tk.Event) -> str:
            combo._clicked(event)  # noqa: SLF001
            return "break"

        inner.bind("<Button-1>", _open_menu, add="+")
