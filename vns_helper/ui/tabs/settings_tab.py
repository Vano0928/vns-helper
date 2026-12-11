"""Settings tab: .env synchronization, API key, model, CDP check, and exporter options."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import tkinter as tk

import customtkinter as ctk

from vns_helper.config import (
    DEFAULT_ENV_EXAMPLE_PATH,
    DEFAULT_ENV_PATH,
    MODEL_PRESETS,
    PROMPT_PRESET_KEYS,
    SolverConfig,
    load_env_settings,
    sanitize_model_name,
    sanitize_prompt_preset,
    save_env_settings,
)
from vns_helper.ui.theme import COLORS, AppFonts


class SettingsTab:
    """Builds and manages the '.env' Settings tab."""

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
            value=initial_config.exporter_default_prompt_preset
        )

        self._build_layout(on_test_cdp)
        self._bind_traces()
        self.refresh_indicators()

    def _build_layout(self, on_test_cdp: Callable[[], None]) -> None:
        self.parent.grid_columnconfigure(0, weight=1)
        self.parent.grid_rowconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(self.parent, fg_color="transparent")
        scroll.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        scroll.grid_columnconfigure(0, weight=1)

        self._build_api_card(scroll, row=0)
        self._build_cdp_card(scroll, row=1, on_test_cdp=on_test_cdp)
        self._build_exporter_card(scroll, row=2)
        self._build_footer(scroll, row=3)

    def _make_card(
        self, parent: ctk.CTkBaseClass, title: str, row: int
    ) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
        )
        card.grid(row=row, column=0, sticky="ew", padx=6, pady=(0, 10))
        ctk.CTkLabel(
            card,
            text=title,
            font=self.fonts.section,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, columnspan=4, sticky="w", padx=14, pady=(12, 4))
        return card

    def _build_api_card(self, parent: ctk.CTkBaseClass, row: int) -> None:
        card = self._make_card(parent, "Gemini API & Model", row=row)
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card,
            text="GEMINI_API_KEY",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=1, column=0, sticky="w", padx=(14, 12), pady=(6, 4))

        key_row = ctk.CTkFrame(card, fg_color="transparent")
        key_row.grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=(6, 4))
        key_row.grid_columnconfigure(0, weight=1)

        self.api_key_entry = ctk.CTkEntry(
            key_row,
            textvariable=self.api_key_var,
            show="*",
            font=self.fonts.mono,
            placeholder_text="Paste your Gemini API key from Google AI Studio...",
            height=34,
        )
        self.api_key_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.toggle_key_btn = ctk.CTkButton(
            key_row,
            text="Show",
            font=self.fonts.small,
            width=74,
            height=34,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=self._toggle_api_key_visibility,
        )
        self.toggle_key_btn.grid(row=0, column=1)

        self.api_key_status_label = ctk.CTkLabel(
            card,
            text="",
            font=self.fonts.small,
            anchor="w",
        )
        self.api_key_status_label.grid(
            row=2, column=1, sticky="w", padx=(0, 14), pady=(0, 8)
        )

        ctk.CTkLabel(
            card,
            text="GEMINI_MODEL",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=3, column=0, sticky="w", padx=(14, 12), pady=(4, 14))

        presets = list(MODEL_PRESETS)
        current_model = self.model_var.get().strip()
        if current_model and current_model not in presets:
            presets.insert(0, current_model)

        self.model_combo = ctk.CTkComboBox(
            card,
            values=presets,
            variable=self.model_var,
            state="normal",
            font=self.fonts.mono,
            height=34,
            command=lambda _val: self._on_settings_changed(),
        )
        self.model_combo.grid(row=3, column=1, sticky="ew", padx=(0, 14), pady=(4, 8))

        ctk.CTkLabel(
            card,
            text="ENABLE_REASONING",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=4, column=0, sticky="w", padx=(14, 12), pady=(6, 4))

        ctk.CTkSwitch(
            card,
            text="Enable Reasoning (Thinking) — deeper analysis when classifying ambiguous course resources",
            variable=self.enable_reasoning_var,
            onvalue=True,
            offvalue=False,
            font=self.fonts.body_bold,
            progress_color=COLORS["accent"],
            command=self._handle_reasoning_toggle,
        ).grid(row=4, column=1, sticky="w", padx=(0, 14), pady=(6, 4))

        self.reasoning_hint_label = ctk.CTkLabel(
            card,
            text="",
            font=self.fonts.small,
            anchor="w",
        )
        self.reasoning_hint_label.grid(
            row=5, column=1, sticky="w", padx=(0, 14), pady=(0, 12)
        )

    def _build_cdp_card(
        self,
        parent: ctk.CTkBaseClass,
        row: int,
        on_test_cdp: Callable[[], None],
    ) -> None:
        card = self._make_card(parent, "Chrome DevTools Protocol (CDP)", row=row)
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card,
            text="CHROME_CDP_URL",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=1, column=0, sticky="w", padx=(14, 12), pady=(6, 4))

        cdp_row = ctk.CTkFrame(card, fg_color="transparent")
        cdp_row.grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=(6, 4))
        cdp_row.grid_columnconfigure(0, weight=1)

        ctk.CTkEntry(
            cdp_row,
            textvariable=self.cdp_url_var,
            font=self.fonts.mono,
            placeholder_text="http://localhost:9222",
            height=34,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.test_cdp_btn = ctk.CTkButton(
            cdp_row,
            text="Test Connection",
            font=self.fonts.body_bold,
            width=140,
            height=34,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            command=on_test_cdp,
        )
        self.test_cdp_btn.grid(row=0, column=1)

        self.cdp_status_label = ctk.CTkLabel(
            card,
            text="● Not tested yet",
            font=self.fonts.small,
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self.cdp_status_label.grid(
            row=2, column=1, sticky="w", padx=(0, 14), pady=(2, 12)
        )

    def _build_exporter_card(self, parent: ctk.CTkBaseClass, row: int) -> None:
        card = self._make_card(parent, "Lecture Exporter (NotebookLM)", row=row)
        card.grid_columnconfigure(1, weight=1)
        card.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            card,
            text="EXPORTER_DOWNLOAD_DIR",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=1, column=0, sticky="w", padx=(14, 10), pady=6)
        ctk.CTkEntry(
            card,
            textvariable=self.exporter_download_dir_var,
            font=self.fonts.mono,
            placeholder_text="./downloads",
            height=32,
        ).grid(row=1, column=1, columnspan=3, sticky="ew", padx=(0, 14), pady=6)

        ctk.CTkLabel(
            card,
            text="EXPORTER_UPLOAD_BATCH_SIZE",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=2, column=0, sticky="w", padx=(14, 10), pady=6)
        ctk.CTkEntry(
            card,
            textvariable=self.exporter_batch_size_var,
            font=self.fonts.mono,
            width=110,
            height=32,
        ).grid(row=2, column=1, sticky="w", pady=6)

        ctk.CTkLabel(
            card,
            text="EXPORTER_UPLOAD_TIMEOUT_SEC",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=2, column=2, sticky="w", padx=(18, 10), pady=6)
        ctk.CTkEntry(
            card,
            textvariable=self.exporter_upload_timeout_var,
            font=self.fonts.mono,
            width=110,
            height=32,
        ).grid(row=2, column=3, sticky="w", padx=(0, 14), pady=6)

        ctk.CTkLabel(
            card,
            text="EXPORTER_DEFAULT_PROMPT_PRESET",
            font=self.fonts.body_bold,
            text_color=COLORS["text_primary"],
        ).grid(row=3, column=0, sticky="w", padx=(14, 10), pady=6)
        ctk.CTkOptionMenu(
            card,
            values=list(PROMPT_PRESET_KEYS),
            variable=self.exporter_prompt_preset_var,
            font=self.fonts.mono,
            width=160,
            height=32,
            command=lambda _val: self._on_settings_changed(),
        ).grid(row=3, column=1, sticky="w", pady=6)

        toggles = ctk.CTkFrame(card, fg_color="transparent")
        toggles.grid(row=4, column=0, columnspan=4, sticky="ew", padx=14, pady=(6, 14))
        toggles.grid_columnconfigure(0, weight=1)

        ctk.CTkSwitch(
            toggles,
            text="EXPORTER_INCLUDE_TOPIC_OUTLINE — Export section key questions into 00_Topic_Questions_and_Outline.md",
            variable=self.exporter_include_outline_var,
            onvalue=True,
            offvalue=False,
            font=self.fonts.body,
            progress_color=COLORS["accent"],
            command=self._on_settings_changed,
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))

        ctk.CTkSwitch(
            toggles,
            text="EXPORTER_CONVERT_PPTX — Convert .pptx/.ppt/.doc to .pdf (LibreOffice/Office) or .md before upload",
            variable=self.exporter_convert_pptx_var,
            onvalue=True,
            offvalue=False,
            font=self.fonts.body,
            progress_color=COLORS["accent"],
            command=self._on_settings_changed,
        ).grid(row=1, column=0, sticky="w", pady=(0, 6))

        ctk.CTkSwitch(
            toggles,
            text="EXPORTER_DELETE_AFTER_UPLOAD — Delete local downloaded files after successful NotebookLM upload",
            variable=self.exporter_delete_after_var,
            onvalue=True,
            offvalue=False,
            font=self.fonts.body,
            progress_color=COLORS["warning"],
            command=self._on_settings_changed,
        ).grid(row=2, column=0, sticky="w")

    def _build_footer(self, parent: ctk.CTkBaseClass, row: int) -> None:
        footer = ctk.CTkFrame(
            parent,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
        )
        footer.grid(row=row, column=0, sticky="ew", padx=6, pady=(0, 8))
        footer.grid_columnconfigure(2, weight=1)

        ctk.CTkButton(
            footer,
            text="Save to .env",
            font=self.fonts.body_bold,
            height=36,
            width=150,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            command=self._save_to_env,
        ).grid(row=0, column=0, padx=(14, 8), pady=12)

        ctk.CTkButton(
            footer,
            text="Reload from .env",
            font=self.fonts.body,
            height=36,
            width=140,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=self._reload_from_env,
        ).grid(row=0, column=1, padx=(0, 12), pady=12)

        self.feedback_label = ctk.CTkLabel(
            footer,
            text=f"Syncs directly with {DEFAULT_ENV_PATH.name}",
            font=self.fonts.small,
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self.feedback_label.grid(row=0, column=2, sticky="w", padx=(4, 14), pady=12)

    def _bind_traces(self) -> None:
        self.api_key_var.trace_add(
            "write", lambda *_: self._handle_key_or_model_change()
        )
        self.model_var.trace_add("write", lambda *_: self._on_settings_changed())

    def _handle_key_or_model_change(self) -> None:
        self._refresh_api_key_indicator()
        self._on_settings_changed()

    def _handle_reasoning_toggle(self) -> None:
        self._refresh_reasoning_hint()
        self._on_settings_changed()

    def _toggle_api_key_visibility(self) -> None:
        self._show_api_key = not self._show_api_key
        self.api_key_entry.configure(show=("" if self._show_api_key else "*"))
        self.toggle_key_btn.configure(text=("Hide" if self._show_api_key else "Show"))

    def _refresh_api_key_indicator(self) -> None:
        if self.has_api_key():
            self.api_key_status_label.configure(
                text="✓ API key is set.",
                text_color=COLORS["success"],
            )
        else:
            self.api_key_status_label.configure(
                text="⚠ GEMINI_API_KEY is empty — Scan & Classify is disabled until configured.",
                text_color=COLORS["danger"],
            )

    def _refresh_reasoning_hint(self) -> None:
        if self.enable_reasoning_var.get():
            self.reasoning_hint_label.configure(
                text=(
                    "● Reasoning ON — uses medium thinking level for higher accuracy "
                    "on ambiguous or large course layouts."
                ),
                text_color=COLORS["accent"],
            )
        else:
            self.reasoning_hint_label.configure(
                text=(
                    "● Reasoning OFF — uses minimal (3.5 Flash-Lite) / low (3.8 Flash) "
                    "thinking for faster, lower-cost course classification."
                ),
                text_color=COLORS["text_muted"],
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
        self.refresh_indicators()
        self._on_settings_changed()

        timestamp = datetime.now().strftime("%H:%M:%S")
        self.set_feedback(f"✓ Saved settings to .env at {timestamp}.", is_error=False)
        self._on_log("info", f"[INFO] Settings saved to {DEFAULT_ENV_PATH.name}.")

    def _reload_from_env(self) -> None:
        cfg = load_env_settings(DEFAULT_ENV_PATH, DEFAULT_ENV_EXAMPLE_PATH)
        self._apply_config_to_vars(cfg)
        self.refresh_indicators()
        self._on_settings_changed()
        self.set_feedback("Reloaded values from .env.", is_error=False)

    def _apply_config_to_vars(self, cfg: SolverConfig) -> None:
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
        self.exporter_prompt_preset_var.set(cfg.exporter_default_prompt_preset)

    # ------------------------------------------------------------------
    # Public View Interface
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
        """Display a validation or save status message in the Settings footer."""
        self.feedback_label.configure(
            text=message,
            text_color=(COLORS["danger"] if is_error else COLORS["success"]),
        )

    def set_cdp_checking(self) -> None:
        """Update the CDP status controls while a probe is in flight."""
        self.test_cdp_btn.configure(state="disabled", text="Checking...")
        self.cdp_status_label.configure(
            text="● Checking Chrome CDP availability...",
            text_color=COLORS["warning"],
        )

    def set_cdp_result(self, connected: bool, detail: str) -> None:
        """Display the result of a Chrome CDP connectivity check."""
        self.test_cdp_btn.configure(state="normal", text="Test Connection")
        if connected:
            self.cdp_status_label.configure(
                text=f"● {detail}",
                text_color=COLORS["success"],
            )
        else:
            short_detail = detail if len(detail) <= 95 else detail[:92] + "..."
            self.cdp_status_label.configure(
                text=f"● {short_detail}",
                text_color=COLORS["danger"],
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
                self.exporter_prompt_preset_var.get()
            ),
        ).normalized()
        return cfg, None
