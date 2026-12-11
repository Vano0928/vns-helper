"""Lecture Exporter tab: course tab discovery, classification review table, and NotebookLM export."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tkinter as tk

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
from vns_helper.ui.components import LiveLogPanel, VerticalSplitter
from vns_helper.ui.theme import (
    COLORS,
    EXPORTER_DECISION_BADGES,
    FORMAT_BADGES,
    AppFonts,
)

ACTIVE_TAB_LABEL = "Active Tab (last focused Chrome tab)"


class LectureExporterTab:
    """Builds and manages all widgets inside the 'Lecture Exporter' tab."""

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
        self._show_skipped_var = tk.BooleanVar(value=True)
        self._prompt_preview_visible = False
        self._custom_prompt_buffer = ""
        self._last_prompt_preset_key = initial_config.exporter_default_prompt_preset
        self._last_applied_defaults = (
            initial_config.exporter_include_topic_outline,
            initial_config.exporter_delete_after_upload,
            initial_config.exporter_default_prompt_preset,
        )

        # Scan state
        self._outline: CourseOutline | None = None
        self._review_items: list[ExportCandidateItem] = []
        self._lecture_topic_sections: set[int] = set()
        self._item_vars: dict[str, tk.BooleanVar] = {}
        self._row_frames: list[tuple[ExportCandidateItem, ctk.CTkFrame]] = []
        self._last_course_dir: Path | None = None
        self._busy_running = False
        self._held_active = False
        self._has_api_key = bool(initial_config.api_key)

        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)

        tab_bg = "#2B2B2B" if ctk.get_appearance_mode().lower() == "dark" else "#DBDBDB"
        self.splitter = VerticalSplitter(parent, bg_color=tab_bg)
        self.splitter.grid(row=0, column=0, sticky="nsew", padx=0, pady=(4, 4))

        controls_slot = self.splitter.add_pane(weight=0.34, min_height=225, padx=6)
        review_slot = self.splitter.add_pane(weight=0.40, min_height=155, padx=6)
        log_slot = self.splitter.add_pane(weight=0.26, min_height=110, padx=6)

        self._build_controls_card(
            container=controls_slot,
            on_scan_tabs=on_scan_tabs,
            on_scan_classify=on_scan_classify,
            on_export_selected=on_export_selected,
            on_resume_hold=on_resume_hold,
            on_stop=on_stop,
            on_open_folder=on_open_folder,
            on_open_settings=on_open_settings,
        )
        self._build_review_table_card(review_slot)

        self.log_panel = LiveLogPanel(log_slot, fonts)
        self.log_panel.grid(row=0, column=0, sticky="nsew")

        self._existing_notebook_url_var.trace_add(
            "write", lambda *_: self._refresh_export_button_label()
        )
        self._on_prompt_preset_changed(self._prompt_preset_label_var.get())
        self._refresh_export_button_label()

    # ------------------------------------------------------------------
    # Top Controls Card (Source Bar + Destination/Options + Action Row)
    # ------------------------------------------------------------------

    def _build_controls_card(
        self,
        *,
        container: tk.Frame,
        on_scan_tabs: Callable[[], None],
        on_scan_classify: Callable[[], None],
        on_export_selected: Callable[[], None],
        on_resume_hold: Callable[[], None],
        on_stop: Callable[[], None],
        on_open_folder: Callable[[], None],
        on_open_settings: Callable[[], None],
    ) -> None:
        card = ctk.CTkFrame(
            container,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
        )
        card.grid(row=0, column=0, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(1, weight=1)

        # Row 0: Source Bar
        source_row = ctk.CTkFrame(card, fg_color="transparent")
        source_row.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        source_row.grid_columnconfigure(2, weight=1)

        ctk.CTkLabel(
            source_row,
            text="VNS Course",
            font=self.fonts.section,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))

        self.scan_tabs_btn = ctk.CTkButton(
            source_row,
            text="Scan Open Tabs",
            font=self.fonts.small,
            height=32,
            width=120,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=on_scan_tabs,
        )
        self.scan_tabs_btn.grid(row=0, column=1, padx=(0, 8))

        self.course_tab_menu = ctk.CTkOptionMenu(
            source_row,
            values=[ACTIVE_TAB_LABEL],
            variable=self._course_tab_var,
            font=self.fonts.body,
            height=32,
            dynamic_resizing=False,
        )
        self.course_tab_menu.grid(row=0, column=2, sticky="ew", padx=(0, 8))

        self.scan_classify_btn = ctk.CTkButton(
            source_row,
            text="Scan & Classify",
            font=self.fonts.body_bold,
            height=32,
            width=148,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            command=on_scan_classify,
        )
        self.scan_classify_btn.grid(row=0, column=3, padx=(0, 12))

        self.status_label = ctk.CTkLabel(
            source_row,
            text="● Idle",
            font=self.fonts.body_bold,
            text_color=COLORS["text_muted"],
        )
        self.status_label.grid(row=0, column=4, sticky="e")

        # Row 1: Destination & Options Subcard
        opts_card = ctk.CTkFrame(
            card,
            fg_color=COLORS["bg_subcard"],
            corner_radius=10,
            border_width=1,
            border_color=COLORS["border"],
        )
        opts_card.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 8))
        opts_card.grid_columnconfigure(1, weight=1)
        opts_card.grid_columnconfigure(3, weight=1)

        # Sub-row 0: Notebook Title + Existing Notebook URL
        ctk.CTkLabel(
            opts_card,
            text="Notebook Title",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=(10, 6), pady=(8, 4))

        self.notebook_title_entry = ctk.CTkEntry(
            opts_card,
            textvariable=self._notebook_title_var,
            font=self.fonts.body,
            placeholder_text="Auto-filled after course scan...",
            height=30,
        )
        self.notebook_title_entry.grid(
            row=0, column=1, sticky="ew", padx=(0, 12), pady=(8, 4)
        )

        ctk.CTkLabel(
            opts_card,
            text="Existing Notebook URL",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=2, sticky="w", padx=(4, 6), pady=(8, 4))

        self.existing_url_entry = ctk.CTkEntry(
            opts_card,
            textvariable=self._existing_notebook_url_var,
            font=self.fonts.mono_small,
            placeholder_text="Optional — paste notebooklm.google.com/notebook/... to append",
            height=30,
        )
        self.existing_url_entry.grid(
            row=0, column=3, sticky="ew", padx=(0, 10), pady=(8, 4)
        )

        # Sub-row 1: Checkboxes + Starter Prompt Preset
        checks_row = ctk.CTkFrame(opts_card, fg_color="transparent")
        checks_row.grid(
            row=1, column=0, columnspan=4, sticky="ew", padx=10, pady=(2, 6)
        )
        checks_row.grid_columnconfigure(3, weight=1)

        self.topic_outline_cb = ctk.CTkCheckBox(
            checks_row,
            text="Include Topic Questions (.md)",
            variable=self._include_topic_outline_var,
            font=self.fonts.small,
            checkbox_width=18,
            checkbox_height=18,
            command=self._refresh_button_states,
        )
        self.topic_outline_cb.grid(row=0, column=0, sticky="w", padx=(0, 14))

        self.download_only_cb = ctk.CTkCheckBox(
            checks_row,
            text="Download Only",
            variable=self._download_only_var,
            font=self.fonts.small,
            checkbox_width=18,
            checkbox_height=18,
            command=self._refresh_export_button_label,
        )
        self.download_only_cb.grid(row=0, column=1, sticky="w", padx=(0, 14))

        self.delete_after_cb = ctk.CTkCheckBox(
            checks_row,
            text="Delete local files after upload",
            variable=self._delete_after_upload_var,
            font=self.fonts.small,
            checkbox_width=18,
            checkbox_height=18,
        )
        self.delete_after_cb.grid(row=0, column=2, sticky="w", padx=(0, 14))

        prompt_box = ctk.CTkFrame(checks_row, fg_color="transparent")
        prompt_box.grid(row=0, column=3, sticky="e")

        ctk.CTkLabel(
            prompt_box,
            text="Starter Prompt:",
            font=self.fonts.small,
            text_color=COLORS["text_muted"],
        ).pack(side="left", padx=(0, 6))

        self.prompt_preset_menu = ctk.CTkOptionMenu(
            prompt_box,
            values=list(PRESET_LABELS),
            variable=self._prompt_preset_label_var,
            font=self.fonts.small,
            width=210,
            height=28,
            command=self._on_prompt_preset_changed,
        )
        self.prompt_preset_menu.pack(side="left", padx=(0, 6))

        self.preview_prompt_btn = ctk.CTkButton(
            prompt_box,
            text="Preview",
            font=self.fonts.small,
            width=66,
            height=28,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=self._toggle_prompt_preview,
        )
        self.preview_prompt_btn.pack(side="left")

        # Sub-row 2: Expandable Custom / Preview Prompt Textbox (hidden unless Custom or Preview toggled)
        self.prompt_editor_frame = ctk.CTkFrame(opts_card, fg_color="transparent")
        self.prompt_editor_frame.grid_columnconfigure(0, weight=1)

        self.prompt_editor_label = ctk.CTkLabel(
            self.prompt_editor_frame,
            text="",
            font=self.fonts.small,
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self.prompt_editor_label.grid(
            row=0, column=0, sticky="w", padx=(0, 0), pady=(0, 2)
        )

        self.prompt_textbox = ctk.CTkTextbox(
            self.prompt_editor_frame,
            font=self.fonts.small,
            fg_color=COLORS["bg_console"],
            text_color="#E2E8F0",
            corner_radius=6,
            border_width=1,
            border_color=COLORS["border"],
            height=54,
            wrap="word",
        )
        self.prompt_textbox.grid(row=1, column=0, sticky="ew")

        # Row 2: Action Buttons Row
        action_row = ctk.CTkFrame(card, fg_color="transparent")
        action_row.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 10))
        action_row.grid_columnconfigure(4, weight=1)

        self.export_btn = ctk.CTkButton(
            action_row,
            text="Export Selected to NotebookLM",
            font=self.fonts.body_bold,
            height=34,
            width=235,
            fg_color=COLORS["success"],
            hover_color=("#166534", "#16A34A"),
            text_color=("#FFFFFF", "#052E16"),
            state="disabled",
            command=on_export_selected,
        )
        self.export_btn.grid(row=0, column=0, padx=(0, 8))

        self.resume_btn = ctk.CTkButton(
            action_row,
            text="↻  Resume",
            font=self.fonts.body_bold,
            height=34,
            width=110,
            fg_color=COLORS["hold_btn"],
            hover_color=COLORS["hold_btn_hover"],
            text_color=("#FFFFFF", "#0F172A"),
            state="disabled",
            command=on_resume_hold,
        )
        self.resume_btn.grid(row=0, column=1, padx=(0, 8))

        self.stop_btn = ctk.CTkButton(
            action_row,
            text="■  Stop",
            font=self.fonts.body_bold,
            height=34,
            width=96,
            fg_color=COLORS["danger"],
            hover_color=COLORS["danger_hover"],
            state="disabled",
            command=on_stop,
        )
        self.stop_btn.grid(row=0, column=2, padx=(0, 8))

        self.open_folder_btn = ctk.CTkButton(
            action_row,
            text="Open Folder",
            font=self.fonts.small,
            height=34,
            width=108,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=on_open_folder,
        )
        self.open_folder_btn.grid(row=0, column=3, padx=(0, 8))

        # Missing API key inline warning
        self.api_warn_frame = ctk.CTkFrame(action_row, fg_color="transparent")
        self.api_warn_frame.grid(row=0, column=4, sticky="e")

        ctk.CTkLabel(
            self.api_warn_frame,
            text="⚠ GEMINI_API_KEY is empty",
            font=self.fonts.small,
            text_color=COLORS["danger"],
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            self.api_warn_frame,
            text="Configure in Settings",
            font=self.fonts.small,
            height=28,
            width=140,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=on_open_settings,
        ).pack(side="left")

    # ------------------------------------------------------------------
    # Middle Card: Classification Review Table
    # ------------------------------------------------------------------

    def _build_review_table_card(self, container: tk.Frame) -> None:
        card = ctk.CTkFrame(
            container,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
        )
        card.grid(row=0, column=0, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(2, weight=1)

        # Header with counters, quick selection buttons, and Show Skipped toggle
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            header,
            text="Course Resources Review",
            font=self.fonts.section,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 12))

        self.counters_label = ctk.CTkLabel(
            header,
            text="Selected: 0  |  Optional: 0  |  Skipped: 0",
            font=self.fonts.small,
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self.counters_label.grid(row=0, column=1, sticky="w")

        quick_bar = ctk.CTkFrame(header, fg_color="transparent")
        quick_bar.grid(row=0, column=2, sticky="e")

        for label, btn_width, handler in (
            ("Select Keep Only", 112, self._select_keep_only),
            ("Select Keep + Optional", 148, self._select_keep_and_optional),
            ("Select All", 76, self._select_all),
            ("Select None", 84, self._select_none),
        ):
            ctk.CTkButton(
                quick_bar,
                text=label,
                font=self.fonts.small,
                height=26,
                width=btn_width,
                fg_color=COLORS["neutral_btn"],
                hover_color=COLORS["neutral_btn_hover"],
                command=handler,
            ).pack(side="left", padx=(0, 5))

        self.show_skipped_cb = ctk.CTkCheckBox(
            quick_bar,
            text="Show Skipped",
            variable=self._show_skipped_var,
            font=self.fonts.small,
            checkbox_width=16,
            checkbox_height=16,
            command=self._apply_skipped_filter,
        )
        self.show_skipped_cb.pack(side="left", padx=(6, 0))

        # Column Header Bar
        col_headers = ctk.CTkFrame(
            card,
            fg_color=COLORS["bg_subcard"],
            corner_radius=6,
            height=28,
        )
        col_headers.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 2))
        self._configure_review_row_grid(col_headers)

        for col_idx, col_title in enumerate(
            ("Sel", "Fmt", "Resource Title", "Section", "Status", "AI Reason")
        ):
            ctk.CTkLabel(
                col_headers,
                text=col_title,
                font=self.fonts.body_bold,
                text_color=COLORS["text_muted"],
                anchor="w",
            ).grid(row=0, column=col_idx, sticky="w", padx=6, pady=4)

        # Scrollable Review Table Body
        self.review_scroll = ctk.CTkScrollableFrame(
            card,
            fg_color=COLORS["bg_subcard"],
            corner_radius=8,
            border_width=1,
            border_color=COLORS["border"],
            height=40,
        )
        self.review_scroll.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 10))
        self.review_scroll.grid_columnconfigure(0, weight=1)

        self._render_empty_review_placeholder()

    @staticmethod
    def _configure_review_row_grid(frame: ctk.CTkFrame) -> None:
        frame.grid_columnconfigure(0, minsize=38)
        frame.grid_columnconfigure(1, minsize=62)
        frame.grid_columnconfigure(2, weight=4, minsize=220)
        frame.grid_columnconfigure(3, weight=2, minsize=140)
        frame.grid_columnconfigure(4, minsize=94)
        frame.grid_columnconfigure(5, weight=3, minsize=180)

    def _render_empty_review_placeholder(self, text: str | None = None) -> None:
        for child in self.review_scroll.winfo_children():
            child.destroy()
        self._row_frames.clear()
        ctk.CTkLabel(
            self.review_scroll,
            text=text
            or (
                "Open a VNS course page in Chrome, pick it above (or use Active Tab), "
                "and click 'Scan & Classify' to review lecture materials before exporting."
            ),
            font=self.fonts.small,
            text_color=COLORS["text_muted"],
        ).grid(row=0, column=0, pady=28, padx=12)

    # ------------------------------------------------------------------
    # Prompt Editor / Preview Helpers
    # ------------------------------------------------------------------

    def _on_prompt_preset_changed(self, selected_label: str) -> None:
        if self._last_prompt_preset_key == "custom":
            self._custom_prompt_buffer = self.prompt_textbox.get("1.0", "end-1c")

        key = get_preset_key_from_label(selected_label)
        self._last_prompt_preset_key = key

        if key == "custom":
            self._prompt_preview_visible = True
            self.preview_prompt_btn.configure(state="disabled", text="Custom")
            self.prompt_editor_label.configure(
                text="Custom NotebookLM Starter Prompt (sent automatically after uploads finish):"
            )
            self.prompt_textbox.configure(state="normal")
            self.prompt_textbox.delete("1.0", "end")
            if self._custom_prompt_buffer:
                self.prompt_textbox.insert("1.0", self._custom_prompt_buffer)
            self.prompt_editor_frame.grid(
                row=2, column=0, columnspan=4, sticky="ew", padx=10, pady=(0, 8)
            )
        elif key == "none":
            self._prompt_preview_visible = False
            self.preview_prompt_btn.configure(state="disabled", text="Preview")
            self.prompt_editor_frame.grid_forget()
        else:
            self.preview_prompt_btn.configure(
                state="normal",
                text=("Hide" if self._prompt_preview_visible else "Preview"),
            )
            if self._prompt_preview_visible:
                self._populate_readonly_prompt_preview(key)
                self.prompt_editor_frame.grid(
                    row=2, column=0, columnspan=4, sticky="ew", padx=10, pady=(0, 8)
                )
            else:
                self.prompt_editor_frame.grid_forget()

    def _toggle_prompt_preview(self) -> None:
        key = self.get_prompt_preset_key()
        if key in ("custom", "none"):
            return
        self._prompt_preview_visible = not self._prompt_preview_visible
        self._on_prompt_preset_changed(self._prompt_preset_label_var.get())

    def _populate_readonly_prompt_preview(self, preset_key: str) -> None:
        lang = self._outline.detected_language if self._outline is not None else "uk"
        preview = resolve_starter_prompt(preset_key, language=lang) or ""
        lang_tag = "Ukrainian" if lang == "uk" else "English"
        self.prompt_editor_label.configure(
            text=f"Starter Prompt Preview ({get_preset_label(preset_key)} • {lang_tag}):"
        )
        self.prompt_textbox.configure(state="normal")
        self.prompt_textbox.delete("1.0", "end")
        self.prompt_textbox.insert("1.0", preview)
        self.prompt_textbox.configure(state="disabled")

    # ------------------------------------------------------------------
    # Review Table Population & Quick Selection Actions
    # ------------------------------------------------------------------

    def set_scan_results(
        self,
        outline: CourseOutline,
        review_items: list[ExportCandidateItem],
        lecture_topic_sections: set[int],
        existing_manifest: CourseManifest | None = None,
    ) -> None:
        """Populate the review table after Stage 1–3 classification completes."""
        self._outline = outline
        self._review_items = review_items
        self._lecture_topic_sections = set(lecture_topic_sections)
        self._item_vars.clear()
        self._row_frames.clear()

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

        # Refresh prompt preview language if preview is currently expanded.
        if self._prompt_preview_visible and self.get_prompt_preset_key() not in (
            "custom",
            "none",
        ):
            self._populate_readonly_prompt_preview(self.get_prompt_preset_key())

        for child in self.review_scroll.winfo_children():
            child.destroy()

        if not review_items:
            self._render_empty_review_placeholder(
                "No downloadable candidate resources were found on this course page."
            )
            self._update_counters()
            self._refresh_button_states()
            return

        for idx, item in enumerate(review_items):
            res = item.resource
            cls = item.classification
            var = tk.BooleanVar(value=item.selected)
            self._item_vars[res.item_id] = var

            row_frame = ctk.CTkFrame(
                self.review_scroll,
                fg_color=COLORS["bg_card"],
                corner_radius=6,
            )
            self._configure_review_row_grid(row_frame)

            cb = ctk.CTkCheckBox(
                row_frame,
                text="",
                variable=var,
                width=22,
                checkbox_width=18,
                checkbox_height=18,
                command=lambda iid=res.item_id: self._on_row_checkbox_toggled(iid),
            )
            cb.grid(row=0, column=0, sticky="w", padx=(8, 2), pady=5)

            fmt_label, fmt_fg, fmt_bg = FORMAT_BADGES.get(
                (res.file_hint or "unknown").lower(),
                (
                    (res.file_hint or "FILE").upper()[:6],
                    ("#475569", "#CBD5E1"),
                    ("#E2E8F0", "#1E293B"),
                ),
            )
            ctk.CTkLabel(
                row_frame,
                text=fmt_label,
                font=self.fonts.mono_small,
                text_color=fmt_fg,
                fg_color=fmt_bg,
                corner_radius=5,
                padx=6,
                pady=1,
            ).grid(row=0, column=1, sticky="w", padx=6, pady=5)

            title_text = (
                f"[{res.parent_folder}] {res.title}" if res.parent_folder else res.title
            )
            if item.already_uploaded:
                title_text = f"{title_text}  [Uploaded]"
            if len(title_text) > 74:
                title_text = title_text[:71] + "..."
            ctk.CTkLabel(
                row_frame,
                text=title_text,
                font=self.fonts.body,
                text_color=COLORS["text_primary"],
                anchor="w",
                justify="left",
            ).grid(row=0, column=2, sticky="w", padx=6, pady=5)

            sec_display = res.section_title
            if len(sec_display) > 36:
                sec_display = sec_display[:33] + "..."
            ctk.CTkLabel(
                row_frame,
                text=sec_display,
                font=self.fonts.small,
                text_color=COLORS["text_muted"],
                anchor="w",
                justify="left",
            ).grid(row=0, column=3, sticky="w", padx=6, pady=5)

            badge_key = "duplicate" if cls.category == "duplicate" else cls.decision
            badge_text, badge_fg, badge_bg = EXPORTER_DECISION_BADGES.get(
                badge_key, EXPORTER_DECISION_BADGES["skip"]
            )
            ctk.CTkLabel(
                row_frame,
                text=badge_text,
                font=self.fonts.small,
                text_color=badge_fg,
                fg_color=badge_bg,
                corner_radius=6,
                padx=8,
                pady=1,
            ).grid(row=0, column=4, sticky="w", padx=6, pady=5)

            reason_text = cls.reason or ""
            if cls.category == "duplicate" and item.duplicate_of_title:
                dup_short = (
                    item.duplicate_of_title
                    if len(item.duplicate_of_title) <= 32
                    else item.duplicate_of_title[:29] + "..."
                )
                reason_text = (
                    f"{reason_text} (dup of {dup_short})"
                    if reason_text
                    else f"Duplicate of {dup_short}"
                )
            if len(reason_text) > 62:
                reason_text = reason_text[:59] + "..."
            ctk.CTkLabel(
                row_frame,
                text=reason_text,
                font=self.fonts.small,
                text_color=COLORS["text_muted"],
                anchor="w",
                justify="left",
            ).grid(row=0, column=5, sticky="w", padx=6, pady=5)

            self._row_frames.append((item, row_frame))

        self._apply_skipped_filter()
        self._update_counters()
        self._refresh_button_states()

    def _apply_skipped_filter(self) -> None:
        show_skipped = bool(self._show_skipped_var.get())
        visible_row = 0
        for item, frame in self._row_frames:
            is_skipped = item.classification.decision == "skip"
            if is_skipped and not show_skipped:
                frame.grid_forget()
            else:
                frame.grid(row=visible_row, column=0, sticky="ew", padx=2, pady=2)
                visible_row += 1

    def _on_row_checkbox_toggled(self, item_id: str) -> None:
        var = self._item_vars.get(item_id)
        if var is None:
            return
        for item in self._review_items:
            if item.resource.item_id == item_id:
                item.selected = bool(var.get())
                break
        self._update_counters()
        self._refresh_button_states()

    def _select_keep_only(self) -> None:
        for item in self._review_items:
            sel = item.classification.decision == "keep"
            item.selected = sel
            if item.resource.item_id in self._item_vars:
                self._item_vars[item.resource.item_id].set(sel)
        self._update_counters()
        self._refresh_button_states()

    def _select_keep_and_optional(self) -> None:
        for item in self._review_items:
            sel = item.classification.decision in ("keep", "optional")
            item.selected = sel
            if item.resource.item_id in self._item_vars:
                self._item_vars[item.resource.item_id].set(sel)
        self._update_counters()
        self._refresh_button_states()

    def _select_all(self) -> None:
        for item in self._review_items:
            item.selected = True
            if item.resource.item_id in self._item_vars:
                self._item_vars[item.resource.item_id].set(True)
        self._update_counters()
        self._refresh_button_states()

    def _select_none(self) -> None:
        for item in self._review_items:
            item.selected = False
            if item.resource.item_id in self._item_vars:
                self._item_vars[item.resource.item_id].set(False)
        self._update_counters()
        self._refresh_button_states()

    def _update_counters(self) -> None:
        selected_n = sum(1 for item in self._review_items if item.selected)
        optional_n = sum(
            1
            for item in self._review_items
            if item.classification.decision == "optional"
        )
        skipped_n = sum(
            1 for item in self._review_items if item.classification.decision == "skip"
        )
        self.counters_label.configure(
            text=f"Selected: {selected_n}  |  Optional: {optional_n}  |  Skipped: {skipped_n}"
        )

    def _refresh_export_button_label(self) -> None:
        if self._download_only_var.get():
            self.export_btn.configure(text="Download Selected")
        elif self._existing_notebook_url_var.get().strip():
            self.export_btn.configure(text="Append Selected to NotebookLM")
        else:
            self.export_btn.configure(text="Export Selected to NotebookLM")

    def _refresh_button_states(self) -> None:
        has_selected = any(item.selected for item in self._review_items)
        can_export = (
            self._outline is not None
            and (has_selected or bool(self._include_topic_outline_var.get()))
            and not self._busy_running
        )
        self.scan_classify_btn.configure(
            state=(
                "normal"
                if (self._has_api_key and not self._busy_running)
                else "disabled"
            )
        )
        self.export_btn.configure(state=("normal" if can_export else "disabled"))
        self.stop_btn.configure(state=("normal" if self._busy_running else "disabled"))
        self.resume_btn.configure(
            state=(
                "normal" if (self._busy_running and self._held_active) else "disabled"
            )
        )

    # ------------------------------------------------------------------
    # Public View Interface
    # ------------------------------------------------------------------

    def apply_settings_defaults(self, cfg: SolverConfig) -> None:
        """Apply updated exporter defaults from Settings only when those defaults actually change."""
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

    def set_api_key_warning_visible(self, visible: bool) -> None:
        self._has_api_key = not visible
        if visible:
            self.api_warn_frame.grid()
        else:
            self.api_warn_frame.grid_remove()
        self._refresh_button_states()

    def set_scanning_tabs_state(self, scanning: bool) -> None:
        self.scan_tabs_btn.configure(
            state=("disabled" if scanning else "normal"),
            text=("Scanning..." if scanning else "Scan Open Tabs"),
        )

    def set_course_tabs(self, tabs: list[TabInfo]) -> None:
        """Populate the open VNS course tab dropdown while preserving Active Tab."""
        previous_url = self._tab_label_to_url.get(self._course_tab_var.get())
        self._tab_label_to_url = {ACTIVE_TAB_LABEL: None}
        labels: list[str] = [ACTIVE_TAB_LABEL]

        selected_label = ACTIVE_TAB_LABEL
        for tab in tabs:
            short_title = tab.title if len(tab.title) <= 58 else tab.title[:55] + "..."
            label = f"{tab.index}. {short_title}"
            while label in self._tab_label_to_url:
                label += " "
            self._tab_label_to_url[label] = tab.url
            labels.append(label)
            if previous_url and tab.url == previous_url:
                selected_label = label

        # If exactly one course tab is open and user was on Active Tab, keep Active Tab available
        # and auto-select the detected course tab for convenience.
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
        color = COLORS["text_muted"]
        lower = status_text.lower()
        if "[hold]" in lower:
            color = COLORS["warning"]
        elif "error" in lower or "failed" in lower:
            color = COLORS["danger"]
        elif "completed" in lower or "ready" in lower or "downloaded" in lower:
            color = COLORS["success"]
        elif "aborted" in lower or "stopping" in lower:
            color = COLORS["warning"]
        elif running:
            color = COLORS["accent"]
        self.status_label.configure(text=f"● {status_text}", text_color=color)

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
