"""High-level orchestration for Lecture Exporter: scan/classify and download/upload."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys

from playwright.async_api import (
    Browser,
    Error as PlaywrightError,
    Page,
    async_playwright,
)

from vns_helper.browser.cdp import get_open_course_tabs, select_active_page
from vns_helper.browser.navigation import wait_after_navigation
from vns_helper.config import NAVIGATION_TIMEOUT_MS, PROJECT_DIR, SolverConfig
from vns_helper.exporter.downloader import (
    TOPIC_OUTLINE_FILENAME,
    MoodleSessionExpiredError,
    download_and_prepare_selected,
    generate_topic_outline_markdown,
    load_course_manifest,
    manifest_has_uploaded,
    normalize_notebook_url,
    save_course_manifest,
    sanitize_course_dirname,
)
from vns_helper.exporter.models import (
    CourseManifest,
    CourseOutline,
    DownloadedFile,
    ExportCandidateItem,
    ExportResult,
    ManifestEntry,
)
from vns_helper.exporter.scraper import canonicalize_course_url, scrape_course_outline
from vns_helper.notebooklm.uploader import upload_sources_to_notebooklm
from vns_helper.runtime import (
    SessionCancelled,
    SolverCallbacks,
    check_cancelled,
    emit_log,
    emit_status,
    get_active_callbacks,
    get_active_config,
    session_context,
)

NOTEBOOKLM_FREE_SOURCE_LIMIT = 50


def resolve_course_download_dir(config: SolverConfig, course_title: str) -> Path:
    """Resolve `<download_dir>/<sanitized_course_name>/` cleanly relative to project root."""
    base = Path(config.exporter_download_dir or "./downloads")
    if not base.is_absolute():
        base = (PROJECT_DIR / base).resolve()
    return base / sanitize_course_dirname(course_title)


async def wait_for_exporter_hold(reason: str) -> None:
    """Pause exporter execution via GUI `[HOLD]` callback or CLI prompt until resumed or aborted."""
    check_cancelled()
    emit_log(f"[HOLD] {reason}", level="hold")
    emit_status("[HOLD] Action required in Chrome — click Resume or Stop.")

    cb = get_active_callbacks()
    if cb is not None and cb.on_exporter_hold is not None:
        decision = await cb.on_exporter_hold(reason)
        if decision != "resume":
            raise SessionCancelled("Export aborted during [HOLD].")
        check_cancelled()
        return

    if sys.stdin.isatty():
        answer = (
            (
                await asyncio.to_thread(
                    input,
                    f"\n[HOLD] {reason}\nPress Enter to Resume, or type 'q' to abort: ",
                )
            )
            .strip()
            .lower()
        )
        if answer in ("q", "quit", "exit", "abort"):
            raise SessionCancelled("Export aborted by user during [HOLD].")
        return

    raise RuntimeError(
        f"[HOLD] {reason} (non-interactive session cannot wait for manual action)"
    )


async def _resolve_course_page(browser: Browser, course_url: str | None) -> Page:
    """Find an open matching course tab, or navigate/use the active Chrome tab."""
    if course_url and course_url.strip():
        target_canon = canonicalize_course_url(course_url)
        for tab in get_open_course_tabs(browser):
            if (
                canonicalize_course_url(tab.url) == target_canon
                or tab.url.strip() == course_url.strip()
            ):
                return tab
        # Not already open: open in a new tab to avoid disrupting existing tabs.
        if not browser.contexts:
            raise RuntimeError(
                "Connected to Chrome, but no browser contexts were found."
            )
        emit_log(f"[SCAN] Opening course URL in Chrome: {course_url}")
        page = await browser.contexts[0].new_page()
        await page.goto(
            course_url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS
        )
        await wait_after_navigation(page)
        return page

    return await select_active_page(browser)


async def scan_and_classify_course(
    config: SolverConfig | None = None,
    *,
    course_url: str | None = None,
    callbacks: SolverCallbacks | None = None,
) -> tuple[CourseOutline, list[ExportCandidateItem], set[int], CourseManifest | None]:
    """Stages 1–3: Connect via CDP, scrape course DOM, pre-filter, and classify with Gemini."""
    effective_cfg = config.normalized() if config is not None else get_active_config()

    with session_context(effective_cfg, callbacks):
        check_cancelled()
        from vns_helper.ai.course_classifier import GeminiCourseClassifier

        classifier = GeminiCourseClassifier(
            model=effective_cfg.model_name,
            api_key=effective_cfg.api_key or None,
            enable_reasoning=effective_cfg.enable_reasoning,
        )

        emit_status(f"Connecting to Chrome CDP at {effective_cfg.cdp_url}...")
        async with async_playwright() as p:
            try:
                browser = await p.chromium.connect_over_cdp(effective_cfg.cdp_url)
            except PlaywrightError as exc:
                raise RuntimeError(
                    f"Could not connect to Chrome over CDP at {effective_cfg.cdp_url}. "
                    f"Make sure Chrome is running with --remote-debugging-port=9222. ({exc})"
                ) from exc

            emit_status("Scraping VNS course DOM...")
            page = await _resolve_course_page(browser, course_url)
            outline = await scrape_course_outline(page)

        check_cancelled()
        emit_status(f"Classifying {len(outline.candidates)} resource(s) with Gemini...")
        review_items, lecture_topic_sections = await classifier.classify_course(outline)

        # Check for an existing manifest in the target download directory.
        course_dir = resolve_course_download_dir(effective_cfg, outline.course_title)
        existing_manifest = load_course_manifest(course_dir)
        if existing_manifest is not None:
            uploaded_urls = {
                e.url.strip().lower() for e in existing_manifest.entries if e.uploaded
            }
            for item in review_items:
                if item.resource.url.strip().lower() in uploaded_urls:
                    item.already_uploaded = True
            if existing_manifest.notebook_url:
                emit_log(
                    f"[INFO] Existing manifest found ({len(uploaded_urls)} uploaded source(s)) -> "
                    f"{existing_manifest.notebook_url}"
                )

        emit_status(f"Ready for review — {len(review_items)} candidate(s) classified.")
        return outline, review_items, lecture_topic_sections, existing_manifest


def _upsert_manifest_entry(manifest: CourseManifest, entry: ManifestEntry) -> None:
    """Insert or update a ManifestEntry in place by URL or SHA-256."""
    norm_url = entry.url.strip().lower()
    norm_sha = entry.sha256.strip().lower()
    for idx, existing in enumerate(manifest.entries):
        if (
            existing.url.strip().lower() == norm_url
            or existing.sha256.strip().lower() == norm_sha
        ):
            # Preserve already-uploaded state if true unless explicitly updated.
            if existing.uploaded and not entry.uploaded:
                entry.uploaded = True
                entry.uploaded_at = existing.uploaded_at
            manifest.entries[idx] = entry
            return
    manifest.entries.append(entry)


def print_export_summary(result: ExportResult) -> None:
    """Emit a crisp end-of-export summary to the live execution log."""
    divider = "=" * 78
    emit_log(f"\n{divider}", level="session")
    emit_log("LECTURE EXPORT SUMMARY", level="session")
    emit_log(divider, level="session")
    emit_log(f"Course          : {result.course_title}", level="session")
    emit_log(
        f"Status          : {result.status.upper()} — {result.detail}", level="session"
    )
    emit_log(f"Local folder    : {result.download_dir}", level="session")
    if result.notebook_url:
        emit_log(f"NotebookLM URL  : {result.notebook_url}", level="success")
    emit_log(
        f"Selected: {result.selected_count} | Downloaded: {result.downloaded_count} | "
        f"Converted: {result.converted_count} | Uploaded: {result.uploaded_count}",
        level="session",
    )
    if result.duplicate_binary_count or result.already_uploaded_count:
        emit_log(
            f"Skipped — Binary duplicates: {result.duplicate_binary_count} | "
            f"Already uploaded (manifest): {result.already_uploaded_count}",
            level="info",
        )
    if result.topic_outline_path:
        emit_log(f"Topic outline   : {result.topic_outline_path.name}", level="info")
    if result.prompt_sent:
        emit_log("Starter prompt  : Sent to NotebookLM chat", level="success")
    if result.cleaned_up_local:
        emit_log(
            "Local cleanup   : Deleted uploaded local files (manifest.json retained)",
            level="info",
        )
    if result.skipped_unsupported:
        emit_log(f"Unsupported ({len(result.skipped_unsupported)}):", level="warn")
        for msg in result.skipped_unsupported:
            emit_log(f"  - {msg}", level="warn")
    if result.failed_downloads:
        emit_log(f"Failed downloads ({len(result.failed_downloads)}):", level="error")
        for msg in result.failed_downloads:
            emit_log(f"  - {msg}", level="error")
    if result.failed_uploads:
        emit_log(f"Upload notices/errors ({len(result.failed_uploads)}):", level="warn")
        for msg in result.failed_uploads:
            emit_log(f"  - {msg}", level="warn")
    emit_log(divider, level="session")


async def export_selected_course(
    config: SolverConfig | None = None,
    *,
    outline: CourseOutline,
    selected_items: list[ExportCandidateItem],
    lecture_topic_sections: set[int],
    notebook_title: str | None = None,
    existing_notebook_url: str | None = None,
    include_topic_outline: bool | None = None,
    download_only: bool = False,
    delete_after_upload: bool | None = None,
    prompt_text: str | None = None,
    callbacks: SolverCallbacks | None = None,
) -> ExportResult:
    """Stages 5–7: Download, deduplicate, convert, optionally upload to NotebookLM, and prompt."""
    effective_cfg = config.normalized() if config is not None else get_active_config()
    use_topic_outline = (
        effective_cfg.exporter_include_topic_outline
        if include_topic_outline is None
        else bool(include_topic_outline)
    )
    use_delete_after = (
        effective_cfg.exporter_delete_after_upload
        if delete_after_upload is None
        else bool(delete_after_upload)
    )
    resolved_title = (notebook_title or "").strip() or outline.course_title
    target_notebook_url = (existing_notebook_url or "").strip() or None
    course_dir = resolve_course_download_dir(effective_cfg, outline.course_title)
    course_dir.mkdir(parents=True, exist_ok=True)

    result = ExportResult(
        course_title=outline.course_title,
        course_url=outline.course_url,
        download_dir=course_dir,
        notebook_url=target_notebook_url,
        notebook_title=resolved_title,
        selected_count=len(selected_items),
        download_only=download_only,
    )

    with session_context(effective_cfg, callbacks):
        try:
            check_cancelled()
            if not selected_items and not use_topic_outline:
                result.status = "error"
                result.detail = "No resources selected for export."
                emit_log("[WARN] No resources selected for export.")
                return result

            if not download_only and len(selected_items) > NOTEBOOKLM_FREE_SOURCE_LIMIT:
                emit_log(
                    f"[WARN] You selected {len(selected_items)} files — NotebookLM free tier "
                    f"allows up to {NOTEBOOKLM_FREE_SOURCE_LIMIT} sources per notebook "
                    "(NotebookLM Plus / Pro allows up to 300). Proceeding in batches."
                )

            manifest = load_course_manifest(course_dir)
            if manifest is None:
                manifest = CourseManifest(
                    course_url=outline.course_url,
                    course_title=outline.course_title,
                    notebook_url=target_notebook_url,
                    notebook_title=resolved_title,
                )
            elif target_notebook_url and normalize_notebook_url(
                manifest.notebook_url
            ) != normalize_notebook_url(target_notebook_url):
                # User pointed at a different notebook URL: reset upload flags for the new target.
                manifest = CourseManifest(
                    course_url=outline.course_url,
                    course_title=outline.course_title,
                    notebook_url=target_notebook_url,
                    notebook_title=resolved_title,
                )
            elif target_notebook_url is None and not download_only:
                # Creating a brand-new notebook: do not inherit previous notebook's uploaded flags.
                manifest = CourseManifest(
                    course_url=outline.course_url,
                    course_title=outline.course_title,
                    notebook_url=None,
                    notebook_title=resolved_title,
                )

            emit_status(f"Connecting to Chrome CDP at {effective_cfg.cdp_url}...")
            async with async_playwright() as p:
                try:
                    browser = await p.chromium.connect_over_cdp(effective_cfg.cdp_url)
                except PlaywrightError as exc:
                    result.status = "error"
                    result.detail = f"CDP connection failed: {exc}"
                    emit_log(
                        f"[ERROR] Could not connect to Chrome over CDP at {effective_cfg.cdp_url}: {exc}"
                    )
                    return result

                if not browser.contexts:
                    result.status = "error"
                    result.detail = "No open Chrome browser context found."
                    emit_log(
                        "[ERROR] Connected to Chrome, but no browser contexts were found."
                    )
                    return result

                # Stage 5a: Generate 00_Topic_Questions_and_Outline.md if enabled.
                outline_entry_path: Path | None = None
                outline_sha: str | None = None
                if use_topic_outline:
                    generated = generate_topic_outline_markdown(
                        outline,
                        lecture_topic_sections,
                        course_dir,
                    )
                    if generated is not None:
                        outline_entry_path, outline_sha = generated
                        result.topic_outline_path = outline_entry_path
                        emit_log(
                            f"[EXPORT] Generated {outline_entry_path.name} "
                            f"from {len(lecture_topic_sections)} lecture topic section(s)."
                        )
                    else:
                        emit_log(
                            "[INFO] No lecture sections contained key topic questions/outline text; "
                            f"skipped {TOPIC_OUTLINE_FILENAME}."
                        )

                # Stage 5b: Authenticated download with [HOLD] retry if Moodle session expired.
                downloaded_files: list[DownloadedFile] = []
                while True:
                    check_cancelled()
                    emit_status(
                        f"Downloading {len(selected_items)} selected resource(s)..."
                    )
                    try:
                        (
                            downloaded_files,
                            dup_bin_cnt,
                            already_cnt,
                            failed_dl,
                            skipped_unsup,
                        ) = await download_and_prepare_selected(
                            browser.contexts[0].request,
                            outline=outline,
                            selected_items=selected_items,
                            course_dir=course_dir,
                            manifest=manifest,
                            target_notebook_url=target_notebook_url,
                            convert_pptx=effective_cfg.exporter_convert_pptx,
                            max_concurrency=3,
                        )
                        result.downloaded_count = len(downloaded_files)
                        result.converted_count = sum(
                            1 for f in downloaded_files if f.converted_from is not None
                        )
                        result.duplicate_binary_count = dup_bin_cnt
                        result.already_uploaded_count = already_cnt
                        result.failed_downloads = failed_dl
                        result.skipped_unsupported = skipped_unsup
                        break
                    except MoodleSessionExpiredError:
                        await wait_for_exporter_hold(
                            "Moodle (VNS) session expired during download. "
                            "Please log back into VNS in Chrome, then click Resume."
                        )

                # Record downloaded files in manifest immediately.
                path_to_manifest_entry: dict[Path, ManifestEntry] = {}
                upload_queue: list[Path] = []

                if outline_entry_path is not None and outline_sha is not None:
                    outline_url_key = f"{outline.course_url}#topic-outline"
                    if manifest_has_uploaded(
                        manifest,
                        target_notebook_url,
                        sha256=outline_sha,
                    ):
                        result.already_uploaded_count += 1
                        emit_log(
                            f"[SKIP] {TOPIC_OUTLINE_FILENAME} already uploaded (unchanged SHA-256)."
                        )
                    else:
                        entry = ManifestEntry(
                            item_id="topic-outline",
                            title=TOPIC_OUTLINE_FILENAME,
                            url=outline_url_key,
                            local_filename=outline_entry_path.name,
                            upload_filename=outline_entry_path.name,
                            sha256=outline_sha,
                            uploaded=False,
                        )
                        _upsert_manifest_entry(manifest, entry)
                        path_to_manifest_entry[outline_entry_path.resolve()] = entry
                        upload_queue.append(outline_entry_path)

                for df in downloaded_files:
                    entry = ManifestEntry(
                        item_id=df.item_id,
                        title=df.title,
                        url=df.url,
                        local_filename=df.local_path.name,
                        upload_filename=df.upload_path.name if df.upload_path else None,
                        sha256=df.sha256,
                        uploaded=False,
                        converted_from=df.converted_from,
                    )
                    _upsert_manifest_entry(manifest, entry)
                    if df.upload_path is not None:
                        path_to_manifest_entry[df.upload_path.resolve()] = entry
                        upload_queue.append(df.upload_path)

                save_course_manifest(course_dir, manifest)

                if download_only:
                    result.status = "downloaded"
                    result.detail = f"Downloaded {result.downloaded_count} file(s) to {course_dir.name}."
                    emit_status("Download completed.")
                    print_export_summary(result)
                    return result

                if not upload_queue:
                    result.status = "completed"
                    result.detail = "Nothing new to upload (all selected items were already uploaded or skipped)."
                    emit_status("Completed (nothing new to upload).")
                    print_export_summary(result)
                    return result

                # Stage 6 & 7: NotebookLM CDP upload + optional starter prompt.
                def _on_notebook_ready(nb_url: str) -> None:
                    result.notebook_url = nb_url
                    manifest.notebook_url = nb_url
                    manifest.notebook_title = resolved_title
                    save_course_manifest(course_dir, manifest)

                def _on_batch_uploaded(batch: list[Path]) -> None:
                    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    for p_item in batch:
                        ent = path_to_manifest_entry.get(p_item.resolve())
                        if ent is not None:
                            ent.uploaded = True
                            ent.uploaded_at = now_iso
                    save_course_manifest(course_dir, manifest)

                nb_url, uploaded_cnt, upload_warnings, prompt_sent = (
                    await upload_sources_to_notebooklm(
                        browser,
                        upload_files=upload_queue,
                        course_dir=course_dir,
                        notebook_title=resolved_title,
                        existing_notebook_url=target_notebook_url,
                        batch_size=effective_cfg.exporter_upload_batch_size,
                        upload_timeout_sec=effective_cfg.exporter_upload_timeout_sec,
                        prompt_text=prompt_text,
                        on_hold=wait_for_exporter_hold,
                        on_notebook_ready=_on_notebook_ready,
                        on_batch_uploaded=_on_batch_uploaded,
                    )
                )

                result.notebook_url = nb_url
                result.uploaded_count = uploaded_cnt
                result.failed_uploads = upload_warnings
                result.prompt_sent = prompt_sent

                # Optional post-upload cleanup of downloaded local files (keep manifest.json).
                if use_delete_after and uploaded_cnt > 0 and not upload_warnings:
                    deleted = 0
                    paths_to_delete: set[Path] = set()
                    if outline_entry_path is not None:
                        paths_to_delete.add(outline_entry_path)
                    for df in downloaded_files:
                        paths_to_delete.add(df.local_path)
                        if df.upload_path is not None:
                            paths_to_delete.add(df.upload_path)
                    for file_path in paths_to_delete:
                        try:
                            if file_path.exists():
                                file_path.unlink()
                                deleted += 1
                        except OSError as exc:
                            emit_log(f"[WARN] Could not delete {file_path.name}: {exc}")
                    result.cleaned_up_local = deleted > 0
                    emit_log(
                        f"[INFO] Deleted {deleted} local file(s) after upload (manifest.json retained)."
                    )
                elif use_delete_after and upload_warnings:
                    emit_log(
                        "[WARN] Kept local files despite 'Delete after upload' because "
                        "NotebookLM reported upload warning(s)."
                    )

                result.status = "completed"
                result.detail = f"Uploaded {uploaded_cnt} source(s) to NotebookLM" + (
                    " + starter prompt sent." if prompt_sent else "."
                )
                emit_status("Export completed.")
                print_export_summary(result)
                return result

        except (SessionCancelled, asyncio.CancelledError):
            result.status = "aborted"
            result.detail = "Export aborted by user."
            emit_log("\n[INFO] Lecture export aborted by user.", level="warn")
            print_export_summary(result)
            return result
        except Exception as exc:
            result.status = "error"
            result.detail = str(exc)
            emit_log(f"[ERROR] Lecture export failed: {exc}")
            print_export_summary(result)
            raise
