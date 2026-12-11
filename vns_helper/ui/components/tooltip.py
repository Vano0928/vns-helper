"""Lightweight hover tooltip and dark-themed Starter Prompt modal dialog."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk

import customtkinter as ctk

from vns_helper.ui.components.scrolling import bind_scrollable_textbox
from vns_helper.ui.theme import (
    COLORS,
    RADIUS_CARD,
    RADIUS_CONTROL,
    AppFonts,
    style_button,
)


class HoverTooltip:
    """Non-intrusive delayed tooltip bound to any Tk/CTk widget."""

    def __init__(self, widget: tk.Widget, text: str = "", delay_ms: int = 420) -> None:
        self._widget = widget
        self._text = text
        self._delay_ms = delay_ms
        self._after_id: str | None = None
        self._tip_win: tk.Toplevel | None = None

        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def set_text(self, text: str) -> None:
        self._text = text
        if not text:
            self._hide()

    def _schedule(self, _event: tk.Event | None = None) -> None:
        self._cancel()
        if not self._text:
            return
        try:
            self._after_id = self._widget.after(self._delay_ms, self._show)
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self._widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        if not self._text:
            return
        try:
            if not self._widget.winfo_exists():
                return
            x = self._widget.winfo_pointerx() + 12
            y = self._widget.winfo_pointery() + 18
        except tk.TclError:
            return

        self._hide()
        try:
            win = tk.Toplevel(self._widget)
            win.wm_overrideredirect(True)
            win.wm_attributes("-topmost", True)
            win.configure(bg=COLORS["border"])

            frame = tk.Frame(win, bg=COLORS["bg_header"], padx=8, pady=5)
            frame.pack(padx=1, pady=1)

            lbl = tk.Label(
                frame,
                text=self._text,
                justify="left",
                wraplength=440,
                bg=COLORS["bg_header"],
                fg=COLORS["text_primary"],
                font=("Segoe UI", 9),
            )
            lbl.pack()

            win.update_idletasks()
            screen_w = win.winfo_screenwidth()
            screen_h = win.winfo_screenheight()
            tip_w = win.winfo_reqwidth()
            tip_h = win.winfo_reqheight()
            if x + tip_w > screen_w - 12:
                x = max(12, screen_w - tip_w - 12)
            if y + tip_h > screen_h - 12:
                y = max(12, y - tip_h - 26)
            win.wm_geometry(f"+{x}+{y}")
            self._tip_win = win
        except tk.TclError:
            self._tip_win = None

    def _hide(self, _event: tk.Event | None = None) -> None:
        self._cancel()
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except tk.TclError:
                pass
            self._tip_win = None


class StarterPromptDialog(ctk.CTkToplevel):
    """Cohesive cool-slate dark modal for previewing or editing the Starter Prompt."""

    def __init__(
        self,
        master: tk.Misc,
        fonts: AppFonts,
        *,
        title: str,
        subtitle: str,
        prompt_text: str,
        editable: bool = False,
        on_save: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.fonts = fonts
        self._editable = editable
        self._on_save = on_save

        self.title(title)
        self.configure(fg_color=COLORS["bg_app"])
        self.geometry("640x420")
        self.minsize(480, 320)
        self.transient(master.winfo_toplevel())

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Top header strip
        header = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_header"],
            corner_radius=0,
        )
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text=title,
            font=fonts.section,
            text_color=COLORS["text_primary"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 2))

        ctk.CTkLabel(
            header,
            text=subtitle,
            font=fonts.small,
            text_color=COLORS["text_secondary"],
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 10))

        ctk.CTkFrame(header, height=1, fg_color=COLORS["border"], corner_radius=0).grid(
            row=2, column=0, sticky="ew"
        )

        # Body card
        body = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_card"],
            corner_radius=RADIUS_CARD,
            border_width=1,
            border_color=COLORS["border"],
        )
        body.grid(row=1, column=0, sticky="nsew", padx=16, pady=12)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        self.textbox = ctk.CTkTextbox(
            body,
            font=fonts.body,
            fg_color=COLORS["bg_console"],
            text_color=COLORS["text_primary"],
            corner_radius=RADIUS_CONTROL,
            border_width=1,
            border_color=COLORS["border"],
            wrap="word",
        )
        self.textbox.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        bind_scrollable_textbox(body, self.textbox)
        self.textbox.insert("1.0", prompt_text)
        if not editable:
            self.textbox.configure(state="disabled")

        # Bottom action footer
        footer_wrap = ctk.CTkFrame(self, fg_color=COLORS["bg_footer"], corner_radius=0)
        footer_wrap.grid(row=2, column=0, sticky="ew")
        footer_wrap.grid_columnconfigure(0, weight=1)

        ctk.CTkFrame(
            footer_wrap, height=1, fg_color=COLORS["border"], corner_radius=0
        ).grid(row=0, column=0, sticky="ew")

        footer = ctk.CTkFrame(footer_wrap, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", padx=16, pady=10)
        footer.grid_columnconfigure(0, weight=1)

        self.feedback_lbl = ctk.CTkLabel(
            footer,
            text="",
            font=fonts.small,
            text_color=COLORS["success_fg"],
            anchor="w",
        )
        self.feedback_lbl.grid(row=0, column=0, sticky="w")

        copy_btn = ctk.CTkButton(
            footer,
            text="Copy Prompt",
            font=fonts.small_bold,
            height=30,
            width=102,
            corner_radius=RADIUS_CONTROL,
            command=self._copy_prompt,
        )
        style_button(copy_btn, "secondary", enabled=True)
        copy_btn.grid(row=0, column=1, padx=(0, 8))

        if editable:
            cancel_btn = ctk.CTkButton(
                footer,
                text="Cancel",
                font=fonts.small_bold,
                height=30,
                width=78,
                corner_radius=RADIUS_CONTROL,
                command=self.destroy,
            )
            style_button(cancel_btn, "ghost", enabled=True)
            cancel_btn.grid(row=0, column=2, padx=(0, 8))

            save_btn = ctk.CTkButton(
                footer,
                text="Save Prompt",
                font=fonts.small_bold,
                height=30,
                width=108,
                corner_radius=RADIUS_CONTROL,
                command=self._save_and_close,
            )
            style_button(save_btn, "primary", enabled=True)
            save_btn.grid(row=0, column=3)
        else:
            close_btn = ctk.CTkButton(
                footer,
                text="Close",
                font=fonts.small_bold,
                height=30,
                width=80,
                corner_radius=RADIUS_CONTROL,
                command=self.destroy,
            )
            style_button(close_btn, "primary", enabled=True)
            close_btn.grid(row=0, column=2)

        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(20, self._center_over_parent)

    def _center_over_parent(self) -> None:
        try:
            parent = self.master.winfo_toplevel()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            x = max(20, px + (pw - w) // 2)
            y = max(20, py + (ph - h) // 2)
            self.geometry(f"+{x}+{y}")
            self.focus_set()
        except tk.TclError:
            pass

    def _copy_prompt(self) -> None:
        content = self.textbox.get("1.0", "end-1c")
        try:
            self.clipboard_clear()
            self.clipboard_append(content)
            self.update()
            self.feedback_lbl.configure(text="Copied to clipboard")
            self.after(1800, lambda: self.feedback_lbl.configure(text=""))
        except tk.TclError:
            pass

    def _save_and_close(self) -> None:
        if self._on_save is not None:
            self._on_save(self.textbox.get("1.0", "end-1c"))
        self.destroy()
