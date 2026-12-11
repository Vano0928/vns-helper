"""Desktop GUI entry point for VNS Helper — Lecture Exporter.

Launch via:
    uv run gui.py
    uv run main.py --ui
"""

from __future__ import annotations

from vns_helper.ui.app import VNSHelperApp, launch_gui
from vns_helper.ui.worker import AsyncExporterWorker

__all__ = [
    "AsyncExporterWorker",
    "VNSHelperApp",
    "launch_gui",
    "main",
]


def main() -> None:
    """Direct entry point for `uv run gui.py`."""
    launch_gui()


if __name__ == "__main__":
    main()
