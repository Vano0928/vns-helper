"""Read-only, color-coded, auto-scrolling monospace execution log panel."""

from __future__ import annotations

import customtkinter as ctk

from vns_helper.ui.theme import COLORS, LOG_TAG_COLORS, AppFonts


class LiveLogPanel(ctk.CTkFrame):
    """Real-time console widget with Copy and Clear actions."""

    def __init__(self, master: ctk.CTkBaseClass, fonts: AppFonts) -> None:
        super().__init__(
            master,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
        )
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Live Execution Log",
            font=fonts.section,
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, sticky="w")

        self.feedback_label = ctk.CTkLabel(
            header,
            text="",
            font=fonts.small,
            text_color=COLORS["success"],
        )
        self.feedback_label.grid(row=0, column=1, padx=(0, 10))

        ctk.CTkButton(
            header,
            text="Copy Logs",
            font=fonts.small,
            height=28,
            width=92,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=self.copy_logs,
        ).grid(row=0, column=2, padx=(0, 6))

        ctk.CTkButton(
            header,
            text="Clear Log",
            font=fonts.small,
            height=28,
            width=86,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            command=self.clear,
        ).grid(row=0, column=3)

        self.textbox = ctk.CTkTextbox(
            self,
            font=fonts.mono,
            fg_color=COLORS["bg_console"],
            text_color="#E2E8F0",
            corner_radius=8,
            border_width=1,
            border_color=COLORS["border"],
            height=40,
            wrap="word",
            state="disabled",
        )
        self.textbox.grid(row=1, column=0, sticky="nsew", padx=12, pady=(2, 10))

        # CTkTextbox.tag_config supports color keys only (never pass `font`).
        for tag_name, tag_opts in LOG_TAG_COLORS.items():
            self.textbox.tag_config(tag_name, **tag_opts)

    def append(self, level: str, message: str) -> None:
        """Append a color-coded log line and scroll to the end."""
        tag = level if level in LOG_TAG_COLORS else "default"
        text = message if message.endswith("\n") else f"{message}\n"

        self.textbox.configure(state="normal")
        self.textbox.insert("end", text, tag)
        self.textbox.see("end")
        self.textbox.configure(state="disabled")

    def clear(self) -> None:
        """Clear all console text."""
        self.textbox.configure(state="normal")
        self.textbox.delete("1.0", "end")
        self.textbox.configure(state="disabled")
        self._flash_feedback("Cleared")

    def copy_logs(self) -> None:
        """Copy the entire console text buffer to the system clipboard."""
        content = self.textbox.get("1.0", "end-1c")
        root = self.winfo_toplevel()
        root.clipboard_clear()
        root.clipboard_append(content)
        root.update()
        self._flash_feedback("Copied to clipboard")

    def _flash_feedback(self, text: str) -> None:
        self.feedback_label.configure(text=text)
        self.after(2000, lambda: self.feedback_label.configure(text=""))
