"""Settings tab: centered cool-slate cards, human-readable labels, folder browser,
unified neutral inputs, and pinned sticky `.env` save footer.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from vns_helper.config import (
    DEFAULT_ENV_EXAMPLE_PATH,
    DEFAULT_ENV_PATH,
    MODEL_PRESETS,
    PROJECT_DIR,
    SolverConfig,
    load_env_settings,
    sanitize_model_name,
    sanitize_prompt_preset,
    save_env_settings,
)
from vns_helper.exporter.prompts import (
    PRESET_LABELS,
    get_preset_key_from_label,
    get_preset_label,
)
from vns_helper.ui.components.scrolling import bind_scrollable_canvas
from vns_helper.ui.theme import (
    COLORS,
    RADIUS_CARD,
    RADIUS_CONTROL,
    AppFonts,
    bind_focus_border,
    combobox_kwargs,
    entry_kwargs,
    make_combobox_clickable,
    style_button,
)

_MAX_CONTENT_WIDTH = 850
_LABEL_COL_WIDTH = 225


class SettingsTab:
    """Builds and manages the '.env' Settings tab with a sticky save footer."""

    def __init__(
        self,
        parent: ctk.CTkFrame,
        fonts: AppFonts,
        initial_config: SolverConfig,
        *,
        on_test_cdp: Callable[[], None],
        on_settings_changed: Callable[[], None],
        on_log: Callable[[str, str], None],
    ) -> None:
        self.parent = parent
        self.fonts = fonts
        self._on_settings_changed = on_settings_changed
        self._on_log = on_log

        self._show_api_key = False
        self._loading_vars = False
        self._saved_reset_after_id: str | None = None

        self.api_key_var = tk.StringVar(value=initial_config.api_key)
        self.model_var = tk.StringVar(value=initial_config.model_name)
        self.enable_reasoning_var = tk.BooleanVar(value=initial_config.enable_reasoning)
        self.cdp_url_var = tk.StringVar(value=initial_config.cdp_url)
        self.exporter_download_dir_var = tk.StringVar(
            value=initial_config.exporter_download_dir
        )
        self.exporter_batch_size_var = tk.StringVar(
            value=str(initial_config.exporter_upload_batch_size)
        )
        self.exporter_upload_timeout_var = tk.StringVar(
            value=str(initial_config.exporter_upload_timeout_sec)
        )
        self.exporter_include_outline_var = tk.BooleanVar(
            value=initial_config.exporter_include_topic_outline
        )
        self.exporter_convert_pptx_var = tk.BooleanVar(
            value=initial_config.exporter_convert_pptx
        )
        self.exporter_delete_after_var = tk.BooleanVar(
            value=initial_config.exporter_delete_after_upload
        )
        self.exporter_prompt_preset_var = tk.StringVar(
            value=get_preset_label(initial_config.exporter_default_prompt_preset)
        )

        self._saved_snapshot = self._current_snapshot()

        self._build_layout(on_test_cdp)
        self._bind_traces()
        self.refresh_indicators()
        self._update_dirty_indicator()

    # ------------------------------------------------------------------
    # Shell Layout (Scrollable Centered Container + Sticky Save Footer)
    # ------------------------------------------------------------------

    def _build_layout(self, on_test_cdp: Callable[[], None]) -> None:
        self.parent.configure(fg_color=COLORS["bg_app"])
        self.parent.grid_columnconfigure(0, weight=1)
        self.parent.grid_rowconfigure(0, weight=1)
        self.parent.grid_rowconfigure(1, weight=0)

        # Row 0: Scrollable viewport on #0F1117
        scroll_wrap = tk.Frame(
            self.parent, bg=COLORS["bg_app"], bd=0, highlightthickness=0
        )
        scroll_wrap.grid(row=0, column=0, sticky="nsew")
        scroll_wrap.grid_columnconfigure(0, weight=1)
        scroll_wrap.grid_rowconfigure(0, weight=1)

        self._canvas = tk.Canvas(
            scroll_wrap,
            bg=COLORS["bg_app"],
            bd=0,
            highlightthickness=0,
            relief="flat",
        )
        self._canvas.grid(row=0, column=0, sticky="nsew")

        self._scrollbar = ctk.CTkScrollbar(
            scroll_wrap,
            orientation="vertical",
            width=14,
            fg_color=COLORS["bg_app"],
            button_color=COLORS["border"],
            button_hover_color=COLORS["text_muted"],
            command=self._canvas.yview,
        )
        self._scrollbar.grid(row=0, column=1, sticky="ns", pady=8)
        self._canvas.configure(yscrollcommand=self._scrollbar.set)

        self._content = ctk.CTkFrame(
            self._canvas,
            fg_color=COLORS["bg_app"],
            corner_radius=0,
        )
        self._content.grid_columnconfigure(0, weight=1)

        self._content_win_id = self._canvas.create_window(
            (0, 0), window=self._content, anchor="nw"
        )

        self._build_api_card(self._content, row=0)
        self._build_cdp_card(self._content, row=1, on_test_cdp=on_test_cdp)
        self._build_exporter_card(self._content, row=2)

        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._content.bind("<Configure>", self._on_content_configure)
        bind_scrollable_canvas(scroll_wrap, self._canvas)

        # Row 1: Pinned Sticky Save Footer
        self._build_sticky_footer()

    def _on_canvas_configure(self, event: tk.Event) -> None:
        canvas_w = max(400, int(event.width))
        try:
            scale = float(self.parent._get_widget_scaling())  # noqa: SLF001
        except Exception:
            scale = 1.0
        max_px = int(_MAX_CONTENT_WIDTH * max(1.0, scale))
        content_w = min(max(360, canvas_w - 32), max_px)
        x_offset = max(16, (canvas_w - content_w) // 2)
        try:
            self._canvas.itemconfigure(self._content_win_id, width=content_w)
            self._canvas.coords(self._content_win_id, x_offset, 0)
            bbox = self._canvas.bbox("all")
            if bbox:
                self._canvas.configure(scrollregion=(0, 0, canvas_w, bbox[3] + 16))
        except tk.TclError:
            pass

    def _on_content_configure(self, _event: tk.Event) -> None:
        try:
            bbox = self._canvas.bbox("all")
            if bbox:
                canvas_w = max(self._canvas.winfo_width(), bbox[2])
                self._canvas.configure(scrollregion=(0, 0, canvas_w, bbox[3] + 16))
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Card & Field Builders
    # ------------------------------------------------------------------

    def _make_card(
        self, parent: ctk.CTkBaseClass, title: str, subtitle: str, row: int
    ) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["bg_card"],
            corner_radius=RADIUS_CARD,
            border_width=1,
            border_color=COLORS["border"],
        )
        top_pad = 14 if row == 0 else 0
        card.grid(row=row, column=0, sticky="ew", pady=(top_pad, 12))
        try:
            scale = float(self.parent._get_widget_scaling())  # noqa: SLF001
        except Exception:
            scale = 1.0
        card.grid_columnconfigure(0, minsize=int(_LABEL_COL_WIDTH * max(1.0, scale)), weight=0)
        card.grid_columnconfigure(1, weight=1)

        header = ctk.CTkFrame(card, fg_color="transparent")
        header.grid(row=0, column=0, columnspan=2, sticky="ew", padx=16, pady=(14, 8))
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text=title,
            font=self.fonts.section,
            text_color=COLORS["text_primary"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            header,
            text=subtitle,
            font=self.fonts.small,
            text_color=COLORS["text_secondary"],
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(1, 0))

        ctk.CTkFrame(
            card, height=1, fg_color=COLORS["border_subtle"], corner_radius=0
        ).grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 8))

        return card

    def _make_field_label(
        self,
        parent: ctk.CTkBaseClass,
        label: str,
        env_key: str,
    ) -> ctk.CTkFrame:
        box = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkLabel(
            box,
            text=label,
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            box,
            text=env_key,
            font=self.fonts.mono_tiny,
            text_color=COLORS["text_muted"],
            anchor="w",
        ).pack(anchor="w")
        return box

    def _build_api_card(self, parent: ctk.CTkBaseClass, row: int) -> None:
        card = self._make_card(
            parent,
            "Gemini API & Model",
            "Credentials and classification model used when scanning VNS courses.",
            row=row,
        )

        # API Key
        self._make_field_label(card, "API Key", "GEMINI_API_KEY").grid(
            row=2, column=0, sticky="nw", padx=(16, 14), pady=(6, 4)
        )

        key_col = ctk.CTkFrame(card, fg_color="transparent")
        key_col.grid(row=2, column=1, sticky="ew", padx=(0, 16), pady=(6, 10))
        key_col.grid_columnconfigure(0, weight=1)

        key_input_row = ctk.CTkFrame(key_col, fg_color="transparent")
        key_input_row.grid(row=0, column=0, sticky="ew")
        key_input_row.grid_columnconfigure(0, weight=1)

        self.api_key_entry = ctk.CTkEntry(
            key_input_row,
            textvariable=self.api_key_var,
            show="*",
            placeholder_text="Paste your Gemini API key from Google AI Studio...",
            height=32,
            **entry_kwargs(self.fonts.mono_small),
        )
        bind_focus_border(self.api_key_entry)
        self.api_key_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.toggle_key_btn = ctk.CTkButton(
            key_input_row,
            text="Show",
            font=self.fonts.small_bold,
            width=70,
            height=32,
            corner_radius=RADIUS_CONTROL,
            command=self._toggle_api_key_visibility,
        )
        style_button(self.toggle_key_btn, "secondary", enabled=True)
        self.toggle_key_btn.grid(row=0, column=1)

        self.api_key_status_label = ctk.CTkLabel(
            key_col,
            text="",
            font=self.fonts.small,
            anchor="w",
        )
        self.api_key_status_label.grid(row=1, column=0, sticky="w", pady=(4, 0))

        # Gemini Model
        self._make_field_label(card, "Gemini Model", "GEMINI_MODEL").grid(
            row=3, column=0, sticky="nw", padx=(16, 14), pady=(6, 10)
        )

        presets = list(MODEL_PRESETS)
        current_model = self.model_var.get().strip()
        if current_model and current_model not in presets:
            presets.insert(0, current_model)

        self.model_combo = ctk.CTkComboBox(
            card,
            values=presets,
            variable=self.model_var,
            state="normal",
            height=32,
            command=lambda _val: self._handle_any_setting_change(),
            **combobox_kwargs(self.fonts.mono_small),
        )
        bind_focus_border(self.model_combo)
        self.model_combo.grid(row=3, column=1, sticky="ew", padx=(0, 16), pady=(6, 10))

        # Enable Reasoning
        self._make_field_label(
            card, "Enable Reasoning (Thinking)", "ENABLE_REASONING"
        ).grid(row=4, column=0, sticky="nw", padx=(16, 14), pady=(6, 14))

        reasoning_col = ctk.CTkFrame(card, fg_color="transparent")
        reasoning_col.grid(row=4, column=1, sticky="ew", padx=(0, 16), pady=(6, 14))
        reasoning_col.grid_columnconfigure(0, weight=1)

        self.reasoning_switch = ctk.CTkSwitch(
            reasoning_col,
            text="Use deeper thinking when classifying ambiguous course resources",
            variable=self.enable_reasoning_var,
            onvalue=True,
            offvalue=False,
            font=self.fonts.body,
            text_color=COLORS["text_primary"],
            fg_color=COLORS["bg_input"],
            progress_color=COLORS["accent"],
            button_color=COLORS["text_primary"],
            button_hover_color="#FFFFFF",
            command=self._handle_reasoning_toggle,
        )
        self.reasoning_switch.configure(cursor="hand2")
        self.reasoning_switch.grid(row=0, column=0, sticky="w")

        self.reasoning_hint_label = ctk.CTkLabel(
            reasoning_col,
            text="",
            font=self.fonts.small,
            anchor="w",
        )
        self.reasoning_hint_label.grid(row=1, column=0, sticky="w", pady=(4, 0))

    def _build_cdp_card(
        self,
        parent: ctk.CTkBaseClass,
        row: int,
        on_test_cdp: Callable[[], None],
    ) -> None:
        card = self._make_card(
            parent,
            "Chrome DevTools Protocol (CDP)",
            "Connect to your signed-in Chrome browser launched with --remote-debugging-port.",
            row=row,
        )

        self._make_field_label(card, "Chrome CDP URL", "CHROME_CDP_URL").grid(
            row=2, column=0, sticky="nw", padx=(16, 14), pady=(6, 14)
        )

        cdp_col = ctk.CTkFrame(card, fg_color="transparent")
        cdp_col.grid(row=2, column=1, sticky="ew", padx=(0, 16), pady=(6, 14))
        cdp_col.grid_columnconfigure(0, weight=1)

        cdp_row = ctk.CTkFrame(cdp_col, fg_color="transparent")
        cdp_row.grid(row=0, column=0, sticky="ew")
        cdp_row.grid_columnconfigure(0, weight=1)

        self.cdp_url_entry = ctk.CTkEntry(
            cdp_row,
            textvariable=self.cdp_url_var,
            placeholder_text="http://localhost:9222",
            height=32,
            **entry_kwargs(self.fonts.mono_small),
        )
        bind_focus_border(self.cdp_url_entry)
        self.cdp_url_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.test_cdp_btn = ctk.CTkButton(
            cdp_row,
            text="Test Connection",
            font=self.fonts.small_bold,
            width=128,
            height=32,
            corner_radius=RADIUS_CONTROL,
            command=on_test_cdp,
        )
        style_button(self.test_cdp_btn, "secondary", enabled=True)
        self.test_cdp_btn.grid(row=0, column=1)

        self.cdp_status_label = ctk.CTkLabel(
            cdp_col,
            text="● Not tested yet",
            font=self.fonts.small,
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.cdp_status_label.grid(row=1, column=0, sticky="w", pady=(5, 0))

    def _build_exporter_card(self, parent: ctk.CTkBaseClass, row: int) -> None:
        card = self._make_card(
            parent,
            "Lecture Exporter (NotebookLM)",
            "Default storage, upload batching, file conversion, and starter study prompts.",
            row=row,
        )

        # Download Directory + Browse…
        self._make_field_label(
            card, "Download Directory", "EXPORTER_DOWNLOAD_DIR"
        ).grid(row=2, column=0, sticky="nw", padx=(16, 14), pady=(6, 10))

        dir_row = ctk.CTkFrame(card, fg_color="transparent")
        dir_row.grid(row=2, column=1, sticky="ew", padx=(0, 16), pady=(6, 10))
        dir_row.grid_columnconfigure(0, weight=1)

        self.download_dir_entry = ctk.CTkEntry(
            dir_row,
            textvariable=self.exporter_download_dir_var,
            placeholder_text="./downloads",
            height=32,
            **entry_kwargs(self.fonts.mono_small),
        )
        bind_focus_border(self.download_dir_entry)
        self.download_dir_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.browse_dir_btn = ctk.CTkButton(
            dir_row,
            text="Browse…",
            font=self.fonts.small_bold,
            width=84,
            height=32,
            corner_radius=RADIUS_CONTROL,
            command=self._browse_download_dir,
        )
        style_button(self.browse_dir_btn, "secondary", enabled=True)
        self.browse_dir_btn.grid(row=0, column=1)

        # Balanced 2-column row: Upload Batch Size & Upload Timeout (sec)
        self._make_field_label(
            card, "Upload Limits", "BATCH_SIZE / TIMEOUT_SEC"
        ).grid(row=3, column=0, sticky="nw", padx=(16, 14), pady=(6, 10))

        pair_row = ctk.CTkFrame(card, fg_color="transparent")
        pair_row.grid(row=3, column=1, sticky="ew", padx=(0, 16), pady=(6, 10))
        pair_row.grid_columnconfigure(0, weight=1, uniform="num_pair")
        pair_row.grid_columnconfigure(1, weight=1, uniform="num_pair")

        batch_box = ctk.CTkFrame(pair_row, fg_color="transparent")
        batch_box.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        batch_box.grid_columnconfigure(0, weight=1)

        batch_hdr = ctk.CTkFrame(batch_box, fg_color="transparent")
        batch_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 3))
        ctk.CTkLabel(
            batch_hdr,
            text="Upload Batch Size",
            font=self.fonts.small_bold,
            text_color=COLORS["text_primary"],
        ).pack(side="left")
        ctk.CTkLabel(
            batch_hdr,
            text="EXPORTER_UPLOAD_BATCH_SIZE",
            font=self.fonts.mono_tiny,
            text_color=COLORS["text_muted"],
        ).pack(side="right")

        self.batch_size_entry = ctk.CTkEntry(
            batch_box,
            textvariable=self.exporter_batch_size_var,
            height=32,
            **entry_kwargs(self.fonts.mono_small),
        )
        bind_focus_border(self.batch_size_entry)
        self.batch_size_entry.grid(row=1, column=0, sticky="ew")

        timeout_box = ctk.CTkFrame(pair_row, fg_color="transparent")
        timeout_box.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        timeout_box.grid_columnconfigure(0, weight=1)

        timeout_hdr = ctk.CTkFrame(timeout_box, fg_color="transparent")
        timeout_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 3))
        ctk.CTkLabel(
            timeout_hdr,
            text="Upload Timeout (sec)",
            font=self.fonts.small_bold,
            text_color=COLORS["text_primary"],
        ).pack(side="left")
        ctk.CTkLabel(
            timeout_hdr,
            text="EXPORTER_UPLOAD_TIMEOUT_SEC",
            font=self.fonts.mono_tiny,
            text_color=COLORS["text_muted"],
        ).pack(side="right")

        self.upload_timeout_entry = ctk.CTkEntry(
            timeout_box,
            textvariable=self.exporter_upload_timeout_var,
            height=32,
            **entry_kwargs(self.fonts.mono_small),
        )
        bind_focus_border(self.upload_timeout_entry)
        self.upload_timeout_entry.grid(row=1, column=0, sticky="ew")

        # Default Starter Prompt (exact same neutral dark input style as Gemini Model)
        self._make_field_label(
            card, "Default Starter Prompt", "EXPORTER_DEFAULT_PROMPT_PRESET"
        ).grid(row=4, column=0, sticky="nw", padx=(16, 14), pady=(6, 12))

        self.prompt_preset_combo = ctk.CTkComboBox(
            card,
            values=list(PRESET_LABELS),
            variable=self.exporter_prompt_preset_var,
            state="readonly",
            height=32,
            command=lambda _val: self._handle_any_setting_change(),
            **combobox_kwargs(self.fonts.body),
        )
        make_combobox_clickable(self.prompt_preset_combo)
        bind_focus_border(self.prompt_preset_combo)
        self.prompt_preset_combo.grid(
            row=4, column=1, sticky="ew", padx=(0, 16), pady=(6, 12)
        )

        # Divider before boolean defaults
        ctk.CTkFrame(
            card, height=1, fg_color=COLORS["border_subtle"], corner_radius=0
        ).grid(row=5, column=0, columnspan=2, sticky="ew", padx=16, pady=(2, 10))

        # Toggle rows with human-readable titles + muted monospace env keys
        toggles_wrap = ctk.CTkFrame(card, fg_color="transparent")
        toggles_wrap.grid(
            row=6, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14)
        )
        toggles_wrap.grid_columnconfigure(0, weight=1)

        toggle_specs = (
            (
                "Include Topic Outline",
                "EXPORTER_INCLUDE_TOPIC_OUTLINE",
                "Export section key questions into 00_Topic_Questions_and_Outline.md",
                self.exporter_include_outline_var,
                COLORS["accent"],
            ),
            (
                "Convert Office Files",
                "EXPORTER_CONVERT_PPTX",
                "Convert .pptx/.ppt/.doc to .pdf (LibreOffice/Office) or .md before upload",
                self.exporter_convert_pptx_var,
                COLORS["accent"],
            ),
            (
                "Delete Local Files After Upload",
                "EXPORTER_DELETE_AFTER_UPLOAD",
                "Remove downloaded course files after successful NotebookLM upload (keeps manifest.json)",
                self.exporter_delete_after_var,
                COLORS["warning"],
            ),
        )

        for idx, (title, env_key, desc, var, active_color) in enumerate(toggle_specs):
            t_row = ctk.CTkFrame(toggles_wrap, fg_color="transparent")
            t_row.grid(
                row=idx,
                column=0,
                sticky="ew",
                pady=(0, 10 if idx < len(toggle_specs) - 1 else 0),
            )
            t_row.grid_columnconfigure(0, weight=1)

            meta = ctk.CTkFrame(t_row, fg_color="transparent")
            meta.grid(row=0, column=0, sticky="w", padx=(0, 12))

            top_meta = ctk.CTkFrame(meta, fg_color="transparent")
            top_meta.pack(anchor="w")

            ctk.CTkLabel(
                top_meta,
                text=title,
                font=self.fonts.body_bold,
                text_color=COLORS["text_primary"],
            ).pack(side="left", padx=(0, 8))

            ctk.CTkLabel(
                top_meta,
                text=env_key,
                font=self.fonts.mono_tiny,
                text_color=COLORS["text_muted"],
            ).pack(side="left", pady=(1, 0))

            ctk.CTkLabel(
                meta,
                text=desc,
                font=self.fonts.small,
                text_color=COLORS["text_secondary"],
                anchor="w",
            ).pack(anchor="w")

            sw = ctk.CTkSwitch(
                t_row,
                text="",
                width=42,
                variable=var,
                onvalue=True,
                offvalue=False,
                fg_color=COLORS["bg_input"],
                progress_color=active_color,
                button_color=COLORS["text_primary"],
                button_hover_color="#FFFFFF",
                command=self._handle_any_setting_change,
            )
            sw.configure(cursor="hand2")
            sw.grid(row=0, column=1, sticky="e")

    def _build_sticky_footer(self) -> None:
        footer_wrap = ctk.CTkFrame(
            self.parent,
            fg_color=COLORS["bg_footer"],
            corner_radius=0,
            border_width=0,
        )
        footer_wrap.grid(row=1, column=0, sticky="ew")
        footer_wrap.grid_columnconfigure(0, weight=1)

        ctk.CTkFrame(
            footer_wrap, height=1, fg_color=COLORS["border"], corner_radius=0
        ).grid(row=0, column=0, sticky="ew")

        footer = ctk.CTkFrame(footer_wrap, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", padx=16, pady=10)
        footer.grid_columnconfigure(0, weight=1)

        self.feedback_label = ctk.CTkLabel(
            footer,
            text=f"Synced with {DEFAULT_ENV_PATH.name}",
            font=self.fonts.small,
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.feedback_label.grid(row=0, column=0, sticky="w", padx=(0, 12))

        btns = ctk.CTkFrame(footer, fg_color="transparent")
        btns.grid(row=0, column=1, sticky="e")

        self.reload_btn = ctk.CTkButton(
            btns,
            text="Reload from .env",
            font=self.fonts.small_bold,
            height=32,
            width=128,
            corner_radius=RADIUS_CONTROL,
            command=self._reload_from_env,
        )
        style_button(self.reload_btn, "secondary", enabled=True)
        self.reload_btn.pack(side="left", padx=(0, 8))

        self.save_btn = ctk.CTkButton(
            btns,
            text="Save to .env",
            font=self.fonts.small_bold,
            height=32,
            width=118,
            corner_radius=RADIUS_CONTROL,
            command=self._save_to_env,
        )
        style_button(self.save_btn, "primary", enabled=True)
        self.save_btn.pack(side="left")

    # ------------------------------------------------------------------
    # State Sync, Directory Browser & Persistence
    # ------------------------------------------------------------------

    def _current_snapshot(self) -> tuple[object, ...]:
        return (
            self.api_key_var.get().strip(),
            self.model_var.get().strip(),
            bool(self.enable_reasoning_var.get()),
            self.cdp_url_var.get().strip(),
            self.exporter_download_dir_var.get().strip(),
            self.exporter_batch_size_var.get().strip(),
            self.exporter_upload_timeout_var.get().strip(),
            bool(self.exporter_include_outline_var.get()),
            bool(self.exporter_convert_pptx_var.get()),
            bool(self.exporter_delete_after_var.get()),
            self.exporter_prompt_preset_var.get().strip(),
        )

    def _bind_traces(self) -> None:
        self.api_key_var.trace_add("write", lambda *_: self._handle_key_change())
        self.model_var.trace_add("write", lambda *_: self._handle_any_setting_change())
        self.cdp_url_var.trace_add("write", lambda *_: self._update_dirty_indicator())
        self.exporter_download_dir_var.trace_add(
            "write", lambda *_: self._update_dirty_indicator()
        )
        self.exporter_batch_size_var.trace_add(
            "write", lambda *_: self._update_dirty_indicator()
        )
        self.exporter_upload_timeout_var.trace_add(
            "write", lambda *_: self._update_dirty_indicator()
        )

    def _handle_key_change(self) -> None:
        if self._loading_vars:
            return
        self._refresh_api_key_indicator()
        self._update_dirty_indicator()
        self._on_settings_changed()

    def _handle_reasoning_toggle(self) -> None:
        self._refresh_reasoning_hint()
        self._handle_any_setting_change()

    def _handle_any_setting_change(self) -> None:
        if self._loading_vars:
            return
        self._update_dirty_indicator()
        self._on_settings_changed()

    def _update_dirty_indicator(self) -> None:
        if self._loading_vars:
            return
        if self._saved_reset_after_id is not None:
            try:
                self.parent.after_cancel(self._saved_reset_after_id)
            except tk.TclError:
                pass
            self._saved_reset_after_id = None

        if self._current_snapshot() != self._saved_snapshot:
            self.feedback_label.configure(
                text="● Unsaved changes",
                text_color=COLORS["warning_fg"],
            )
        else:
            self.feedback_label.configure(
                text=f"Synced with {DEFAULT_ENV_PATH.name}",
                text_color=COLORS["text_secondary"],
            )

    def _browse_download_dir(self) -> None:
        raw = self.exporter_download_dir_var.get().strip() or "./downloads"
        current = Path(raw)
        if not current.is_absolute():
            current = (PROJECT_DIR / current).resolve()
        initial_dir = str(current if current.exists() else PROJECT_DIR)
        chosen = filedialog.askdirectory(
            parent=self.parent.winfo_toplevel(),
            title="Select Lecture Download Directory",
            initialdir=initial_dir,
        )
        if chosen:
            self.exporter_download_dir_var.set(chosen)
            self._update_dirty_indicator()

    def _toggle_api_key_visibility(self) -> None:
        self._show_api_key = not self._show_api_key
        self.api_key_entry.configure(show=("" if self._show_api_key else "*"))
        self.toggle_key_btn.configure(text=("Hide" if self._show_api_key else "Show"))

    def _refresh_api_key_indicator(self) -> None:
        if self.has_api_key():
            self.api_key_status_label.configure(
                text="✓ API key configured",
                text_color=COLORS["success_fg"],
            )
        else:
            self.api_key_status_label.configure(
                text="⚠ Empty — Scan & Classify stays disabled until an API key is set.",
                text_color=COLORS["danger_fg"],
            )

    def _refresh_reasoning_hint(self) -> None:
        if self.enable_reasoning_var.get():
            self.reasoning_hint_label.configure(
                text=(
                    "● Reasoning ON — medium thinking level for higher accuracy on complex course layouts."
                ),
                text_color=COLORS["accent_badge_fg"],
            )
        else:
            self.reasoning_hint_label.configure(
                text=(
                    "● Reasoning OFF — minimal / low thinking for faster, lower-cost classification."
                ),
                text_color=COLORS["text_secondary"],
            )

    def _save_to_env(self) -> None:
        cfg, err = self.build_config()
        if err or cfg is None:
            self.set_feedback(f"Validation error: {err}", is_error=True)
            return

        try:
            save_env_settings(cfg, DEFAULT_ENV_PATH, DEFAULT_ENV_EXAMPLE_PATH)
        except OSError as exc:
            self.set_feedback(f"Failed to write .env: {exc}", is_error=True)
            return

        self._apply_config_to_vars(cfg)
        self._saved_snapshot = self._current_snapshot()
        self.refresh_indicators()
        self._on_settings_changed()

        timestamp = datetime.now().strftime("%H:%M:%S")
        self.set_feedback(f"Saved ✓  ({timestamp})", is_error=False)
        self._saved_reset_after_id = self.parent.after(
            3500, self._update_dirty_indicator
        )
        self._on_log("info", f"[INFO] Settings saved to {DEFAULT_ENV_PATH.name}.")

    def _reload_from_env(self) -> None:
        cfg = load_env_settings(DEFAULT_ENV_PATH, DEFAULT_ENV_EXAMPLE_PATH)
        self._apply_config_to_vars(cfg)
        self._saved_snapshot = self._current_snapshot()
        self.refresh_indicators()
        self._on_settings_changed()
        self.set_feedback(f"Reloaded from {DEFAULT_ENV_PATH.name} ✓", is_error=False)
        self._saved_reset_after_id = self.parent.after(
            3000, self._update_dirty_indicator
        )

    def _apply_config_to_vars(self, cfg: SolverConfig) -> None:
        self._loading_vars = True
        try:
            self.api_key_var.set(cfg.api_key)
            self.model_var.set(cfg.model_name)
            self.enable_reasoning_var.set(cfg.enable_reasoning)
            self.cdp_url_var.set(cfg.cdp_url)
            self.exporter_download_dir_var.set(cfg.exporter_download_dir)
            self.exporter_batch_size_var.set(str(cfg.exporter_upload_batch_size))
            self.exporter_upload_timeout_var.set(str(cfg.exporter_upload_timeout_sec))
            self.exporter_include_outline_var.set(cfg.exporter_include_topic_outline)
            self.exporter_convert_pptx_var.set(cfg.exporter_convert_pptx)
            self.exporter_delete_after_var.set(cfg.exporter_delete_after_upload)
            self.exporter_prompt_preset_var.set(
                get_preset_label(cfg.exporter_default_prompt_preset)
            )
        finally:
            self._loading_vars = False

    # ------------------------------------------------------------------
    # Public View Interface (Preserved 100% for VNSHelperApp)
    # ------------------------------------------------------------------

    def has_api_key(self) -> bool:
        """Return True when GEMINI_API_KEY is non-empty."""
        return bool(self.api_key_var.get().strip())

    def get_model_name(self) -> str:
        """Return the active Gemini model string."""
        return sanitize_model_name(self.model_var.get())

    def is_reasoning_enabled(self) -> bool:
        """Return True if ENABLE_REASONING is toggled ON."""
        return bool(self.enable_reasoning_var.get())

    def get_cdp_url(self) -> str:
        """Return the configured Chrome CDP endpoint URL."""
        return self.cdp_url_var.get().strip() or "http://localhost:9222"

    def refresh_indicators(self) -> None:
        """Refresh inline API key and reasoning status hints."""
        self._refresh_api_key_indicator()
        self._refresh_reasoning_hint()

    def set_feedback(self, message: str, is_error: bool) -> None:
        """Display a validation or save status message in the Settings sticky footer."""
        self.feedback_label.configure(
            text=message,
            text_color=(COLORS["danger_fg"] if is_error else COLORS["success_fg"]),
        )

    def set_cdp_checking(self) -> None:
        """Update the CDP status controls while a probe is in flight."""
        self.test_cdp_btn.configure(text="Checking...")
        style_button(self.test_cdp_btn, "secondary", enabled=False)
        self.cdp_status_label.configure(
            text="● Checking Chrome CDP availability...",
            text_color=COLORS["warning_fg"],
        )

    def set_cdp_result(self, connected: bool, detail: str) -> None:
        """Display the result of a Chrome CDP connectivity check."""
        self.test_cdp_btn.configure(text="Test Connection")
        style_button(self.test_cdp_btn, "secondary", enabled=True)
        if connected:
            self.cdp_status_label.configure(
                text=f"● {detail}",
                text_color=COLORS["success_fg"],
            )
        else:
            short_detail = detail if len(detail) <= 95 else detail[:92] + "…"
            self.cdp_status_label.configure(
                text=f"● {short_detail}",
                text_color=COLORS["danger_fg"],
            )

    def build_config(self) -> tuple[SolverConfig | None, str | None]:
        """Validate all Settings inputs and return ``(SolverConfig, error_message)``."""
        try:
            batch_size = int(self.exporter_batch_size_var.get().strip())
        except ValueError:
            return None, "Exporter upload batch size must be a whole integer (1–50)."
        if not (1 <= batch_size <= 50):
            return None, "Exporter upload batch size must be between 1 and 50."

        try:
            upload_timeout = int(self.exporter_upload_timeout_var.get().strip())
        except ValueError:
            return None, "Exporter upload timeout must be a whole integer (15–900 sec)."
        if not (15 <= upload_timeout <= 900):
            return None, "Exporter upload timeout must be between 15 and 900 seconds."

        download_dir = self.exporter_download_dir_var.get().strip() or "./downloads"

        cfg = SolverConfig(
            api_key=self.api_key_var.get().strip(),
            model_name=self.get_model_name(),
            enable_reasoning=self.is_reasoning_enabled(),
            cdp_url=self.get_cdp_url(),
            exporter_download_dir=download_dir,
            exporter_upload_batch_size=batch_size,
            exporter_upload_timeout_sec=upload_timeout,
            exporter_include_topic_outline=bool(
                self.exporter_include_outline_var.get()
            ),
            exporter_convert_pptx=bool(self.exporter_convert_pptx_var.get()),
            exporter_delete_after_upload=bool(self.exporter_delete_after_var.get()),
            exporter_default_prompt_preset=sanitize_prompt_preset(
                get_preset_key_from_label(self.exporter_prompt_preset_var.get())
            ),
        ).normalized()
        return cfg, None
