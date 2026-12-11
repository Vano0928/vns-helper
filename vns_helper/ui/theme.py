"""Centralized visual design tokens, font presets, log tags, and status badges."""

from __future__ import annotations

from dataclasses import dataclass

import customtkinter as ctk

COLORS: dict[str, tuple[str, str]] = {
    "bg_card": ("#F1F5F9", "#1B2230"),
    "bg_subcard": ("#E2E8F0", "#131924"),
    "bg_console": ("#0F172A", "#0B111D"),
    "border": ("#CBD5E1", "#2B3648"),
    "text_primary": ("#0F172A", "#F1F5F9"),
    "text_muted": ("#475569", "#94A3B8"),
    "accent": ("#2563EB", "#3B82F6"),
    "accent_hover": ("#1D4ED8", "#2563EB"),
    "success": ("#15803D", "#22C55E"),
    "success_bg": ("#DCFCE7", "#123524"),
    "warning": ("#B45309", "#F59E0B"),
    "warning_bg": ("#FEF3C7", "#3B270C"),
    "danger": ("#B91C1C", "#EF4444"),
    "danger_hover": ("#991B1B", "#DC2626"),
    "danger_bg": ("#FEE2E2", "#3B1519"),
    "hold_btn": ("#D97706", "#F59E0B"),
    "hold_btn_hover": ("#B45309", "#D97706"),
    "neutral_btn": ("#475569", "#334155"),
    "neutral_btn_hover": ("#334155", "#475569"),
}

LOG_TAG_COLORS: dict[str, dict[str, str]] = {
    "default": {"foreground": "#E2E8F0"},
    "info": {"foreground": "#94A3B8"},
    "session": {"foreground": "#93C5FD"},
    "step": {"foreground": "#38BDF8"},
    "action": {"foreground": "#A5F3FC"},
    "success": {"foreground": "#4ADE80"},
    "warn": {"foreground": "#FBBF24"},
    "safety": {"foreground": "#FCD34D"},
    "hold": {"foreground": "#FDE68A", "background": "#7C2D12"},
    "error": {"foreground": "#F87171"},
}

# status_key -> (display_label, text_color, bg_color)
STATUS_BADGES: dict[str, tuple[str, tuple[str, str], tuple[str, str]]] = {
    "submitted": ("Completed", ("#15803D", "#4ADE80"), ("#DCFCE7", "#123524")),
    "ready_for_manual_submit": ("Manual Review", ("#1D4ED8", "#60A5FA"), ("#DBEAFE", "#172554")),
    "hold_unanswered": ("[HOLD]", ("#B45309", "#FBBF24"), ("#FEF3C7", "#451A03")),
    "error": ("Error", ("#B91C1C", "#F87171"), ("#FEE2E2", "#450A0A")),
    "skipped": ("Skipped", ("#475569", "#CBD5E1"), ("#E2E8F0", "#1E293B")),
    "already_reviewed": ("Reviewed", ("#0F766E", "#2DD4BF"), ("#CCFBF1", "#134E4A")),
}

# Lecture Exporter review decision pill styles: key -> (label, text_color, bg_color)
EXPORTER_DECISION_BADGES: dict[str, tuple[str, tuple[str, str], tuple[str, str]]] = {
    "keep": ("KEEP", ("#15803D", "#4ADE80"), ("#DCFCE7", "#123524")),
    "optional": ("OPTIONAL", ("#B45309", "#FBBF24"), ("#FEF3C7", "#3B270C")),
    "duplicate": ("DUPLICATE", ("#6D28D9", "#C4B5FD"), ("#EDE9FE", "#2E1065")),
    "skip": ("SKIP", ("#475569", "#94A3B8"), ("#E2E8F0", "#1E293B")),
}

# Lecture Exporter format badge styles: file_hint -> (label, text_color, bg_color)
FORMAT_BADGES: dict[str, tuple[str, tuple[str, str], tuple[str, str]]] = {
    "pdf": ("PDF", ("#B91C1C", "#FCA5A5"), ("#FEE2E2", "#3B1519")),
    "pptx": ("PPTX", ("#C2410C", "#FDBA74"), ("#FFEDD5", "#431407")),
    "ppt": ("PPT", ("#C2410C", "#FDBA74"), ("#FFEDD5", "#431407")),
    "google_slides": ("SLIDES", ("#C2410C", "#FDBA74"), ("#FFEDD5", "#431407")),
    "docx": ("DOCX", ("#1D4ED8", "#93C5FD"), ("#DBEAFE", "#172554")),
    "doc": ("DOC", ("#1D4ED8", "#93C5FD"), ("#DBEAFE", "#172554")),
    "google_drive": ("DRIVE", ("#1D4ED8", "#93C5FD"), ("#DBEAFE", "#172554")),
    "md": ("MD", ("#0F766E", "#5EEAD4"), ("#CCFBF1", "#134E4A")),
    "txt": ("TXT", ("#0F766E", "#5EEAD4"), ("#CCFBF1", "#134E4A")),
    "image": ("IMG", ("#7E22CE", "#D8B4FE"), ("#F3E8FF", "#3B0764")),
    "archive": ("ZIP", ("#475569", "#CBD5E1"), ("#E2E8F0", "#1E293B")),
    "code": ("CODE", ("#475569", "#CBD5E1"), ("#E2E8F0", "#1E293B")),
    "xlsx": ("XLSX", ("#15803D", "#86EFAC"), ("#DCFCE7", "#123524")),
}

MODE_ALL_TABS = "All Open VNS Tabs"
MODE_URL_LIST = "URL List"
MODE_ACTIVE_TAB = "Active Tab"


@dataclass(frozen=True)
class AppFonts:
    """Shared CustomTkinter font collection initialized after the root CTk window."""

    title: ctk.CTkFont
    section: ctk.CTkFont
    body: ctk.CTkFont
    body_bold: ctk.CTkFont
    small: ctk.CTkFont
    mono: ctk.CTkFont
    mono_small: ctk.CTkFont

    @classmethod
    def create(cls) -> AppFonts:
        """Instantiate standard UI and monospace fonts."""
        return cls(
            title=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
            section=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            body=ctk.CTkFont(family="Segoe UI", size=12),
            body_bold=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            small=ctk.CTkFont(family="Segoe UI", size=11),
            mono=ctk.CTkFont(family="Consolas", size=12),
            mono_small=ctk.CTkFont(family="Consolas", size=11),
        )
