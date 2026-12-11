"""CLI and GUI entry point for VNS Helper — Course Lecture Exporter (Moodle -> NotebookLM).

Scans an open VNS/Moodle course page via Chrome DevTools Protocol (CDP),
classifies and deduplicates core lecture materials with Google Gemini, downloads
and converts them, and uploads them into NotebookLM. Also launches the native
CustomTkinter desktop GUI via `--ui`.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
import sys

from vns_helper.browser.cdp import (
    get_open_course_tabs,
    inspect_cdp_course_tabs,
    select_active_page,
)
from vns_helper.config import (
    CDP_URL,
    DEFAULT_ENABLE_REASONING,
    DEFAULT_ENV_EXAMPLE_PATH,
    DEFAULT_ENV_PATH,
    MODEL_NAME,
    MODEL_PRESETS,
    PROJECT_DIR,
    SolverConfig,
    load_env_settings,
    save_env_settings,
)
from vns_helper.models import TabInfo
from vns_helper.runtime import SessionCancelled, SolverCallbacks
from vns_helper.utils.text import is_vns_course_url

__all__ = [
    "CDP_URL",
    "DEFAULT_ENABLE_REASONING",
    "DEFAULT_ENV_EXAMPLE_PATH",
    "DEFAULT_ENV_PATH",
    "MODEL_NAME",
    "MODEL_PRESETS",
    "PROJECT_DIR",
    "SessionCancelled",
    "SolverCallbacks",
    "SolverConfig",
    "TabInfo",
    "configure_console_encoding",
    "get_open_course_tabs",
    "inspect_cdp_course_tabs",
    "is_vns_course_url",
    "load_env_settings",
    "main",
    "parse_args",
    "save_env_settings",
    "select_active_page",
]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for Lecture Exporter and desktop GUI modes."""
    parser = argparse.ArgumentParser(
        description=(
            "VNS Helper — Export VNS/Moodle course lecture materials into Google NotebookLM "
            "using Playwright CDP & Google Gemini."
        )
    )
    parser.add_argument(
        "--ui",
        action="store_true",
        help="Launch the CustomTkinter desktop GUI.",
    )
    parser.add_argument(
        "--cdp-url",
        default=CDP_URL,
        help=f"Chrome CDP endpoint URL (default: {CDP_URL}).",
    )
    reasoning_group = parser.add_mutually_exclusive_group()
    reasoning_group.add_argument(
        "--reasoning",
        dest="enable_reasoning",
        action="store_true",
        default=DEFAULT_ENABLE_REASONING,
        help="Enable deeper Gemini reasoning/thinking during course classification.",
    )
    reasoning_group.add_argument(
        "--no-reasoning",
        dest="enable_reasoning",
        action="store_false",
        help="Disable/minimize Gemini reasoning for faster, lower-cost classification.",
    )

    exporter_group = parser.add_argument_group("Lecture Exporter options")
    exporter_group.add_argument(
        "--course-url",
        default=None,
        help="Explicit VNS course URL (/course/view.php?id=...) instead of the active Chrome tab.",
    )
    exporter_group.add_argument(
        "--notebook-url",
        default=None,
        help="Existing NotebookLM notebook URL to append only new/un-uploaded files.",
    )
    exporter_group.add_argument(
        "--notebook-title",
        default=None,
        help="Custom title for the newly created NotebookLM notebook.",
    )
    exporter_group.add_argument(
        "--download-only",
        action="store_true",
        help="Download and prepare lecture files locally without uploading to NotebookLM.",
    )
    exporter_group.add_argument(
        "--include-optional",
        action="store_true",
        help="Include OPTIONAL reference/formula sheets alongside KEEP lecture files.",
    )
    exporter_group.add_argument(
        "--no-topic-outline",
        action="store_true",
        help="Do not generate or upload 00_Topic_Questions_and_Outline.md.",
    )
    exporter_group.add_argument(
        "--prompt-preset",
        choices=("roadmap", "cheatsheet", "selftest", "none"),
        default=None,
        help="Starter study prompt preset to send after NotebookLM upload finishes.",
    )
    exporter_group.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt after classification (unattended CLI mode).",
    )
    return parser.parse_args(argv)


async def _run_lecture_exporter_cli(args: argparse.Namespace) -> None:
    """Execute the Lecture Exporter CLI workflow with interactive review confirmation."""
    from vns_helper.exporter.pipeline import (
        export_selected_course,
        scan_and_classify_course,
    )
    from vns_helper.exporter.prompts import resolve_starter_prompt

    base_cfg = load_env_settings(DEFAULT_ENV_PATH, DEFAULT_ENV_EXAMPLE_PATH)
    cfg = replace(
        base_cfg,
        cdp_url=args.cdp_url,
        enable_reasoning=args.enable_reasoning,
    ).normalized()

    outline, review_items, lecture_topic_sections, _manifest = (
        await scan_and_classify_course(
            cfg,
            course_url=args.course_url,
        )
    )

    # Print formatted classification review table
    divider = "=" * 92
    print(f"\n{divider}")
    print(f"COURSE: {outline.course_title} ({outline.detected_language.upper()})")
    print(f"URL   : {outline.course_url}")
    print(divider)
    print(f"{'DECISION':<10} {'FMT':<7} {'TITLE':<42} {'SECTION':<20} REASON")
    print("-" * 92)

    selected_items = []
    for item in review_items:
        res = item.resource
        cls = item.classification
        should_select = cls.decision == "keep" or (
            args.include_optional and cls.decision == "optional"
        )
        item.selected = should_select
        if should_select:
            selected_items.append(item)

        tag = "DUPLICATE" if cls.category == "duplicate" else cls.decision.upper()
        title_str = (
            f"[{res.parent_folder}] {res.title}" if res.parent_folder else res.title
        )
        title_disp = title_str if len(title_str) <= 41 else title_str[:38] + "..."
        sec_disp = (
            res.section_title
            if len(res.section_title) <= 19
            else res.section_title[:16] + "..."
        )
        reason_disp = cls.reason
        if cls.category == "duplicate" and item.duplicate_of_title:
            reason_disp = f"{reason_disp} (dup of {item.duplicate_of_title})"
        print(
            f"{tag:<10} {(res.file_hint or '?').upper()[:6]:<7} "
            f"{title_disp:<42} {sec_disp:<20} {reason_disp}"
        )

    keep_n = sum(1 for i in review_items if i.classification.decision == "keep")
    opt_n = sum(1 for i in review_items if i.classification.decision == "optional")
    skip_n = sum(1 for i in review_items if i.classification.decision == "skip")
    print("-" * 92)
    print(
        f"Selected: {len(selected_items)} | Keep: {keep_n} | Optional: {opt_n} | "
        f"Skipped: {skip_n} | Topic outline sections: {len(lecture_topic_sections)}"
    )
    print(divider)

    include_outline = (
        False if args.no_topic_outline else cfg.exporter_include_topic_outline
    )
    if not selected_items and not include_outline:
        print("[WARN] No files selected and topic outline disabled. Nothing to export.")
        return

    if not args.yes and sys.stdin.isatty():
        dest_label = "local folder only" if args.download_only else "NotebookLM"
        ans = (
            input(
                f"\nProceed with exporting {len(selected_items)} selected file(s) to {dest_label}? [Y/n]: "
            )
            .strip()
            .lower()
        )
        if ans in ("n", "no", "q", "quit"):
            print("[INFO] Cancelled by user before download/upload.")
            return

    preset_key = args.prompt_preset or cfg.exporter_default_prompt_preset
    prompt_text = (
        None
        if args.download_only
        else resolve_starter_prompt(preset_key, language=outline.detected_language)
    )

    await export_selected_course(
        cfg,
        outline=outline,
        selected_items=selected_items,
        lecture_topic_sections=lecture_topic_sections,
        notebook_title=args.notebook_title or outline.course_title,
        existing_notebook_url=args.notebook_url,
        include_topic_outline=include_outline,
        download_only=args.download_only,
        prompt_text=prompt_text,
    )


def configure_console_encoding() -> None:
    """Ensure UTF-8 output on Windows consoles for Ukrainian and English text."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    """CLI / GUI entry point."""
    configure_console_encoding()
    args = parse_args()
    if args.ui:
        from vns_helper.ui.app import launch_gui

        launch_gui()
        return

    try:
        asyncio.run(_run_lecture_exporter_cli(args))
    except KeyboardInterrupt:
        print("\n[INFO] Stopped by user (Ctrl+C).")
    except (EnvironmentError, FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"[ERROR] {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
