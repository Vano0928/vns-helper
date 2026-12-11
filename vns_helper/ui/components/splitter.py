"""Two-pane collapsible vertical splitter with strict DPI-aware dynamic clamping."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk

import customtkinter as ctk

from vns_helper.ui.theme import COLORS


class CollapsibleVerticalSplitter(tk.Frame):
    """Hosts ONLY two vertical panes: a primary top pane and a collapsible bottom drawer.

    - Collapsed mode: bottom pane sits at its exact natural collapsed header height
      and the top pane takes 100% of remaining vertical space with no sash.
    - Expanded mode: a single subtle drag handle separates top and bottom panes,
      strictly clamping heights to dynamic ``winfo_reqheight()`` minimums on both
      sash drags and debounced ``<Configure>`` resize events.
    """

    DIVIDER_HEIGHT = 10
    COLLAPSED_GAP = 8
    GRIP_WIDTH_IDLE = 48
    GRIP_WIDTH_ACTIVE = 76
    GRIP_HEIGHT = 3

    def __init__(
        self,
        master: ctk.CTkBaseClass | tk.Misc,
        *,
        bg_color: str = COLORS["bg_app"],
        grip_color: str = COLORS["border"],
        grip_hover_color: str = COLORS["accent"],
        default_top_ratio: float = 0.70,
        min_top_height: Callable[[], int] | int = 180,
        min_bottom_height: Callable[[], int] | int = 120,
        collapsed_bottom_height: Callable[[], int] | int = 36,
    ) -> None:
        # Provide non-degenerate requested dimensions (>1px) because children are
        # positioned with place() (which does not propagate geometry requests); in
        # Tk 9.0, a grid-managed container with reqwidth/reqheight <= 1 fails to
        # re-map after grid_remove() until a parent <Configure> resize occurs.
        super().__init__(
            master,
            bg=bg_color,
            bd=0,
            highlightthickness=0,
            width=200,
            height=160,
        )
        self._bg_color = bg_color
        self._grip_color = grip_color
        self._grip_hover_color = grip_hover_color
        self._default_top_ratio = max(0.3, min(0.85, float(default_top_ratio)))
        self._top_ratio = self._default_top_ratio
        self._min_top_spec = min_top_height
        self._min_bottom_spec = min_bottom_height
        self._collapsed_bottom_spec = collapsed_bottom_height

        self._expanded = False
        self._dragging = False
        self._drag_start_y = 0
        self._drag_start_top_h = 0
        self._configure_after_id: str | None = None

        self.top_slot = tk.Frame(self, bg=bg_color, bd=0, highlightthickness=0)
        self.top_slot.grid_columnconfigure(0, weight=1)
        self.top_slot.grid_rowconfigure(0, weight=1)

        self.bottom_slot = tk.Frame(self, bg=bg_color, bd=0, highlightthickness=0)
        self.bottom_slot.grid_columnconfigure(0, weight=1)
        self.bottom_slot.grid_rowconfigure(0, weight=1)

        self._divider = tk.Frame(
            self,
            bg=bg_color,
            bd=0,
            highlightthickness=0,
            cursor="sb_v_double_arrow",
        )
        self._grip = tk.Frame(
            self._divider,
            bg=grip_color,
            width=self.GRIP_WIDTH_IDLE,
            height=self.GRIP_HEIGHT,
            bd=0,
            highlightthickness=0,
            cursor="sb_v_double_arrow",
        )
        self._grip.place(relx=0.5, rely=0.5, anchor="center")

        for widget in (self._divider, self._grip):
            widget.bind("<Enter>", lambda _e: self._set_divider_active(True))
            widget.bind("<Leave>", lambda _e: self._set_divider_active(False))
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._on_drag)
            widget.bind("<ButtonRelease-1>", self._end_drag)
            widget.bind("<Double-Button-1>", lambda _e: self.reset_layout())

        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", lambda _e: self.relayout())

    def _eval_height(self, spec: Callable[[], int] | int, fallback: int) -> int:
        try:
            value = int(spec() if callable(spec) else spec)
            return max(24, value)
        except (tk.TclError, ValueError, TypeError):
            return fallback

    def _set_divider_active(self, active: bool) -> None:
        if not active and self._dragging:
            return
        self._grip.configure(
            bg=(self._grip_hover_color if active else self._grip_color),
            width=(self.GRIP_WIDTH_ACTIVE if active else self.GRIP_WIDTH_IDLE),
        )

    def set_expanded(self, expanded: bool) -> None:
        """Toggle between collapsed bottom bar and resizable split view."""
        self._expanded = bool(expanded)
        self._dragging = False
        self._set_divider_active(False)
        self.relayout()

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def _compute_split(self, total_h: int) -> tuple[int, int]:
        """Compute strictly clamped (top_h, bottom_h) for current total height."""
        if not self._expanded:
            bottom_h = self._eval_height(self._collapsed_bottom_spec, 36)
            available = max(48, total_h - self.COLLAPSED_GAP)
            bottom_h = min(bottom_h, max(30, available // 3))
            top_h = max(32, available - bottom_h)
            return top_h, bottom_h

        available = max(80, total_h - self.DIVIDER_HEIGHT)
        min_top = self._eval_height(self._min_top_spec, 180)
        min_bottom = self._eval_height(self._min_bottom_spec, 120)

        if min_top + min_bottom > available:
            # Proportionally scale minimums only if viewport is smaller than both combined.
            scale = available / max(1, (min_top + min_bottom))
            min_top = max(40, int(min_top * scale))
            min_bottom = max(40, available - min_top)

        desired_top = int(round(available * self._top_ratio))
        max_top = max(min_top, available - min_bottom)
        top_h = max(min_top, min(max_top, desired_top))
        bottom_h = max(min_bottom, available - top_h)
        # Reconcile any 1px rounding
        top_h = max(1, available - bottom_h)
        return top_h, bottom_h

    def _apply_geometry(self, total_w: int, top_h: int, bottom_h: int) -> None:
        if total_w <= 10:
            return
        self.top_slot.place(x=0, y=0, width=total_w, height=max(1, top_h))
        if self._expanded:
            self._divider.place(
                x=0, y=top_h, width=total_w, height=self.DIVIDER_HEIGHT
            )
            self.bottom_slot.place(
                x=0,
                y=top_h + self.DIVIDER_HEIGHT,
                width=total_w,
                height=max(1, bottom_h),
            )
        else:
            self._divider.place_forget()
            self.bottom_slot.place(
                x=0,
                y=top_h + self.COLLAPSED_GAP,
                width=total_w,
                height=max(1, bottom_h),
            )

    def relayout(self) -> None:
        """Apply clamped geometry immediately."""
        try:
            total_w = self.winfo_width()
            total_h = self.winfo_height()
        except tk.TclError:
            return
        if total_w <= 10 or total_h <= 20:
            return
        top_h, bottom_h = self._compute_split(total_h)
        self._apply_geometry(total_w, top_h, bottom_h)

    def _on_configure(self, _event: tk.Event) -> None:
        if self._dragging:
            return
        if self._configure_after_id is not None:
            try:
                self.after_cancel(self._configure_after_id)
            except tk.TclError:
                pass
        self._configure_after_id = self.after(12, self._flush_configure)

    def _flush_configure(self) -> None:
        self._configure_after_id = None
        self.relayout()

    def _start_drag(self, event: tk.Event) -> None:
        if not self._expanded:
            return
        total_h = self.winfo_height()
        if total_h <= 40:
            return
        self._dragging = True
        self._drag_start_y = event.y_root
        top_h, _ = self._compute_split(total_h)
        self._drag_start_top_h = top_h
        self._set_divider_active(True)

    def _on_drag(self, event: tk.Event) -> None:
        if not self._dragging or not self._expanded:
            return
        total_w = self.winfo_width()
        total_h = self.winfo_height()
        available = max(80, total_h - self.DIVIDER_HEIGHT)
        min_top = self._eval_height(self._min_top_spec, 180)
        min_bottom = self._eval_height(self._min_bottom_spec, 120)
        if min_top + min_bottom > available:
            scale = available / max(1, (min_top + min_bottom))
            min_top = max(40, int(min_top * scale))
            min_bottom = max(40, available - min_top)

        max_top = max(min_top, available - min_bottom)
        dy = event.y_root - self._drag_start_y
        new_top = max(min_top, min(max_top, self._drag_start_top_h + dy))
        new_bottom = max(1, available - new_top)

        self._top_ratio = new_top / max(1, available)
        self._apply_geometry(total_w, new_top, new_bottom)

    def _end_drag(self, _event: tk.Event) -> None:
        self._dragging = False
        self._set_divider_active(False)

    def reset_layout(self) -> None:
        """Reset split proportion to the default ratio."""
        self._top_ratio = self._default_top_ratio
        self.relayout()


class VerticalSplitter(tk.Frame):
    """Stacks child panes vertically with draggable horizontal resize dividers.

    Uses raw ``tkinter.Frame`` geometry slots so pixel positions and heights are
    handled in exact screen coordinates without CustomTkinter ``place()`` scaling
    conflicts. Double-clicking any divider resets pane heights to their defaults.
    """

    DIVIDER_HEIGHT = 12
    GRIP_WIDTH_IDLE = 56
    GRIP_WIDTH_ACTIVE = 84
    GRIP_HEIGHT = 4

    def __init__(
        self,
        master: ctk.CTkBaseClass | tk.Misc,
        *,
        bg_color: str = COLORS["bg_app"],
        grip_color: str = COLORS["border"],
        grip_hover_color: str = COLORS["accent"],
    ) -> None:
        # Provide non-degenerate requested dimensions (>1px) because children are
        # positioned with place() (which does not propagate geometry requests); in
        # Tk 9.0, a grid-managed container with reqwidth/reqheight <= 1 fails to
        # re-map after grid_remove() until a parent <Configure> resize occurs.
        super().__init__(
            master,
            bg=bg_color,
            bd=0,
            highlightthickness=0,
            width=200,
            height=160,
        )
        self._bg_color = bg_color
        self._grip_color = grip_color
        self._grip_hover_color = grip_hover_color

        self._slots: list[tk.Frame] = []
        self._min_heights: list[int] = []
        self._default_ratios: list[float] = []
        self._ratios: list[float] = []
        self._dividers: list[tuple[tk.Frame, tk.Frame]] = []

        self._drag_index: int | None = None
        self._drag_start_y: int = 0
        self._drag_start_heights: list[int] = []

        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", self._on_configure)

    def add_pane(
        self,
        *,
        weight: float = 1.0,
        min_height: int = 90,
        padx: int = 6,
    ) -> tk.Frame:
        """Create and register a new vertical pane slot, returning its host Frame."""
        if self._slots:
            divider_idx = len(self._slots) - 1
            self._create_divider(divider_idx)

        slot = tk.Frame(self, bg=self._bg_color, bd=0, highlightthickness=0)
        slot.grid_propagate(False)
        slot.grid_columnconfigure(0, weight=1)
        slot.grid_rowconfigure(0, weight=1)
        self._slots.append(slot)
        self._min_heights.append(max(40, int(min_height)))
        self._default_ratios.append(max(0.05, float(weight)))
        self._ratios = self._normalize_ratios(self._default_ratios)
        self._default_ratios = list(self._ratios)

        # Store horizontal inset on the slot for consistent card margins.
        slot._splitter_padx = padx  # type: ignore[attr-defined]
        return slot

    def _create_divider(self, index: int) -> None:
        bar = tk.Frame(
            self,
            bg=self._bg_color,
            bd=0,
            highlightthickness=0,
            cursor="sb_v_double_arrow",
        )
        grip = tk.Frame(
            bar,
            bg=self._grip_color,
            width=self.GRIP_WIDTH_IDLE,
            height=self.GRIP_HEIGHT,
            bd=0,
            highlightthickness=0,
            cursor="sb_v_double_arrow",
        )
        grip.place(relx=0.5, rely=0.5, anchor="center")

        for widget in (bar, grip):
            widget.bind("<Enter>", lambda _e, i=index: self._set_divider_active(i, True))
            widget.bind("<Leave>", lambda _e, i=index: self._set_divider_active(i, False))
            widget.bind("<ButtonPress-1>", lambda e, i=index: self._start_drag(i, e))
            widget.bind("<B1-Motion>", self._on_drag)
            widget.bind("<ButtonRelease-1>", self._end_drag)
            widget.bind("<Double-Button-1>", lambda _e: self.reset_layout())

        self._dividers.append((bar, grip))

    def _set_divider_active(self, index: int, active: bool) -> None:
        if not (0 <= index < len(self._dividers)):
            return
        if not active and self._drag_index == index:
            return
        _, grip = self._dividers[index]
        grip.configure(
            bg=(self._grip_hover_color if active else self._grip_color),
            width=(self.GRIP_WIDTH_ACTIVE if active else self.GRIP_WIDTH_IDLE),
        )

    @staticmethod
    def _normalize_ratios(values: list[float]) -> list[float]:
        total = sum(values)
        if total <= 0:
            return [1.0 / len(values)] * len(values)
        return [v / total for v in values]

    def _compute_heights(self, total_height: int) -> list[int]:
        n = len(self._slots)
        if n == 0:
            return []

        available = max(n, total_height - len(self._dividers) * self.DIVIDER_HEIGHT)
        mins = list(self._min_heights)
        min_sum = sum(mins)
        if min_sum > available:
            scale = available / min_sum
            mins = [max(1, int(m * scale)) for m in mins]

        raw = [int(round(available * r)) for r in self._ratios]
        heights = [max(m, h) for m, h in zip(mins, raw)]

        # Reconcile rounding or min-height clamp excess so sum(heights) == available.
        diff = available - sum(heights)
        if diff > 0:
            heights[-1] += diff
        elif diff < 0:
            excess = -diff
            for idx in range(n - 1, -1, -1):
                reducible = heights[idx] - mins[idx]
                if reducible > 0:
                    take = min(reducible, excess)
                    heights[idx] -= take
                    excess -= take
                if excess == 0:
                    break
        return heights

    def _apply_heights(self, heights: list[int]) -> None:
        total_w = self.winfo_width()
        if total_w <= 10 or not heights:
            return

        y = 0
        for idx, (slot, h) in enumerate(zip(self._slots, heights)):
            padx = int(getattr(slot, "_splitter_padx", 6))
            slot_w = max(1, total_w - 2 * padx)
            slot.place(x=padx, y=y, width=slot_w, height=max(1, h))
            y += h

            if idx < len(self._dividers):
                bar, _ = self._dividers[idx]
                bar.place(x=padx, y=y, width=slot_w, height=self.DIVIDER_HEIGHT)
                y += self.DIVIDER_HEIGHT

    def relayout(self) -> None:
        """Apply clamped pane geometry immediately."""
        try:
            total_h = self.winfo_height()
        except tk.TclError:
            return
        if total_h <= 20 or not self._slots:
            return
        self._apply_heights(self._compute_heights(total_h))

    def _on_configure(self, _event: tk.Event) -> None:
        self.relayout()

    def _start_drag(self, index: int, event: tk.Event) -> None:
        total_h = self.winfo_height()
        if total_h <= 20:
            return
        self._drag_index = index
        self._drag_start_y = event.y_root
        self._drag_start_heights = self._compute_heights(total_h)
        self._set_divider_active(index, True)

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_index is None or not self._drag_start_heights:
            return

        i = self._drag_index
        j = i + 1
        heights = list(self._drag_start_heights)
        total_h = self.winfo_height()
        available = max(
            len(self._slots), total_h - len(self._dividers) * self.DIVIDER_HEIGHT
        )

        # Effective min heights scaled down only if the window itself is tiny.
        mins = list(self._min_heights)
        min_sum = sum(mins)
        if min_sum > available:
            scale = available / min_sum
            mins = [max(1, int(m * scale)) for m in mins]

        min_dy = -(heights[i] - mins[i])
        max_dy = heights[j] - mins[j]
        dy = max(min_dy, min(max_dy, event.y_root - self._drag_start_y))

        heights[i] += dy
        heights[j] -= dy

        self._ratios = self._normalize_ratios([float(h) for h in heights])
        self._apply_heights(heights)

    def _end_drag(self, _event: tk.Event) -> None:
        idx = self._drag_index
        self._drag_index = None
        self._drag_start_heights = []
        if idx is not None:
            self._set_divider_active(idx, False)

    def reset_layout(self) -> None:
        """Restore the initial default vertical proportions."""
        self._ratios = list(self._default_ratios)
        self.relayout()
