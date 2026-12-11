"""Lecture Exporter tab: compact workflow controls, flat high-density review table,
collapsible execution log drawer, and pinned sticky action footer.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import re
import tkinter as tk
from tkinter import font as tkfont

import customtkinter as ctk

from vns_helper.config import SolverConfig
from vns_helper.exporter.models import (
    CourseManifest,
    CourseOutline,
    ExportCandidateItem,
)
from vns_helper.exporter.prompts import (
    PRESET_LABELS,
    get_preset_key_from_label,
    get_preset_label,
    resolve_starter_prompt,
)
from vns_helper.models import TabInfo
from vns_helper.ui.components import (
    CollapsibleVerticalSplitter,
    HoverTooltip,
    LiveLogPanel,
    StarterPromptDialog,
    bind_scrollable_canvas,
    bind_scrollable_textbox,
)
from vns_helper.ui.theme import (
    COLORS,
    EXPORTER_DECISION_BADGES,
    FORMAT_BADGES,
    RADIUS_CARD,
    RADIUS_CONTROL,
    RADIUS_PILL,
    AppFonts,
    bind_focus_border,
    checkbox_kwargs,
    combobox_kwargs,
    entry_kwargs,
    make_combobox_clickable,
    style_button,
)

ACTIVE_TAB_LABEL = "Active Tab (last focused Chrome tab)"
ALL_SECTIONS_LABEL = "All Sections"

_FRACTION_RE = re.compile(r"\b(\d+)\s*/\s*(\d+)\b")

# Fixed pixel widths for centered utility columns; proportional shares for text columns.
_COL_SEL_W = 42
_COL_FMT_W = 64
_COL_STATUS_W = 86
_SCROLLBAR_W = 14


def _truncate_to_px(text: str, font: tkfont.Font, max_px: int) -> tuple[str, bool]:
    """Truncate text with an ellipsis to strictly fit ``max_px`` pixels."""
    if not text or max_px <= 16:
        return "", bool(text)
    if font.measure(text) <= max_px:
        return text, False
    ellipsis = "…"
    ell_w = font.measure(ellipsis)
    target = max(1, max_px - ell_w)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid]) <= target:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis, True


@dataclass
class _TableRowWidgets:
    """Flat native Tk widgets backing a single compact resource row."""

    item: ExportCandidateItem
    frame: tk.Frame
    divider: tk.Frame
    checkbox_canvas: tk.Canvas
    fmt_cell: tk.Frame
    fmt_label: tk.Label
    title_label: tk.Label
    section_label: tk.Label
    status_cell: tk.Frame
    status_label: tk.Label
    reason_label: tk.Label
    full_title: str
    full_section: str
    full_reason: str
    title_tip: HoverTooltip
    section_tip: HoverTooltip
    reason_tip: HoverTooltip
    base_bg: str = COLORS["row_bg"]
    hovered: bool = False


class LectureExporterTab:
    """Builds and manages the 4 inner bands of the 'Lecture Exporter' tab."""

    def __init__(
        self,
        parent: ctk.CTkFrame,
        fonts: AppFonts,
        initial_config: SolverConfig,
        *,
        on_scan_tabs: Callable[[], None],
        on_scan_classify: Callable[[], None],
        on_export_selected: Callable[[], None],
        on_resume_hold: Callable[[], None],
        on_stop: Callable[[], None],
        on_open_folder: Callable[[], None],
        on_open_settings: Callable[[], None],
    ) -> None:
        self.parent = parent
        self.fonts = fonts
        self._on_open_settings = on_open_settings

        # Form / options state
        self._tab_label_to_url: dict[str, str | None] = {ACTIVE_TAB_LABEL: None}
        self._course_tab_var = tk.StringVar(value=ACTIVE_TAB_LABEL)
        self._notebook_title_var = tk.StringVar(value="")
        self._existing_notebook_url_var = tk.StringVar(value="")
        self._include_topic_outline_var = tk.BooleanVar(
            value=initial_config.exporter_include_topic_outline
        )
        self._download_only_var = tk.BooleanVar(value=False)
        self._delete_after_upload_var = tk.BooleanVar(
            value=initial_config.exporter_delete_after_upload
        )
        self._prompt_preset_label_var = tk.StringVar(
            value=get_preset_label(initial_config.exporter_default_prompt_preset)
        )
        self._options_expanded = True
        self._custom_prompt_buffer = ""
        self._last_prompt_preset_key = initial_config.exporter_default_prompt_preset
        self._last_applied_defaults = (
            initial_config.exporter_include_topic_outline,
            initial_config.exporter_delete_after_upload,
            initial_config.exporter_default_prompt_preset,
        )

        # Table filter state
        self._search_var = tk.StringVar(value="")
        self._section_filter_var = tk.StringVar(value=ALL_SECTIONS_LABEL)
        self._show_skipped_var = tk.BooleanVar(value=True)
        self._search_after_id: str | None = None
        self._table_resize_after_id: str | None = None
        self._last_col_widths: list[int] = [
            _COL_SEL_W,
            _COL_FMT_W,
            320,
            165,
            _COL_STATUS_W,
            240,
        ]
        self._prompt_dialog: StarterPromptDialog | None = None

        # Scan / runtime state
        self._outline: CourseOutline | None = None
        self._review_items: list[ExportCandidateItem] = []
        self._lecture_topic_sections: set[int] = set()
        self._rows: list[_TableRowWidgets] = []
        self._rows_by_id: dict[str, _TableRowWidgets] = {}
        self._empty_label: tk.Label | None = None
        self._last_course_dir: Path | None = None
        self._busy_running = False
        self._held_active = False
        self._has_api_key = bool(initial_config.api_key)
        self._progress_mode: str = "idle"  # "idle" | "indeterminate" | "determinate"

        # 3-row shell inside tab (Header is Band 1 at root):
        # row 0 = Compact Top Control Card (weight=0, intrinsic height)
        # row 1 = CollapsibleVerticalSplitter (weight=1): Review Table + Collapsible Log
        # row 2 = Pinned Sticky Action Footer (weight=0, intrinsic height)
        parent.configure(fg_color=COLORS["bg_app"])
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=0)
        parent.grid_rowconfigure(1, weight=1)
        parent.grid_rowconfigure(2, weight=0)

        self._build_top_control_card(
            on_scan_tabs=on_scan_tabs,
            on_scan_classify=on_scan_classify,
            on_open_settings=on_open_settings,
        )
        self._build_workspace_splitter()
        self._build_sticky_footer(
            on_export_selected=on_export_selected,
            on_resume_hold=on_resume_hold,
            on_stop=on_stop,
            on_open_folder=on_open_folder,
        )

        # Reactive traces
        self._existing_notebook_url_var.trace_add(
            "write", lambda *_: self._refresh_export_button_label()
        )
        self._search_var.trace_add("write", lambda *_: self._schedule_filter_refresh())

        self._on_prompt_preset_changed(self._prompt_preset_label_var.get())
        self._update_options_summary()
        self._refresh_export_button_label()
        self._refresh_button_states()

    # ------------------------------------------------------------------
    # Band 2: Compact Top Control Card (Intrinsic Height, Zero Dead Space)
    # ------------------------------------------------------------------

    def _build_top_control_card(
        self,
        *,
        on_scan_tabs: Callable[[], None],
        on_scan_classify: Callable[[], None],
        on_open_settings: Callable[[], None],
    ) -> None:
        self.controls_card = ctk.CTkFrame(
            self.parent,
            fg_color=COLORS["bg_card"],
            corner_radius=RADIUS_CARD,
            border_width=1,
            border_color=COLORS["border"],
        )
        self.controls_card.grid(row=0, column=0, sticky="ew", padx=14, pady=(8, 6))
        self.controls_card.grid_columnconfigure(0, weight=1)

        # Row 0: Source & Scan bar
        source_row = ctk.CTkFrame(self.controls_card, fg_color="transparent")
        source_row.grid(row=0, column=0, sticky="ew", padx=12, pady=(7, 5))
        source_row.grid_columnconfigure(2, weight=1)

        ctk.CTkLabel(
            source_row,
            text="VNS Course",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))

        self.scan_tabs_btn = ctk.CTkButton(
            source_row,
            text="Scan Tabs",
            font=self.fonts.small_bold,
            height=30,
            width=88,
            corner_radius=RADIUS_CONTROL,
            command=on_scan_tabs,
        )
        style_button(self.scan_tabs_btn, "secondary", enabled=True)
        self.scan_tabs_btn.grid(row=0, column=1, padx=(0, 8))

        self.course_tab_menu = ctk.CTkComboBox(
            source_row,
            values=[ACTIVE_TAB_LABEL],
            variable=self._course_tab_var,
            state="readonly",
            height=30,
            **combobox_kwargs(self.fonts.body),
        )
        make_combobox_clickable(self.course_tab_menu)
        bind_focus_border(self.course_tab_menu)
        self.course_tab_menu.grid(row=0, column=2, sticky="ew", padx=(0, 8))

        self.scan_classify_btn = ctk.CTkButton(
            source_row,
            text="Scan & Classify",
            font=self.fonts.small_bold,
            height=30,
            width=128,
            corner_radius=RADIUS_CONTROL,
            command=on_scan_classify,
        )
        style_button(self.scan_classify_btn, "primary", enabled=self._has_api_key)
        self.scan_classify_btn.grid(row=0, column=3, sticky="e")

        # Slim inline missing API key banner (hidden whenever key is present)
        self.api_warn_frame = ctk.CTkFrame(
            self.controls_card,
            fg_color=COLORS["danger_bg"],
            corner_radius=RADIUS_CONTROL,
            border_width=1,
            border_color="#4D2127",
        )
        self.api_warn_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))
        self.api_warn_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self.api_warn_frame,
            text="⚠  GEMINI_API_KEY is empty — configure your API key in Settings before scanning.",
            font=self.fonts.small,
            text_color=COLORS["danger_fg"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=10, pady=5)

        open_settings_btn = ctk.CTkButton(
            self.api_warn_frame,
            text="Open Settings",
            font=self.fonts.tiny,
            height=24,
            width=96,
            corner_radius=RADIUS_CONTROL,
            command=on_open_settings,
        )
        style_button(open_settings_btn, "secondary", enabled=True)
        open_settings_btn.grid(row=0, column=1, padx=(8, 8), pady=4)
        if self._has_api_key:
            self.api_warn_frame.grid_remove()

        # Subtle hairline divider before Export Options
        ctk.CTkFrame(
            self.controls_card,
            height=1,
            fg_color=COLORS["border_subtle"],
            corner_radius=0,
        ).grid(row=2, column=0, sticky="ew", padx=12)

        # Row 3: Collapsible "Export Options" header bar
        opts_toggle_row = ctk.CTkFrame(self.controls_card, fg_color="transparent")
        opts_toggle_row.grid(row=3, column=0, sticky="ew", padx=10, pady=(2, 2))
        opts_toggle_row.grid_columnconfigure(1, weight=1)

        self.options_toggle_btn = ctk.CTkButton(
            opts_toggle_row,
            text="▾  Export Options",
            font=self.fonts.small_bold,
            height=22,
            width=120,
            anchor="w",
            corner_radius=RADIUS_CONTROL,
            command=self._toggle_export_options,
        )
        style_button(self.options_toggle_btn, "subtle", enabled=True)
        self.options_toggle_btn.grid(row=0, column=0, sticky="w")

        self.options_summary_lbl = ctk.CTkLabel(
            opts_toggle_row,
            text="",
            font=self.fonts.tiny,
            text_color=COLORS["text_muted"],
            anchor="e",
            cursor="hand2",
        )
        self.options_summary_lbl.grid(row=0, column=1, sticky="e", padx=(8, 4))
        self.options_summary_lbl.bind(
            "<Button-1>", lambda _e: self._toggle_export_options()
        )

        # Row 4: Collapsible Export Options body (tightly sized, no nested subcard box)
        self.options_body = ctk.CTkFrame(self.controls_card, fg_color="transparent")
        self.options_body.grid(row=4, column=0, sticky="ew", padx=12, pady=(1, 6))
        self.options_body.grid_columnconfigure(0, weight=1, uniform="opt_half")
        self.options_body.grid_columnconfigure(1, weight=1, uniform="opt_half")

        # Top grid line: 2 equal columns (Notebook Title | Existing Notebook URL)
        left_field = ctk.CTkFrame(self.options_body, fg_color="transparent")
        left_field.grid(row=0, column=0, sticky="ew", padx=(0, 8), pady=(0, 5))
        left_field.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            left_field,
            text="Notebook Title",
            font=self.fonts.small,
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))

        self.notebook_title_entry = ctk.CTkEntry(
            left_field,
            textvariable=self._notebook_title_var,
            placeholder_text="Auto-generated from course title",
            height=28,
            **entry_kwargs(self.fonts.body),
        )
        bind_focus_border(self.notebook_title_entry)
        self.notebook_title_entry.grid(row=0, column=1, sticky="ew")

        right_field = ctk.CTkFrame(self.options_body, fg_color="transparent")
        right_field.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=(0, 5))
        right_field.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            right_field,
            text="Existing Notebook URL",
            font=self.fonts.small,
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))

        self.existing_url_entry = ctk.CTkEntry(
            right_field,
            textvariable=self._existing_notebook_url_var,
            placeholder_text="Optional: paste NotebookLM URL to append",
            height=28,
            **entry_kwargs(self.fonts.mono_small),
        )
        bind_focus_border(self.existing_url_entry)
        self.existing_url_entry.grid(row=0, column=1, sticky="ew")

        # Bottom line: 3 inline checkboxes on left + Starter Prompt dropdown & Preview on right
        checks_row = ctk.CTkFrame(self.options_body, fg_color="transparent")
        checks_row.grid(row=1, column=0, columnspan=2, sticky="ew")
        checks_row.grid_columnconfigure(3, weight=1)

        self.topic_outline_cb = ctk.CTkCheckBox(
            checks_row,
            text="Include Topic Questions (.md)",
            variable=self._include_topic_outline_var,
            command=self._on_option_toggled,
            **checkbox_kwargs(self.fonts.small),
        )
        self.topic_outline_cb.grid(row=0, column=0, sticky="w", padx=(0, 14))
        self.topic_outline_cb.configure(cursor="hand2")

        self.download_only_cb = ctk.CTkCheckBox(
            checks_row,
            text="Download Only",
            variable=self._download_only_var,
            command=self._on_option_toggled,
            **checkbox_kwargs(self.fonts.small),
        )
        self.download_only_cb.grid(row=0, column=1, sticky="w", padx=(0, 14))
        self.download_only_cb.configure(cursor="hand2")

        self.delete_after_cb = ctk.CTkCheckBox(
            checks_row,
            text="Delete after upload",
            variable=self._delete_after_upload_var,
            command=self._update_options_summary,
            **checkbox_kwargs(self.fonts.small),
        )
        self.delete_after_cb.grid(row=0, column=2, sticky="w", padx=(0, 12))
        self.delete_after_cb.configure(cursor="hand2")

        prompt_box = ctk.CTkFrame(checks_row, fg_color="transparent")
        prompt_box.grid(row=0, column=3, sticky="e")

        ctk.CTkLabel(
            prompt_box,
            text="Starter Prompt",
            font=self.fonts.small,
            text_color=COLORS["text_secondary"],
        ).pack(side="left", padx=(0, 6))

        self.prompt_preset_menu = ctk.CTkComboBox(
            prompt_box,
            values=list(PRESET_LABELS),
            variable=self._prompt_preset_label_var,
            state="readonly",
            width=228,
            height=28,
            command=self._on_prompt_preset_changed,
            **combobox_kwargs(self.fonts.small),
        )
        make_combobox_clickable(self.prompt_preset_menu)
        bind_focus_border(self.prompt_preset_menu)
        self.prompt_preset_menu.pack(side="left", padx=(0, 6))

        self.preview_prompt_btn = ctk.CTkButton(
            prompt_box,
            text="Preview",
            font=self.fonts.small,
            width=66,
            height=28,
            corner_radius=RADIUS_CONTROL,
            command=self._open_prompt_modal,
        )
        style_button(self.preview_prompt_btn, "secondary", enabled=True)
        self.preview_prompt_btn.pack(side="left")

        # Compact inline editor shown ONLY when "Custom" prompt is active
        self.custom_prompt_frame = ctk.CTkFrame(
            self.options_body, fg_color="transparent"
        )
        self.custom_prompt_frame.grid_columnconfigure(0, weight=1)

        self.prompt_textbox = ctk.CTkTextbox(
            self.custom_prompt_frame,
            font=self.fonts.small,
            fg_color=COLORS["bg_console"],
            text_color=COLORS["text_primary"],
            corner_radius=RADIUS_CONTROL,
            border_width=1,
            border_color=COLORS["border"],
            height=48,
            wrap="word",
        )
        self.prompt_textbox.grid(row=0, column=0, sticky="ew", pady=(6, 0))
        bind_scrollable_textbox(self.prompt_textbox, self.prompt_textbox)

    def _toggle_export_options(self) -> None:
        self._options_expanded = not self._options_expanded
        if self._options_expanded:
            self.options_toggle_btn.configure(text="▾  Export Options")
            self.options_body.grid()
            self.options_summary_lbl.configure(text="")
        else:
            self.options_toggle_btn.configure(text="▸  Export Options")
            self.options_body.grid_remove()
            self._update_options_summary()
        self.parent.after_idle(self.splitter.relayout)

    def _on_option_toggled(self) -> None:
        self._update_options_summary()
        self._refresh_export_button_label()
        self._refresh_button_states()

    def _update_options_summary(self) -> None:
        if self._options_expanded:
            self.options_summary_lbl.configure(text="")
            return
        parts: list[str] = []
        if self._include_topic_outline_var.get():
            parts.append("Topic .md")
        if self._download_only_var.get():
            parts.append("Download only")
        elif self._existing_notebook_url_var.get().strip():
            parts.append("Append URL")
        if self._delete_after_upload_var.get():
            parts.append("Auto-delete")
        prompt_key = self.get_prompt_preset_key()
        if prompt_key != "none" and not self._download_only_var.get():
            parts.append(get_preset_label(prompt_key))
        self.options_summary_lbl.configure(text=" · ".join(parts) if parts else "Defaults")

    # ------------------------------------------------------------------
    # Bands 3 & 4: Workspace Splitter (Review Table + Collapsible Log)
    # ------------------------------------------------------------------

    def _build_workspace_splitter(self) -> None:
        self.splitter = CollapsibleVerticalSplitter(
            self.parent,
            bg_color=COLORS["bg_app"],
            grip_color=COLORS["border"],
            grip_hover_color=COLORS["accent"],
            default_top_ratio=0.70,
            min_top_height=self._get_min_review_height,
            min_bottom_height=lambda: self.log_panel.get_min_expanded_height(),
            collapsed_bottom_height=lambda: self.log_panel.get_collapsed_height(),
        )
        self.splitter.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 6))

        self._build_review_table_card(self.splitter.top_slot)

        self.log_panel = LiveLogPanel(
            self.splitter.bottom_slot,
            self.fonts,
            on_toggle=self._on_log_drawer_toggled,
            initially_expanded=False,
        )
        self.log_panel.grid(row=0, column=0, sticky="nsew")
        self.splitter.set_expanded(False)

    def _on_log_drawer_toggled(self, expanded: bool) -> None:
        self.splitter.set_expanded(expanded)

    def _get_min_review_height(self) -> int:
        try:
            self.review_toolbar.update_idletasks()
            self.col_header_wrap.update_idletasks()
            hdr_h = (
                self.review_toolbar.winfo_reqheight()
                + self.col_header_wrap.winfo_reqheight()
            )
            return max(175, hdr_h + 76)
        except tk.TclError:
            return 190

    # ------------------------------------------------------------------
    # Band 3: Course Resources Review Card (Toolbar + Aligned Flat Table)
    # ------------------------------------------------------------------

    def _build_review_table_card(self, container: tk.Frame) -> None:
        self.review_card = ctk.CTkFrame(
            container,
            fg_color=COLORS["bg_card"],
            corner_radius=RADIUS_CARD,
            border_width=1,
            border_color=COLORS["border"],
        )
        self.review_card.grid(row=0, column=0, sticky="nsew")
        self.review_card.grid_columnconfigure(0, weight=1)
        self.review_card.grid_rowconfigure(0, weight=0)
        self.review_card.grid_rowconfigure(1, weight=0)
        self.review_card.grid_rowconfigure(2, weight=1)

        # Row 0: Fixed non-shrinkable toolbar
        self.review_toolbar = ctk.CTkFrame(self.review_card, fg_color="transparent")
        self.review_toolbar.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 6))
        self.review_toolbar.grid_columnconfigure(0, weight=1)

        # Toolbar Line A: Section Title + Semantic Counter Pills + Extra Scan Metrics
        title_line = ctk.CTkFrame(self.review_toolbar, fg_color="transparent")
        title_line.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        title_line.grid_columnconfigure(5, weight=1)

        ctk.CTkLabel(
            title_line,
            text="Course Resources Review",
            font=self.fonts.section,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))

        self.pill_selected = ctk.CTkLabel(
            title_line,
            text="Selected: 0 / 0",
            font=self.fonts.small_bold,
            fg_color=COLORS["bg_input"],
            text_color=COLORS["text_primary"],
            corner_radius=RADIUS_PILL,
            padx=9,
            pady=2,
        )
        self.pill_selected.grid(row=0, column=1, padx=(0, 6))

        self.pill_keep = ctk.CTkLabel(
            title_line,
            text="Keep: 0",
            font=self.fonts.tiny,
            fg_color=COLORS["success_bg"],
            text_color=COLORS["success_fg"],
            corner_radius=RADIUS_PILL,
            padx=8,
            pady=2,
        )
        self.pill_keep.grid(row=0, column=2, padx=(0, 5))

        self.pill_optional = ctk.CTkLabel(
            title_line,
            text="Optional: 0",
            font=self.fonts.tiny,
            fg_color=COLORS["warning_bg"],
            text_color=COLORS["warning_fg"],
            corner_radius=RADIUS_PILL,
            padx=8,
            pady=2,
        )
        self.pill_optional.grid(row=0, column=3, padx=(0, 5))

        self.pill_skipped = ctk.CTkLabel(
            title_line,
            text="Skipped: 0",
            font=self.fonts.tiny,
            fg_color="#1E242E",
            text_color=COLORS["text_secondary"],
            corner_radius=RADIUS_PILL,
            padx=8,
            pady=2,
        )
        self.pill_skipped.grid(row=0, column=4, padx=(0, 8))

        self.extra_metrics_label = ctk.CTkLabel(
            title_line,
            text="",
            font=self.fonts.tiny,
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self.extra_metrics_label.grid(row=0, column=5, sticky="w")

        # Toolbar Line B: Search input + Section filter dropdown | Quick-select + Show Skipped
        filter_line = ctk.CTkFrame(self.review_toolbar, fg_color="transparent")
        filter_line.grid(row=1, column=0, sticky="ew")
        filter_line.grid_columnconfigure(0, weight=1)

        left_filters = ctk.CTkFrame(filter_line, fg_color="transparent")
        left_filters.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        left_filters.grid_columnconfigure(0, weight=1)

        self.search_entry = ctk.CTkEntry(
            left_filters,
            textvariable=self._search_var,
            placeholder_text="Filter resources...",
            height=26,
            width=180,
            **entry_kwargs(self.fonts.small),
        )
        bind_focus_border(self.search_entry)
        self.search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.section_filter_menu = ctk.CTkComboBox(
            left_filters,
            values=[ALL_SECTIONS_LABEL],
            variable=self._section_filter_var,
            state="readonly",
            width=190,
            height=26,
            command=lambda _v: self._apply_filters(),
            **combobox_kwargs(self.fonts.small),
        )
        make_combobox_clickable(self.section_filter_menu)
        bind_focus_border(self.section_filter_menu)
        self.section_filter_menu.grid(row=0, column=1, sticky="w")

        quick_bar = ctk.CTkFrame(filter_line, fg_color="transparent")
        quick_bar.grid(row=0, column=1, sticky="e")

        for label, btn_width, handler in (
            ("Keep Only", 76, self._select_keep_only),
            ("Keep + Opt", 82, self._select_keep_and_optional),
            ("All", 40, self._select_all),
            ("None", 48, self._select_none),
        ):
            btn = ctk.CTkButton(
                quick_bar,
                text=label,
                font=self.fonts.tiny,
                height=26,
                width=btn_width,
                corner_radius=RADIUS_CONTROL,
                command=handler,
            )
            style_button(btn, "ghost", enabled=True)
            btn.pack(side="left", padx=(0, 5))

        self.show_skipped_cb = ctk.CTkCheckBox(
            quick_bar,
            text="Show Skipped",
            variable=self._show_skipped_var,
            command=self._apply_filters,
            **checkbox_kwargs(self.fonts.small),
        )
        self.show_skipped_cb.configure(cursor="hand2")
        self.show_skipped_cb.pack(side="left", padx=(6, 0))

        # Row 1: Fixed aligned table column header bar (native tk.Frame for 1:1 pixel match)
        self.col_header_wrap = tk.Frame(
            self.review_card,
            bg=COLORS["bg_header"],
            bd=0,
            highlightthickness=1,
            highlightbackground=COLORS["border_subtle"],
        )
        self.col_header_wrap.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 0))
        self.col_header_wrap.grid_columnconfigure(0, weight=1)

        self._col_header_row = tk.Frame(
            self.col_header_wrap, bg=COLORS["bg_header"], bd=0, highlightthickness=0
        )
        self._col_header_row.grid(row=0, column=0, sticky="ew")

        # Right spacer matching the vertical scrollbar width so headers never drift
        self._header_sb_spacer = tk.Frame(
            self.col_header_wrap,
            width=_SCROLLBAR_W,
            bg=COLORS["bg_header"],
            bd=0,
            highlightthickness=0,
        )
        self._header_sb_spacer.grid(row=0, column=1, sticky="ns")

        header_specs: tuple[tuple[str, str, str], ...] = (
            ("Sel", "center", "ew"),
            ("Fmt", "center", "ew"),
            ("Resource Title", "w", "ew"),
            ("Section", "w", "ew"),
            ("Status", "center", "ew"),
            ("AI Reason", "w", "ew"),
        )
        for col_idx, (col_title, anchor, sticky) in enumerate(header_specs):
            padx = 0 if anchor == "center" else (8, 8)
            tk.Label(
                self._col_header_row,
                text=col_title,
                font=self.fonts.tk_header,
                bg=COLORS["bg_header"],
                fg=COLORS["text_secondary"],
                anchor=anchor,
                bd=0,
                padx=0,
                pady=6,
                highlightthickness=0,
            ).grid(row=0, column=col_idx, sticky=sticky, padx=padx)

        # Row 2: Cleanly clipped scrollable native Canvas viewport + CTkScrollbar
        self._table_viewport = tk.Frame(
            self.review_card,
            bg=COLORS["bg_card"],
            bd=0,
            highlightthickness=1,
            highlightbackground=COLORS["border_subtle"],
        )
        self._table_viewport.grid(
            row=2, column=0, sticky="nsew", padx=12, pady=(0, 10)
        )
        self._table_viewport.grid_columnconfigure(0, weight=1)
        self._table_viewport.grid_rowconfigure(0, weight=1)

        self._review_canvas = tk.Canvas(
            self._table_viewport,
            bg=COLORS["bg_card"],
            bd=0,
            highlightthickness=0,
            relief="flat",
        )
        self._review_canvas.grid(row=0, column=0, sticky="nsew")

        self._review_scrollbar = ctk.CTkScrollbar(
            self._table_viewport,
            orientation="vertical",
            width=_SCROLLBAR_W,
            fg_color=COLORS["bg_card"],
            button_color=COLORS["border"],
            button_hover_color=COLORS["text_muted"],
            command=self._review_canvas.yview,
        )
        self._review_scrollbar.grid(row=0, column=1, sticky="ns")
        self._review_canvas.configure(yscrollcommand=self._review_scrollbar.set)

        self._table_body = tk.Frame(
            self._review_canvas,
            bg=COLORS["bg_card"],
            bd=0,
            highlightthickness=0,
        )
        self._table_body.grid_columnconfigure(0, weight=1)
        self._canvas_window_id = self._review_canvas.create_window(
            (0, 0),
            window=self._table_body,
            anchor="nw",
        )

        self._review_canvas.bind("<Configure>", self._on_canvas_configure)
        self._table_body.bind("<Configure>", self._on_table_body_configure)

        # Smooth mousewheel and touchpad gesture scrolling over the table viewport
        bind_scrollable_canvas(self._table_viewport, self._review_canvas)

        self._apply_column_widths(self._last_col_widths)
        self._render_empty_review_placeholder()

    def _on_table_body_configure(self, _event: tk.Event) -> None:
        try:
            bbox = self._review_canvas.bbox("all")
            if bbox:
                self._review_canvas.configure(scrollregion=bbox)
        except tk.TclError:
            pass

    def _on_canvas_configure(self, event: tk.Event) -> None:
        canvas_w = max(200, int(event.width))
        try:
            self._review_canvas.itemconfigure(self._canvas_window_id, width=canvas_w)
        except tk.TclError:
            return
        if self._table_resize_after_id is not None:
            try:
                self.parent.after_cancel(self._table_resize_after_id)
            except tk.TclError:
                pass
        self._table_resize_after_id = self.parent.after(
            24, lambda w=canvas_w: self._recompute_table_layout(w)
        )

    def _compute_col_widths(self, viewport_w: int) -> list[int]:
        fixed_total = _COL_SEL_W + _COL_FMT_W + _COL_STATUS_W
        rem = max(360, viewport_w - fixed_total)
        # Balanced proportional widths: 45% Title | 22% Section | 33% AI Reason
        w_title = max(180, int(rem * 0.45))
        w_sec = max(110, int(rem * 0.22))
        w_reason = max(120, rem - w_title - w_sec)
        return [_COL_SEL_W, _COL_FMT_W, w_title, w_sec, _COL_STATUS_W, w_reason]

    def _apply_column_widths(self, widths: list[int]) -> None:
        for col_idx, col_w in enumerate(widths):
            self._col_header_row.grid_columnconfigure(
                col_idx, minsize=col_w, weight=0
            )
        for row_w in self._rows:
            for col_idx, col_w in enumerate(widths):
                row_w.frame.grid_columnconfigure(col_idx, minsize=col_w, weight=0)

    def _recompute_table_layout(self, viewport_w: int) -> None:
        self._table_resize_after_id = None
        try:
            sb_w = self._review_scrollbar.winfo_width()
            if sb_w > 2:
                self._header_sb_spacer.configure(width=sb_w)
        except tk.TclError:
            pass
        widths = self._compute_col_widths(viewport_w)
        self._last_col_widths = widths
        self._apply_column_widths(widths)
        self._update_all_row_truncation(widths)
        try:
            if self._empty_label is not None and self._empty_label.winfo_exists():
                self._empty_label.configure(wraplength=max(320, viewport_w - 64))
        except tk.TclError:
            pass

    def _update_row_truncation(
        self, row_w: _TableRowWidgets, widths: list[int]
    ) -> None:
        title_px = max(40, widths[2] - 20)
        sec_px = max(40, widths[3] - 20)
        reason_px = max(40, widths[5] - 20)

        t_disp, t_trunc = _truncate_to_px(
            row_w.full_title, self.fonts.tk_row_title, title_px
        )
        s_disp, s_trunc = _truncate_to_px(
            row_w.full_section, self.fonts.tk_row_meta, sec_px
        )
        r_disp, r_trunc = _truncate_to_px(
            row_w.full_reason, self.fonts.tk_row_meta, reason_px
        )

        row_w.title_label.configure(text=t_disp)
        row_w.section_label.configure(text=s_disp)
        row_w.reason_label.configure(text=r_disp)

        row_w.title_tip.set_text(row_w.full_title if t_trunc else "")
        row_w.section_tip.set_text(row_w.full_section if s_trunc else "")
        row_w.reason_tip.set_text(row_w.full_reason if r_trunc else "")

    def _update_all_row_truncation(self, widths: list[int]) -> None:
        for row_w in self._rows:
            self._update_row_truncation(row_w, widths)

    def _draw_checkbox(self, canvas: tk.Canvas, checked: bool, bg: str) -> None:
        canvas.configure(bg=bg)
        canvas.delete("all")
        # 16x16 crisp rounded-feel checkbox centered in 20x20 canvas
        x0, y0, x1, y1 = 2, 2, 17, 17
        if checked:
            canvas.create_rectangle(
                x0, y0, x1, y1,
                fill=COLORS["accent"],
                outline=COLORS["accent"],
                width=1,
            )
            canvas.create_line(
                5, 10, 8, 13, 14, 6,
                fill=COLORS["accent_text"],
                width=2,
                capstyle="round",
                joinstyle="round",
            )
        else:
            canvas.create_rectangle(
                x0, y0, x1, y1,
                fill=COLORS["bg_input"],
                outline="#3B4556",
                width=1,
            )

    def _render_empty_review_placeholder(
        self,
        title: str = "No course scanned yet",
        subtitle: str = (
            "Open a VNS course page in Chrome, select it above (or use Active Tab), "
            "and click Scan & Classify."
        ),
    ) -> None:
        for child in self._table_body.winfo_children():
            child.destroy()
        self._rows.clear()
        self._rows_by_id.clear()
        self._empty_label = None

        holder = tk.Frame(self._table_body, bg=COLORS["bg_card"], bd=0)
        holder.grid(row=0, column=0, sticky="nsew", pady=44, padx=24)
        holder.grid_columnconfigure(0, weight=1)

        tk.Label(
            holder,
            text=title,
            font=self.fonts.tk_header,
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            justify="center",
        ).grid(row=0, column=0, pady=(0, 4))

        self._empty_label = tk.Label(
            holder,
            text=subtitle,
            font=self.fonts.tk_row_meta,
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            justify="center",
            wraplength=500,
        )
        self._empty_label.grid(row=1, column=0)
        self._review_canvas.yview_moveto(0.0)

    def _create_flat_row(self, item: ExportCandidateItem) -> _TableRowWidgets:
        res = item.resource
        cls = item.classification
        bg = COLORS["row_bg"]

        row_frame = tk.Frame(
            self._table_body,
            bg=bg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        for col_idx, col_w in enumerate(self._last_col_widths):
            row_frame.grid_columnconfigure(col_idx, minsize=col_w, weight=0)

        # Col 0: Centered crisp checkbox canvas
        cb_canvas = tk.Canvas(
            row_frame,
            width=20,
            height=20,
            bg=bg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        cb_canvas.grid(row=0, column=0, pady=5)

        # Col 1: Centered compact uppercase format badge
        fmt_label_txt, fmt_fg, fmt_bg = FORMAT_BADGES.get(
            (res.file_hint or "unknown").lower(),
            ((res.file_hint or "FILE").upper()[:6], "#94A3B8", "#1E242E"),
        )
        fmt_cell = tk.Frame(row_frame, bg=bg, bd=0, cursor="hand2")
        fmt_cell.grid(row=0, column=1, sticky="ew")
        fmt_lbl = tk.Label(
            fmt_cell,
            text=fmt_label_txt,
            font=self.fonts.tk_row_mono,
            bg=fmt_bg,
            fg=fmt_fg,
            padx=6,
            pady=1,
            cursor="hand2",
        )
        fmt_lbl.pack(anchor="center")

        # Col 2: Left-aligned Resource Title (flush under header)
        full_title = (
            f"[{res.parent_folder}] {res.title}" if res.parent_folder else res.title
        )
        if item.already_uploaded:
            full_title = f"{full_title}  [Uploaded]"
        title_lbl = tk.Label(
            row_frame,
            text="",
            font=self.fonts.tk_row_title,
            bg=bg,
            fg=COLORS["text_primary"],
            anchor="w",
            justify="left",
            bd=0,
            padx=0,
            pady=0,
            highlightthickness=0,
            cursor="hand2",
        )
        title_lbl.grid(row=0, column=2, sticky="ew", padx=(8, 8), pady=5)

        # Col 3: Left-aligned Section
        full_section = res.section_title or ""
        section_lbl = tk.Label(
            row_frame,
            text="",
            font=self.fonts.tk_row_meta,
            bg=bg,
            fg=COLORS["text_secondary"],
            anchor="w",
            justify="left",
            bd=0,
            padx=0,
            pady=0,
            highlightthickness=0,
            cursor="hand2",
        )
        section_lbl.grid(row=0, column=3, sticky="ew", padx=(8, 8), pady=5)

        # Col 4: Centered semantic Status pill
        badge_key = "duplicate" if cls.category == "duplicate" else cls.decision
        badge_text, badge_fg, badge_bg = EXPORTER_DECISION_BADGES.get(
            badge_key, EXPORTER_DECISION_BADGES["skip"]
        )
        status_cell = tk.Frame(row_frame, bg=bg, bd=0, cursor="hand2")
        status_cell.grid(row=0, column=4, sticky="ew")
        status_lbl = tk.Label(
            status_cell,
            text=badge_text,
            font=self.fonts.tk_row_badge,
            bg=badge_bg,
            fg=badge_fg,
            bd=0,
            padx=7,
            pady=1,
            highlightthickness=0,
            cursor="hand2",
        )
        status_lbl.pack(anchor="center")

        # Col 5: Left-aligned AI Reason
        full_reason = cls.reason or ""
        if cls.category == "duplicate" and item.duplicate_of_title:
            full_reason = (
                f"{full_reason} (dup of {item.duplicate_of_title})"
                if full_reason
                else f"Duplicate of {item.duplicate_of_title}"
            )
        reason_lbl = tk.Label(
            row_frame,
            text="",
            font=self.fonts.tk_row_meta,
            bg=bg,
            fg=COLORS["text_secondary"],
            anchor="w",
            justify="left",
            bd=0,
            padx=0,
            pady=0,
            highlightthickness=0,
            cursor="hand2",
        )
        reason_lbl.grid(row=0, column=5, sticky="ew", padx=(8, 8), pady=5)

        # Subtle 1px bottom divider
        divider = tk.Frame(
            self._table_body,
            height=1,
            bg=COLORS["row_divider"],
            bd=0,
            highlightthickness=0,
        )

        row_w = _TableRowWidgets(
            item=item,
            frame=row_frame,
            divider=divider,
            checkbox_canvas=cb_canvas,
            fmt_cell=fmt_cell,
            fmt_label=fmt_lbl,
            title_label=title_lbl,
            section_label=section_lbl,
            status_cell=status_cell,
            status_label=status_lbl,
            reason_label=reason_lbl,
            full_title=full_title,
            full_section=full_section,
            full_reason=full_reason,
            title_tip=HoverTooltip(title_lbl, ""),
            section_tip=HoverTooltip(section_lbl, ""),
            reason_tip=HoverTooltip(reason_lbl, ""),
            base_bg=bg,
        )
        self._update_row_truncation(row_w, self._last_col_widths)

        # Bind click-anywhere toggling and smooth row hover highlighting
        item_id = res.item_id
        for w in (
            row_frame,
            cb_canvas,
            fmt_cell,
            fmt_lbl,
            title_lbl,
            section_lbl,
            status_cell,
            status_lbl,
            reason_lbl,
        ):
            w.bind("<Button-1>", lambda _e, iid=item_id: self._toggle_row(iid))
            w.bind("<Enter>", lambda _e, rw=row_w: self._set_row_hover(rw, True), add="+")
            w.bind("<Leave>", lambda _e, rw=row_w: self._set_row_hover(rw, False), add="+")

        return row_w

    def _apply_row_bg(self, row_w: _TableRowWidgets) -> None:
        bg = COLORS["row_hover"] if row_w.hovered else row_w.base_bg
        try:
            row_w.frame.configure(bg=bg)
            row_w.fmt_cell.configure(bg=bg)
            row_w.status_cell.configure(bg=bg)
            row_w.title_label.configure(bg=bg)
            row_w.section_label.configure(bg=bg)
            row_w.reason_label.configure(bg=bg)
            self._draw_checkbox(row_w.checkbox_canvas, row_w.item.selected, bg)
        except tk.TclError:
            pass

    def _set_row_hover(self, row_w: _TableRowWidgets, hovered: bool) -> None:
        if row_w.hovered == hovered:
            return
        row_w.hovered = hovered
        self._apply_row_bg(row_w)

    def _toggle_row(self, item_id: str) -> None:
        row_w = self._rows_by_id.get(item_id)
        if row_w is None:
            return
        row_w.item.selected = not row_w.item.selected
        self._apply_row_bg(row_w)
        self._update_counters()
        self._refresh_export_button_label()
        self._refresh_button_states()

    # ------------------------------------------------------------------
    # Band 5: Pinned Sticky Action Footer (Always Anchored Outside Splitter)
    # ------------------------------------------------------------------

    def _build_sticky_footer(
        self,
        *,
        on_export_selected: Callable[[], None],
        on_resume_hold: Callable[[], None],
        on_stop: Callable[[], None],
        on_open_folder: Callable[[], None],
    ) -> None:
        footer_wrap = ctk.CTkFrame(
            self.parent,
            fg_color=COLORS["bg_footer"],
            corner_radius=0,
            border_width=0,
        )
        footer_wrap.grid(row=2, column=0, sticky="ew")
        footer_wrap.grid_columnconfigure(0, weight=1)

        ctk.CTkFrame(
            footer_wrap,
            height=1,
            fg_color=COLORS["border"],
            corner_radius=0,
        ).grid(row=0, column=0, sticky="ew")

        footer = ctk.CTkFrame(footer_wrap, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", padx=16, pady=8)
        footer.grid_columnconfigure(0, weight=1)

        # Left: Semantic status dot + live phase label + sleek slim progress bar
        status_box = ctk.CTkFrame(footer, fg_color="transparent")
        status_box.grid(row=0, column=0, sticky="w", padx=(0, 12))

        self.status_dot = ctk.CTkLabel(
            status_box,
            text="●",
            font=self.fonts.small,
            text_color=COLORS["text_muted"],
            width=12,
        )
        self.status_dot.grid(row=0, column=0, sticky="w", padx=(0, 6))

        self.status_label = ctk.CTkLabel(
            status_box,
            text="Idle",
            font=self.fonts.small_bold,
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.status_label.grid(row=0, column=1, sticky="w")

        self.progress_bar = ctk.CTkProgressBar(
            status_box,
            width=150,
            height=5,
            corner_radius=RADIUS_PILL,
            fg_color=COLORS["bg_input"],
            progress_color=COLORS["accent"],
            mode="indeterminate",
        )
        self.progress_bar.grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.progress_bar.grid_remove()

        # Right: Open Folder | Resume | Stop | Export Selected CTA
        actions = ctk.CTkFrame(footer, fg_color="transparent")
        actions.grid(row=0, column=1, sticky="e")

        self.open_folder_btn = ctk.CTkButton(
            actions,
            text="Open Folder",
            font=self.fonts.small_bold,
            height=32,
            width=102,
            corner_radius=RADIUS_CONTROL,
            command=on_open_folder,
        )
        style_button(self.open_folder_btn, "ghost", enabled=True)
        self.open_folder_btn.pack(side="left", padx=(0, 8))

        self.resume_btn = ctk.CTkButton(
            actions,
            text="↻ Resume",
            font=self.fonts.small_bold,
            height=32,
            width=92,
            corner_radius=RADIUS_CONTROL,
            command=on_resume_hold,
        )
        style_button(self.resume_btn, "warning", enabled=False)
        self.resume_btn.pack(side="left", padx=(0, 8))

        self.stop_btn = ctk.CTkButton(
            actions,
            text="■ Stop",
            font=self.fonts.small_bold,
            height=32,
            width=80,
            corner_radius=RADIUS_CONTROL,
            command=on_stop,
        )
        style_button(self.stop_btn, "danger", enabled=False)
        self.stop_btn.pack(side="left", padx=(0, 10))

        self.export_btn = ctk.CTkButton(
            actions,
            text="Export Selected to NotebookLM",
            font=self.fonts.small_bold,
            height=32,
            width=220,
            corner_radius=RADIUS_CONTROL,
            command=on_export_selected,
        )
        style_button(self.export_btn, "success", enabled=False)
        self.export_btn.pack(side="left")

    # ------------------------------------------------------------------
    # Prompt Preset & Modal Preview Helpers
    # ------------------------------------------------------------------

    def _on_prompt_preset_changed(self, selected_label: str) -> None:
        if self._last_prompt_preset_key == "custom":
            self._custom_prompt_buffer = self.prompt_textbox.get("1.0", "end-1c")

        key = get_preset_key_from_label(selected_label)
        self._last_prompt_preset_key = key

        if key == "custom":
            self.preview_prompt_btn.configure(text="Expand")
            style_button(self.preview_prompt_btn, "secondary", enabled=True)
            self.prompt_textbox.configure(state="normal")
            self.prompt_textbox.delete("1.0", "end")
            if self._custom_prompt_buffer:
                self.prompt_textbox.insert("1.0", self._custom_prompt_buffer)
            self.custom_prompt_frame.grid(
                row=2, column=0, columnspan=2, sticky="ew"
            )
        elif key == "none":
            self.preview_prompt_btn.configure(text="Preview")
            style_button(self.preview_prompt_btn, "secondary", enabled=False)
            self.custom_prompt_frame.grid_remove()
        else:
            self.preview_prompt_btn.configure(text="Preview")
            style_button(self.preview_prompt_btn, "secondary", enabled=True)
            self.custom_prompt_frame.grid_remove()

        self._update_options_summary()
        self.parent.after_idle(self.splitter.relayout)

    def _open_prompt_modal(self) -> None:
        key = self.get_prompt_preset_key()
        if key == "none":
            return
        if self._prompt_dialog is not None:
            try:
                if self._prompt_dialog.winfo_exists():
                    self._prompt_dialog.destroy()
            except tk.TclError:
                pass
            self._prompt_dialog = None

        lang = self._outline.detected_language if self._outline is not None else "uk"
        lang_tag = "Ukrainian" if lang == "uk" else "English"

        if key == "custom":
            current_text = self.prompt_textbox.get("1.0", "end-1c")

            def _save_custom(new_text: str) -> None:
                self._custom_prompt_buffer = new_text
                self.prompt_textbox.configure(state="normal")
                self.prompt_textbox.delete("1.0", "end")
                self.prompt_textbox.insert("1.0", new_text)

            self._prompt_dialog = StarterPromptDialog(
                self.parent,
                self.fonts,
                title=f"Starter Prompt — {get_preset_label('custom')}",
                subtitle="Sent automatically to NotebookLM chat after source upload completes.",
                prompt_text=current_text,
                editable=True,
                on_save=_save_custom,
            )
        else:
            preview = resolve_starter_prompt(key, language=lang) or ""
            self._prompt_dialog = StarterPromptDialog(
                self.parent,
                self.fonts,
                title=f"Starter Prompt Preview — {get_preset_label(key)}",
                subtitle=f"Language: {lang_tag} (auto-matched from scanned course)",
                prompt_text=preview,
                editable=False,
            )

    # ------------------------------------------------------------------
    # Review Table Population, Filtering & Selection Actions
    # ------------------------------------------------------------------

    def set_scan_results(
        self,
        outline: CourseOutline,
        review_items: list[ExportCandidateItem],
        lecture_topic_sections: set[int],
        existing_manifest: CourseManifest | None = None,
    ) -> None:
        """Populate the compact flat review table after Stage 1–3 classification."""
        self._outline = outline
        self._review_items = review_items
        self._lecture_topic_sections = set(lecture_topic_sections)
        self._rows.clear()
        self._rows_by_id.clear()
        self._empty_label = None

        self._notebook_title_var.set(outline.course_title)
        if (
            existing_manifest is not None
            and existing_manifest.notebook_url
            and not self._existing_notebook_url_var.get().strip()
        ):
            self.log_panel.append(
                "info",
                f"[INFO] Tip: Previous NotebookLM URL for this course is {existing_manifest.notebook_url} "
                "(paste it into 'Existing Notebook URL' to append only new files).",
            )

        # Populate Section filter dropdown from discovered sections (preserving course order)
        seen_sections: list[str] = [ALL_SECTIONS_LABEL]
        seen_set: set[str] = {ALL_SECTIONS_LABEL}
        for item in review_items:
            sec = (item.resource.section_title or "").strip()
            if sec and sec not in seen_set:
                seen_set.add(sec)
                seen_sections.append(sec)
        self.section_filter_menu.configure(values=seen_sections)
        self._section_filter_var.set(ALL_SECTIONS_LABEL)
        self._search_var.set("")

        for child in self._table_body.winfo_children():
            child.destroy()

        if not review_items:
            self._render_empty_review_placeholder(
                title="No downloadable resources found",
                subtitle="This course page did not contain downloadable candidate materials.",
            )
            self._update_counters()
            self._refresh_export_button_label()
            self._refresh_button_states()
            return

        # Recompute column widths right before creating rows
        try:
            canvas_w = self._review_canvas.winfo_width()
            if canvas_w > 120:
                self._last_col_widths = self._compute_col_widths(canvas_w)
                self._apply_column_widths(self._last_col_widths)
        except tk.TclError:
            pass

        for item in review_items:
            row_w = self._create_flat_row(item)
            self._rows.append(row_w)
            self._rows_by_id[item.resource.item_id] = row_w

        self._apply_filters()
        self._update_counters()
        self._refresh_export_button_label()
        self._refresh_button_states()
        self._review_canvas.yview_moveto(0.0)

    def _schedule_filter_refresh(self) -> None:
        if self._search_after_id is not None:
            try:
                self.parent.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
        self._search_after_id = self.parent.after(80, self._apply_filters)

    def _apply_filters(self) -> None:
        self._search_after_id = None
        if not self._rows:
            return

        show_skipped = bool(self._show_skipped_var.get())
        query = self._search_var.get().strip().lower()
        selected_section = self._section_filter_var.get().strip()

        # Remove any temporary no-match banner
        if self._empty_label is not None:
            try:
                self._empty_label.master.destroy()
            except tk.TclError:
                pass
            self._empty_label = None

        visible_idx = 0
        for row_w in self._rows:
            item = row_w.item
            res = item.resource
            cls = item.classification
            is_skipped = cls.decision == "skip"

            matches = True
            if is_skipped and not show_skipped:
                matches = False
            elif (
                selected_section
                and selected_section != ALL_SECTIONS_LABEL
                and (res.section_title or "").strip() != selected_section
            ):
                matches = False
            elif query:
                haystack = (
                    f"{row_w.full_title} {row_w.full_section} "
                    f"{res.file_hint} {cls.decision} {row_w.full_reason}"
                ).lower()
                if query not in haystack:
                    matches = False

            if not matches:
                row_w.frame.grid_forget()
                row_w.divider.grid_forget()
                continue

            row_w.base_bg = COLORS["row_bg"] if visible_idx % 2 == 0 else COLORS["row_alt"]
            self._apply_row_bg(row_w)
            grid_r = visible_idx * 2
            row_w.frame.grid(row=grid_r, column=0, sticky="ew")
            row_w.divider.grid(row=grid_r + 1, column=0, sticky="ew")
            visible_idx += 1

        if visible_idx == 0:
            holder = tk.Frame(self._table_body, bg=COLORS["bg_card"], bd=0)
            holder.grid(row=0, column=0, sticky="ew", pady=32, padx=16)
            holder.grid_columnconfigure(0, weight=1)
            self._empty_label = tk.Label(
                holder,
                text="No resources match the current search or section filter.",
                font=self.fonts.tk_row_meta,
                bg=COLORS["bg_card"],
                fg=COLORS["text_secondary"],
            )
            self._empty_label.grid(row=0, column=0)

        self._review_canvas.yview_moveto(0.0)
        self._table_body.update_idletasks()
        bbox = self._review_canvas.bbox("all")
        if bbox:
            self._review_canvas.configure(scrollregion=bbox)

    def _select_keep_only(self) -> None:
        for row_w in self._rows:
            row_w.item.selected = row_w.item.classification.decision == "keep"
            self._apply_row_bg(row_w)
        self._update_counters()
        self._refresh_export_button_label()
        self._refresh_button_states()

    def _select_keep_and_optional(self) -> None:
        for row_w in self._rows:
            row_w.item.selected = row_w.item.classification.decision in (
                "keep",
                "optional",
            )
            self._apply_row_bg(row_w)
        self._update_counters()
        self._refresh_export_button_label()
        self._refresh_button_states()

    def _select_all(self) -> None:
        for row_w in self._rows:
            row_w.item.selected = True
            self._apply_row_bg(row_w)
        self._update_counters()
        self._refresh_export_button_label()
        self._refresh_button_states()

    def _select_none(self) -> None:
        for row_w in self._rows:
            row_w.item.selected = False
            self._apply_row_bg(row_w)
        self._update_counters()
        self._refresh_export_button_label()
        self._refresh_button_states()

    def _update_counters(self) -> None:
        total_n = len(self._review_items)
        selected_n = sum(1 for item in self._review_items if item.selected)
        keep_n = sum(
            1 for item in self._review_items if item.classification.decision == "keep"
        )
        optional_n = sum(
            1
            for item in self._review_items
            if item.classification.decision == "optional"
        )
        skipped_n = sum(
            1 for item in self._review_items if item.classification.decision == "skip"
        )
        dup_n = sum(
            1
            for item in self._review_items
            if item.classification.category == "duplicate"
        )
        prefiltered_n = (
            len(self._outline.pre_filtered) if self._outline is not None else 0
        )

        self.pill_selected.configure(
            text=f"Selected: {selected_n} / {total_n}",
            fg_color=(COLORS["accent_badge_bg"] if selected_n > 0 else COLORS["bg_input"]),
            text_color=(COLORS["accent_badge_fg"] if selected_n > 0 else COLORS["text_primary"]),
        )
        self.pill_keep.configure(text=f"Keep: {keep_n}")
        self.pill_optional.configure(text=f"Optional: {optional_n}")
        self.pill_skipped.configure(text=f"Skipped: {skipped_n}")

        extra_parts: list[str] = []
        if dup_n > 0:
            extra_parts.append(f"{dup_n} duplicate{'s' if dup_n != 1 else ''}")
        if prefiltered_n > 0:
            extra_parts.append(f"{prefiltered_n} pre-filtered")
        self.extra_metrics_label.configure(
            text=("· " + " · ".join(extra_parts)) if extra_parts else ""
        )

    def _refresh_export_button_label(self) -> None:
        selected_n = sum(1 for item in self._review_items if item.selected)
        count_suffix = f" ({selected_n})" if selected_n > 0 else ""

        if self._download_only_var.get():
            text = f"Download Selected{count_suffix}"
        elif self._existing_notebook_url_var.get().strip():
            text = f"Append Selected{count_suffix}"
        else:
            text = (
                f"Export Selected ({selected_n})"
                if selected_n > 0
                else "Export Selected to NotebookLM"
            )
        self.export_btn.configure(text=text)

    def _refresh_button_states(self) -> None:
        has_selected = any(item.selected for item in self._review_items)
        can_export = (
            self._outline is not None
            and (has_selected or bool(self._include_topic_outline_var.get()))
            and not self._busy_running
        )
        style_button(
            self.scan_classify_btn,
            "primary",
            enabled=(self._has_api_key and not self._busy_running),
        )
        style_button(self.export_btn, "success", enabled=can_export)
        style_button(self.stop_btn, "danger", enabled=self._busy_running)
        style_button(
            self.resume_btn,
            "warning",
            enabled=(self._busy_running and self._held_active),
        )

    # ------------------------------------------------------------------
    # Public View Interface (Preserved 100% for VNSHelperApp)
    # ------------------------------------------------------------------

    def apply_settings_defaults(self, cfg: SolverConfig) -> None:
        """Apply updated exporter defaults from Settings only when those defaults change."""
        new_defaults = (
            cfg.exporter_include_topic_outline,
            cfg.exporter_delete_after_upload,
            cfg.exporter_default_prompt_preset,
        )
        if new_defaults == self._last_applied_defaults:
            return
        self._last_applied_defaults = new_defaults
        if self._outline is None:
            self._include_topic_outline_var.set(cfg.exporter_include_topic_outline)
            self._delete_after_upload_var.set(cfg.exporter_delete_after_upload)
            self._prompt_preset_label_var.set(
                get_preset_label(cfg.exporter_default_prompt_preset)
            )
            self._on_prompt_preset_changed(self._prompt_preset_label_var.get())
            self._update_options_summary()

    def set_api_key_warning_visible(self, visible: bool) -> None:
        self._has_api_key = not visible
        if visible:
            self.api_warn_frame.grid()
        else:
            self.api_warn_frame.grid_remove()
        self._refresh_button_states()
        self.parent.after_idle(self.splitter.relayout)

    def set_scanning_tabs_state(self, scanning: bool) -> None:
        self.scan_tabs_btn.configure(text=("Scanning..." if scanning else "Scan Tabs"))
        style_button(self.scan_tabs_btn, "secondary", enabled=not scanning)

    def set_course_tabs(self, tabs: list[TabInfo]) -> None:
        """Populate the open VNS course tab dropdown while preserving Active Tab."""
        previous_url = self._tab_label_to_url.get(self._course_tab_var.get())
        self._tab_label_to_url = {ACTIVE_TAB_LABEL: None}
        labels: list[str] = [ACTIVE_TAB_LABEL]

        selected_label = ACTIVE_TAB_LABEL
        for tab in tabs:
            short_title = tab.title if len(tab.title) <= 92 else tab.title[:89] + "…"
            label = f"{tab.index}. {short_title}"
            while label in self._tab_label_to_url:
                label += " "
            self._tab_label_to_url[label] = tab.url
            labels.append(label)
            if previous_url and tab.url == previous_url:
                selected_label = label

        if previous_url is None and len(tabs) == 1:
            selected_label = labels[1]

        self.course_tab_menu.configure(values=labels)
        self._course_tab_var.set(selected_label)

    def get_selected_course_url(self) -> str | None:
        """Return the selected course URL, or None for Active Tab."""
        return self._tab_label_to_url.get(self._course_tab_var.get())

    def get_outline(self) -> CourseOutline | None:
        return self._outline

    def get_selected_items(self) -> list[ExportCandidateItem]:
        return [item for item in self._review_items if item.selected]

    def get_lecture_topic_sections(self) -> set[int]:
        return set(self._lecture_topic_sections)

    def get_notebook_title(self) -> str:
        return self._notebook_title_var.get().strip()

    def get_existing_notebook_url(self) -> str:
        return self._existing_notebook_url_var.get().strip()

    def is_include_topic_outline(self) -> bool:
        return bool(self._include_topic_outline_var.get())

    def is_download_only(self) -> bool:
        return bool(self._download_only_var.get())

    def is_delete_after_upload(self) -> bool:
        return bool(self._delete_after_upload_var.get())

    def get_prompt_preset_key(self) -> str:
        return get_preset_key_from_label(self._prompt_preset_label_var.get())

    def get_resolved_starter_prompt(self) -> str | None:
        key = self.get_prompt_preset_key()
        lang = self._outline.detected_language if self._outline is not None else "uk"
        custom_text = ""
        if key == "custom":
            custom_text = self.prompt_textbox.get("1.0", "end-1c")
        return resolve_starter_prompt(key, language=lang, custom_text=custom_text)

    def set_last_course_dir(self, path: Path | None) -> None:
        self._last_course_dir = path

    def get_last_course_dir(self) -> Path | None:
        return self._last_course_dir

    def set_status_text(self, status_text: str, running: bool) -> None:
        dot_color = COLORS["text_muted"]
        text_color = COLORS["text_secondary"]
        lower = status_text.lower()
        if "[hold]" in lower:
            dot_color = COLORS["warning_fg"]
            text_color = COLORS["warning_fg"]
        elif "error" in lower or "failed" in lower:
            dot_color = COLORS["danger_fg"]
            text_color = COLORS["danger_fg"]
        elif "completed" in lower or "ready" in lower or "downloaded" in lower:
            dot_color = COLORS["success_fg"]
            text_color = COLORS["text_primary"]
        elif "aborted" in lower or "stopping" in lower:
            dot_color = COLORS["warning_fg"]
            text_color = COLORS["warning_fg"]
        elif running:
            dot_color = COLORS["accent"]
            text_color = COLORS["text_primary"]

        self.status_dot.configure(text_color=dot_color)
        self.status_label.configure(text=status_text, text_color=text_color)
        self._update_progress_bar(status_text, running)

    def _update_progress_bar(self, status_text: str, running: bool) -> None:
        if not running:
            if self._progress_mode == "indeterminate":
                try:
                    self.progress_bar.stop()
                except tk.TclError:
                    pass
            self._progress_mode = "idle"
            self.progress_bar.grid_remove()
            return

        self.progress_bar.grid()
        match = _FRACTION_RE.search(status_text)
        if match:
            num, den = int(match.group(1)), int(match.group(2))
            if den > 0 and 0 <= num <= den:
                if self._progress_mode == "indeterminate":
                    try:
                        self.progress_bar.stop()
                    except tk.TclError:
                        pass
                if self._progress_mode != "determinate":
                    self.progress_bar.configure(mode="determinate")
                    self._progress_mode = "determinate"
                self.progress_bar.set(max(0.0, min(1.0, num / den)))
                return

        if self._progress_mode != "indeterminate":
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.start()
            self._progress_mode = "indeterminate"

    def update_control_states(
        self,
        *,
        has_api_key: bool,
        running: bool,
        held_active: bool,
    ) -> None:
        self._has_api_key = has_api_key
        self._busy_running = running
        self._held_active = held_active
        self._refresh_button_states()
