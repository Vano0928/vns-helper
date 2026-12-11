"""Shared domain dataclasses."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TabInfo:
    """Snapshot of a detected open VNS course tab in Chrome."""

    index: int
    title: str
    url: str
