"""Unified mousewheel and touchpad two-finger scroll routing for Tk/CustomTkinter blocks.

Tk 9.0 (bundled with Python 3.14+ on Windows/macOS) dispatches Precision Touchpad
two-finger scroll gestures as ``<TouchpadScroll>`` events with packed 16-bit
``(deltaX, deltaY)`` payloads instead of ``<MouseWheel>``. Native ``tk.Canvas``
widgets have no built-in ``<TouchpadScroll>`` binding, and ``<Enter>``/``<Leave>``
``bind_all`` patterns are brittle across nested widgets, tooltips, and tab switches.

This module installs a single lightweight per-toplevel router that inspects the
widget under the pointer and scrolls the innermost registered block smoothly in
pixel increments for both mouse wheel and touchpad gestures.
"""

from __future__ import annotations

from dataclasses import dataclass
import sys
import tkinter as tk
from typing import Any

import customtkinter as ctk

_ROUTER_ATTR = "_vns_scroll_router"


def decode_touchpad_delta(delta: int) -> tuple[int, int]:
    """Decode Tk 9.0 ``<TouchpadScroll>`` packed ``%D`` into signed ``(dx, dy)`` pixels."""
    raw_x = (int(delta) >> 16) & 0xFFFF
    raw_y = int(delta) & 0xFFFF
    dx = raw_x - 0x10000 if raw_x >= 0x8000 else raw_x
    dy = raw_y - 0x10000 if raw_y >= 0x8000 else raw_y
    return dx, dy


def compute_scroll_pixels(
    event_delta: int,
    *,
    event_num: int = 0,
    is_touchpad: bool = False,
    dpi_scale: float = 1.0,
    platform: str | None = None,
) -> int:
    """Convert a Tk wheel or touchpad event into a vertical pixel scroll step.

    Positive return values scroll *down* (towards the bottom of content);
    negative values scroll *up* (towards the top).
    """
    scale = max(0.75, float(dpi_scale))

    if is_touchpad:
        _dx, dy = decode_touchpad_delta(event_delta)
        if dy == 0:
            return 0
        px = -int(round(dy * scale))
        return px if px != 0 else (-1 if dy > 0 else 1)

    if event_num == 4:
        return -max(1, int(round(60 * scale)))
    if event_num == 5:
        return max(1, int(round(60 * scale)))

    if not event_delta:
        return 0

    plat = sys.platform if platform is None else platform
    if plat == "darwin":
        px = -int(round(event_delta * 20 * scale))
    else:
        # Windows/X11: standard detent is +/-120 (-> +/-60px at 100% DPI),
        # while high-resolution touchpad/wheel drivers emit smaller increments.
        px = -int(round(event_delta * 0.5 * scale))
    return px if px != 0 else (-1 if event_delta > 0 else 1)


def _get_dpi_scale(widget: tk.Misc) -> float:
    try:
        return max(0.75, float(widget.tk.call("tk", "scaling")) * 0.75)
    except (tk.TclError, ValueError, TypeError):
        return 1.0


@dataclass
class _ScrollTarget:
    """Registered scrollable block inside a toplevel window."""

    container: tk.Misc
    canvas: tk.Canvas | None = None
    textbox: ctk.CTkTextbox | None = None
    text_widget: tk.Text | None = None

    def scroll_pixels(self, pixels: int) -> bool:
        if pixels == 0:
            return False

        if self.canvas is not None:
            try:
                if not self.canvas.winfo_exists():
                    return False
                bbox = self.canvas.bbox("all")
                if not bbox:
                    return False
                content_h = bbox[3] - bbox[1]
                view_h = self.canvas.winfo_height()
                if content_h <= view_h:
                    return False
                self.canvas.yview_scroll(pixels, "units")
                return True
            except tk.TclError:
                return False

        if self.text_widget is not None:
            try:
                if not self.text_widget.winfo_exists():
                    return False
                if self.text_widget.yview() == (0.0, 1.0):
                    return False
                try:
                    self.text_widget.yview_scroll(pixels, "pixels")
                except tk.TclError:
                    # Fallback for Tk 8.6 where Text.yview_scroll lacks "pixels".
                    units = int(round(pixels / 20))
                    if units == 0:
                        units = -1 if pixels < 0 else 1
                    self.text_widget.yview_scroll(units, "units")
                return True
            except tk.TclError:
                return False

        return False


class ScrollRouter:
    """Per-toplevel dispatcher for mouse wheel and touchpad scroll gestures."""

    def __init__(self, toplevel: tk.Misc) -> None:
        self._toplevel = toplevel
        self._targets: dict[str, _ScrollTarget] = {}

        toplevel.bind(
            "<MouseWheel>",
            lambda e: self._handle_event(e, is_touchpad=False),
            add="+",
        )
        toplevel.bind(
            "<Button-4>",
            lambda e: self._handle_event(e, is_touchpad=False),
            add="+",
        )
        toplevel.bind(
            "<Button-5>",
            lambda e: self._handle_event(e, is_touchpad=False),
            add="+",
        )
        # Tk 9.0+ Precision Touchpad scroll event (gracefully skipped on Tk 8.6).
        try:
            toplevel.bind(
                "<TouchpadScroll>",
                lambda e: self._handle_event(e, is_touchpad=True),
                add="+",
            )
        except tk.TclError:
            pass

    @classmethod
    def for_widget(cls, widget: tk.Misc) -> ScrollRouter:
        toplevel = widget.winfo_toplevel()
        router: ScrollRouter | None = getattr(toplevel, _ROUTER_ATTR, None)
        if router is None:
            router = cls(toplevel)
            setattr(toplevel, _ROUTER_ATTR, router)
        return router

    def register_canvas(self, container: tk.Misc, canvas: tk.Canvas) -> None:
        try:
            canvas.configure(yscrollincrement=1)
        except tk.TclError:
            pass
        self._targets[str(container)] = _ScrollTarget(
            container=container,
            canvas=canvas,
        )

    def register_textbox(self, container: tk.Misc, textbox: ctk.CTkTextbox) -> None:
        text_widget = getattr(textbox, "_textbox", None)
        if not isinstance(text_widget, tk.Text):
            text_widget = None
        target = _ScrollTarget(
            container=container,
            textbox=textbox,
            text_widget=text_widget,
        )
        self._targets[str(container)] = target

        if text_widget is not None:
            # If the textbox holds keyboard focus while the pointer is over a
            # *different* block in the same window, redirect scroll there so
            # Tk's Text class binding doesn't scroll the wrong block.
            text_widget.bind(
                "<MouseWheel>",
                lambda e, c=container: self._guard_text_scroll(e, c, is_touchpad=False),
                add="+",
            )
            try:
                text_widget.bind(
                    "<TouchpadScroll>",
                    lambda e, c=container: self._guard_text_scroll(
                        e, c, is_touchpad=True
                    ),
                    add="+",
                )
            except tk.TclError:
                pass

    def _resolve_widget(self, raw_widget: Any) -> tk.Misc | None:
        if isinstance(raw_widget, tk.Misc):
            return raw_widget
        if isinstance(raw_widget, str) and raw_widget:
            try:
                return self._toplevel.nametowidget(raw_widget)
            except (KeyError, tk.TclError):
                return None
        return None

    def _widget_under_pointer(self, event: tk.Event) -> tk.Misc | None:
        x_root = getattr(event, "x_root", None)
        y_root = getattr(event, "y_root", None)
        if not isinstance(x_root, int) or not isinstance(y_root, int):
            return None
        try:
            found = self._toplevel.winfo_containing(x_root, y_root)
            if found is not None and found.winfo_toplevel() is self._toplevel:
                return found
        except tk.TclError:
            pass
        return None

    def _is_descendant_of(self, widget: tk.Misc | None, ancestor: tk.Misc) -> bool:
        cur = widget
        while cur is not None:
            if cur is ancestor or str(cur) == str(ancestor):
                return True
            if cur is self._toplevel:
                break
            cur = getattr(cur, "master", None)
        return False

    def _find_target(self, start_widget: tk.Misc | None) -> _ScrollTarget | None:
        cur = start_widget
        while cur is not None:
            key = str(cur)
            target = self._targets.get(key)
            if target is not None:
                try:
                    if target.container.winfo_exists() and target.container.winfo_ismapped():
                        return target
                except tk.TclError:
                    self._targets.pop(key, None)
            if cur is self._toplevel:
                break
            cur = getattr(cur, "master", None)
        return None

    def _guard_text_scroll(
        self,
        event: tk.Event,
        container: tk.Misc,
        *,
        is_touchpad: bool,
    ) -> str | None:
        pointer_w = self._widget_under_pointer(event)
        if pointer_w is None or self._is_descendant_of(pointer_w, container):
            # Pointer is over this textbox (or synthetic event): let Text handle natively.
            return None
        target = self._find_target(pointer_w)
        if target is None:
            return "break"
        pixels = compute_scroll_pixels(
            getattr(event, "delta", 0),
            event_num=getattr(event, "num", 0),
            is_touchpad=is_touchpad,
            dpi_scale=_get_dpi_scale(self._toplevel),
        )
        target.scroll_pixels(pixels)
        return "break"

    def _handle_event(self, event: tk.Event, *, is_touchpad: bool) -> str | None:
        pointer_w = self._widget_under_pointer(event)
        event_w = self._resolve_widget(getattr(event, "widget", None))
        target = self._find_target(pointer_w if pointer_w is not None else event_w)
        if target is None:
            return None

        # Native Tk Text class bindings already scrolled this exact Text widget
        # for <MouseWheel> and Tk 9.0 <TouchpadScroll>; avoid double-scrolling.
        event_num = getattr(event, "num", 0)
        if (
            target.text_widget is not None
            and event_w is target.text_widget
            and event_num not in (4, 5)
        ):
            return None

        pixels = compute_scroll_pixels(
            getattr(event, "delta", 0),
            event_num=event_num,
            is_touchpad=is_touchpad,
            dpi_scale=_get_dpi_scale(self._toplevel),
        )
        if target.scroll_pixels(pixels):
            return "break"
        return None


def bind_scrollable_canvas(container: tk.Misc, canvas: tk.Canvas) -> ScrollRouter:
    """Register a ``tk.Canvas`` block for smooth mouse wheel and touchpad scrolling."""
    router = ScrollRouter.for_widget(container)
    router.register_canvas(container, canvas)
    return router


def bind_scrollable_textbox(container: tk.Misc, textbox: ctk.CTkTextbox) -> ScrollRouter:
    """Register a ``CTkTextbox`` block for smooth mouse wheel and touchpad scrolling."""
    router = ScrollRouter.for_widget(container)
    router.register_textbox(container, textbox)
    return router
