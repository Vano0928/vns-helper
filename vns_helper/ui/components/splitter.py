"""Smooth vertical resizable split container with draggable grip handles."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk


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
        bg_color: str = "#2B2B2B",
        grip_color: str = "#475569",
        grip_hover_color: str = "#3B82F6",
    ) -> None:
        super().__init__(master, bg=bg_color, bd=0, highlightthickness=0)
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

    def _on_configure(self, _event: tk.Event) -> None:
        total_h = self.winfo_height()
        if total_h <= 20 or not self._slots:
            return
        heights = self._compute_heights(total_h)
        self._apply_heights(heights)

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
        available = max(len(self._slots), total_h - len(self._dividers) * self.DIVIDER_HEIGHT)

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
        total_h = self.winfo_height()
        if total_h > 20:
            self._apply_heights(self._compute_heights(total_h))
