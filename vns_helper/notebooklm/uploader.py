"""Stage 6 & Stage 7: NotebookLM CDP automation for notebook creation, batched upload, and prompts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
import time

from playwright.async_api import Browser, Error as PlaywrightError, Locator, Page

from vns_helper.browser.dom import first_visible
from vns_helper.notebooklm.selectors import (
    ADD_SOURCES_CSS_SELECTORS,
    ADD_SOURCES_TEXT_PATTERNS,
    CHAT_INPUT_CSS_SELECTORS,
    CHAT_SUBMIT_CSS_SELECTORS,
    CREATE_NOTEBOOK_CSS_SELECTORS,
    CREATE_NOTEBOOK_TEXT_PATTERNS,
    FILE_INPUT_SELECTOR,
    GOOGLE_AUTH_FORM_SELECTORS,
    GOOGLE_AUTH_URL_MARKERS,
    INGESTION_PROGRESS_SELECTORS,
    MODAL_CLOSE_CSS_SELECTORS,
    NOTEBOOK_TITLE_CSS_SELECTORS,
    NOTEBOOKLM_HOME_URL,
    SOURCE_ERROR_SELECTORS,
    UPLOAD_FILES_CSS_SELECTORS,
    UPLOAD_FILES_TEXT_PATTERNS,
)
from vns_helper.runtime import cancellable_sleep, check_cancelled, emit_log, emit_status
from vns_helper.utils.text import normalize_whitespace

HoldHandler = Callable[[str], Awaitable[None]]


def is_google_auth_url(url: str) -> bool:
    """Return True if URL indicates a Google Sign-In redirect."""
    lower = (url or "").lower()
    return any(marker in lower for marker in GOOGLE_AUTH_URL_MARKERS)


async def _is_on_google_auth_page(page: Page) -> bool:
    """Return True if page URL or visible DOM indicates a Google account login screen."""
    if is_google_auth_url(page.url):
        return True
    for sel in GOOGLE_AUTH_FORM_SELECTORS:
        try:
            if await page.locator(sel).count() > 0:
                return True
        except PlaywrightError:
            continue
    return False


async def _find_visible_control(
    page: Page,
    *,
    css_selectors: tuple[str, ...] = (),
    text_patterns: tuple[str, ...] = (),
) -> Locator | None:
    """Find the first visible clickable/input element using CSS selectors, ARIA roles, and text."""
    for sel in css_selectors:
        loc = await first_visible(page.locator(sel))
        if loc is not None:
            return loc

    for text in text_patterns:
        for role in ("button", "link", "menuitem"):
            try:
                candidate = await first_visible(
                    page.get_by_role(role, name=text, exact=False)
                )
                if candidate is not None:
                    return candidate
            except PlaywrightError:
                continue

    for text in text_patterns:
        try:
            candidate = await first_visible(page.get_by_text(text, exact=False))
            if candidate is not None:
                return candidate
        except PlaywrightError:
            continue

    return None


async def _ensure_google_authenticated(
    page: Page,
    target_url: str,
    on_hold: HoldHandler,
) -> None:
    """Pause with `[HOLD]` whenever Chrome redirects to Google Sign-In."""
    while await _is_on_google_auth_page(page):
        check_cancelled()
        emit_status("[HOLD] Sign into Google in Chrome, then click Resume.")
        await on_hold(
            "Sign into your Google account in Chrome to access NotebookLM, then press Resume."
        )
        check_cancelled()
        await cancellable_sleep(1.5)
        if (
            not await _is_on_google_auth_page(page)
            and "notebooklm.google.com" not in (page.url or "").lower()
        ):
            try:
                await page.goto(
                    target_url, wait_until="domcontentloaded", timeout=30_000
                )
                await cancellable_sleep(2.0)
            except PlaywrightError:
                pass


async def _wait_for_notebook_url(page: Page, timeout_sec: float = 15.0) -> bool:
    """Wait until `page.url` transitions into a `/notebook/<id>` view."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        check_cancelled()
        if "/notebook/" in (page.url or "").lower():
            return True
        await cancellable_sleep(0.4)
    return "/notebook/" in (page.url or "").lower()


async def _rename_notebook_title(page: Page, notebook_title: str) -> bool:
    """Set the NotebookLM notebook title if the title input is accessible."""
    cleaned = notebook_title.strip()
    if not cleaned:
        return False

    title_loc = await _find_visible_control(
        page, css_selectors=NOTEBOOK_TITLE_CSS_SELECTORS
    )
    if title_loc is None:
        return False

    try:
        tag = await title_loc.evaluate("el => el.tagName.toLowerCase()")
        await title_loc.click(timeout=4_000)
        await cancellable_sleep(0.2)
        if tag in ("input", "textarea"):
            await title_loc.fill(cleaned, timeout=4_000)
            await title_loc.press("Enter")
        else:
            await page.keyboard.press("Control+A")
            await page.keyboard.insert_text(cleaned)
            await page.keyboard.press("Enter")
        await cancellable_sleep(0.5)
        emit_log(f"[UPLOAD] Renamed notebook title -> {cleaned!r}")
        return True
    except PlaywrightError as exc:
        emit_log(f"[WARN] Could not rename notebook title automatically: {exc}")
        return False


async def _close_dialog_if_open(page: Page) -> None:
    """Close any open NotebookLM dialog/overlay so the title bar or chat input is accessible."""
    close_btn = await _find_visible_control(
        page, css_selectors=MODAL_CLOSE_CSS_SELECTORS
    )
    if close_btn is not None:
        try:
            await close_btn.click(timeout=3_000)
            await cancellable_sleep(0.5)
            return
        except PlaywrightError:
            pass
    try:
        if (
            await page.locator(
                "mat-dialog-container:visible, [role='dialog']:visible"
            ).count()
            > 0
        ):
            await page.keyboard.press("Escape")
            await cancellable_sleep(0.5)
    except PlaywrightError:
        pass


async def _ensure_add_sources_dialog_open(page: Page) -> bool:
    """Open the Add Sources modal if upload controls are not already visible."""
    upload_btn = await _find_visible_control(
        page,
        css_selectors=UPLOAD_FILES_CSS_SELECTORS,
        text_patterns=UPLOAD_FILES_TEXT_PATTERNS,
    )
    if upload_btn is not None:
        return True

    add_btn = await _find_visible_control(
        page,
        css_selectors=ADD_SOURCES_CSS_SELECTORS,
        text_patterns=ADD_SOURCES_TEXT_PATTERNS,
    )
    if add_btn is None:
        return False

    try:
        await add_btn.click(timeout=5_000)
        await cancellable_sleep(1.0)
        return True
    except PlaywrightError as exc:
        emit_log(f"[WARN] Could not click 'Add sources': {exc}")
        return False


async def _trigger_file_upload(page: Page, batch_paths: list[Path]) -> bool:
    """Attach a batch of local files via `expect_file_chooser` or direct `input[type=file]`."""
    str_paths = [str(p.resolve()) for p in batch_paths]

    # Method 1: Click the Upload Sources control inside `expect_file_chooser`.
    upload_btn = await _find_visible_control(
        page,
        css_selectors=UPLOAD_FILES_CSS_SELECTORS,
        text_patterns=UPLOAD_FILES_TEXT_PATTERNS,
    )
    if upload_btn is not None:
        try:
            async with page.expect_file_chooser(timeout=8_000) as fc_info:
                await upload_btn.click(timeout=5_000)
            file_chooser = await fc_info.value
            await file_chooser.set_files(str_paths)
            return True
        except PlaywrightError as exc:
            emit_log(
                f"[INFO] File chooser did not open on upload click ({exc}); "
                "trying direct input[type='file'] fallback..."
            )

    # Method 2: Direct hidden/visible `input[type='file']` fallback.
    try:
        file_inputs = page.locator(FILE_INPUT_SELECTOR)
        count = await file_inputs.count()
        if count > 0:
            # Prefer the last file input (usually attached inside the active modal overlay).
            target_input = file_inputs.nth(count - 1)
            await target_input.set_input_files(str_paths)
            return True
    except PlaywrightError as exc:
        emit_log(f"[WARN] Direct input[type='file'] upload fallback failed: {exc}")

    return False


async def _has_active_ingestion_indicator(page: Page) -> bool:
    """Return True if any NotebookLM uploading/processing spinner or progress bar is visible."""
    for sel in INGESTION_PROGRESS_SELECTORS:
        try:
            if await page.locator(sel).count() > 0:
                return True
        except PlaywrightError:
            continue
    return False


async def _collect_visible_error_banners(page: Page) -> list[str]:
    """Capture any visible NotebookLM toast/alert error messages."""
    messages: list[str] = []
    seen: set[str] = set()
    for sel in SOURCE_ERROR_SELECTORS:
        try:
            loc = page.locator(sel)
            count = await loc.count()
            for idx in range(min(count, 8)):
                raw = normalize_whitespace(await loc.nth(idx).inner_text(timeout=1_000))
                if not raw:
                    continue
                lower = raw.lower()
                if any(
                    marker in lower
                    for marker in (
                        "error",
                        "failed",
                        "unsupported",
                        "cannot",
                        "couldn't",
                        "could not",
                        "limit",
                        "too large",
                        "помил",
                        "не вдалося",
                        "не підтриму",
                        "ліміт",
                        "завеликий",
                    )
                ):
                    if lower not in seen:
                        seen.add(lower)
                        messages.append(raw)
        except PlaywrightError:
            continue
    return messages


async def _wait_for_ingestion_settle(
    page: Page,
    *,
    timeout_sec: int = 180,
) -> list[str]:
    """Wait until NotebookLM upload/ingestion indicators disappear and return any error banners."""
    # Give NotebookLM a moment to spawn its spinners after files are handed over.
    await cancellable_sleep(2.2)

    deadline = time.monotonic() + max(15, timeout_sec)
    quiet_ticks = 0
    saw_spinner = False
    warnings: list[str] = []
    seen_warnings: set[str] = set()

    while time.monotonic() < deadline:
        check_cancelled()
        for err_msg in await _collect_visible_error_banners(page):
            if err_msg not in seen_warnings:
                seen_warnings.add(err_msg)
                warnings.append(err_msg)
                emit_log(f"[WARN] NotebookLM notice: {err_msg}")

        busy = await _has_active_ingestion_indicator(page)
        if busy:
            saw_spinner = True
            quiet_ticks = 0
        else:
            quiet_ticks += 1
            # Require 3 consecutive quiet ticks (~3s) so transient spinner gaps don't exit early.
            required_quiet = 3 if saw_spinner else 2
            if quiet_ticks >= required_quiet:
                return warnings

        await cancellable_sleep(1.0)

    emit_log(
        f"[WARN] Timed out after {timeout_sec}s waiting for NotebookLM ingestion indicators to settle."
    )
    return warnings


async def _submit_starter_prompt(page: Page, prompt_text: str) -> bool:
    """Paste/type the optional starter study prompt into NotebookLM chat and submit it."""
    cleaned = prompt_text.strip()
    if not cleaned:
        return False

    await _close_dialog_if_open(page)
    await cancellable_sleep(0.8)

    chat_input: Locator | None = None
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        check_cancelled()
        candidate = await _find_visible_control(
            page, css_selectors=CHAT_INPUT_CSS_SELECTORS
        )
        if candidate is not None:
            try:
                if await candidate.is_enabled(timeout=1_000):
                    chat_input = candidate
                    break
            except PlaywrightError:
                chat_input = candidate
                break
        await cancellable_sleep(0.6)

    if chat_input is None:
        emit_log(
            "[WARN] Could not locate an enabled NotebookLM chat input box; skipping starter prompt."
        )
        return False

    try:
        tag = await chat_input.evaluate("el => el.tagName.toLowerCase()")
        await chat_input.click(timeout=4_000)
        if tag in ("textarea", "input"):
            await chat_input.fill(cleaned, timeout=5_000)
        else:
            await page.keyboard.insert_text(cleaned)
        await cancellable_sleep(0.4)

        submit_btn = await _find_visible_control(
            page, css_selectors=CHAT_SUBMIT_CSS_SELECTORS
        )
        if submit_btn is not None:
            try:
                if await submit_btn.is_enabled(timeout=2_000):
                    await submit_btn.click(timeout=4_000)
                    await cancellable_sleep(1.2)
                    emit_log("[DONE] Starter study prompt submitted to NotebookLM.")
                    return True
            except PlaywrightError:
                pass

        await chat_input.press("Enter")
        await cancellable_sleep(1.2)
        emit_log("[DONE] Starter study prompt submitted to NotebookLM (Enter).")
        return True
    except PlaywrightError as exc:
        emit_log(f"[WARN] Failed to submit starter prompt to NotebookLM: {exc}")
        return False


async def upload_sources_to_notebooklm(
    browser: Browser,
    *,
    upload_files: list[Path],
    course_dir: Path,
    notebook_title: str,
    existing_notebook_url: str | None = None,
    batch_size: int = 10,
    upload_timeout_sec: int = 180,
    prompt_text: str | None = None,
    on_hold: HoldHandler,
    on_notebook_ready: Callable[[str], None] | None = None,
    on_batch_uploaded: Callable[[list[Path]], None] | None = None,
) -> tuple[str | None, int, list[str], bool]:
    """Open NotebookLM in Chrome CDP, upload sources in batches, and send optional starter prompt.

    Returns ``(notebook_url, uploaded_count, upload_warnings, prompt_sent)``.
    """
    if not browser.contexts:
        raise RuntimeError("Connected to Chrome, but no browser contexts were found.")

    check_cancelled()
    target_url = (existing_notebook_url or "").strip() or NOTEBOOKLM_HOME_URL
    creating_new = not bool((existing_notebook_url or "").strip())

    emit_status("Opening NotebookLM in Chrome...")
    emit_log(f"[UPLOAD] Opening NotebookLM tab: {target_url}")
    page = await browser.contexts[0].new_page()

    try:
        await page.goto(target_url, wait_until="domcontentloaded", timeout=35_000)
    except PlaywrightError as exc:
        emit_log(f"[WARN] Initial NotebookLM navigation notice: {exc}")
    await cancellable_sleep(2.2)

    # 1. Google Authentication guard.
    await _ensure_google_authenticated(page, target_url, on_hold)

    # 2. Create new notebook (unless appending to an existing notebook URL).
    if creating_new:
        emit_status("Creating new NotebookLM notebook...")
        created = False
        while not created:
            check_cancelled()
            if "/notebook/" in (page.url or "").lower():
                created = True
                break

            create_btn = await _find_visible_control(
                page,
                css_selectors=CREATE_NOTEBOOK_CSS_SELECTORS,
                text_patterns=CREATE_NOTEBOOK_TEXT_PATTERNS,
            )
            if create_btn is not None:
                try:
                    await create_btn.click(timeout=6_000)
                    if await _wait_for_notebook_url(page, timeout_sec=15.0):
                        created = True
                        break
                except PlaywrightError as exc:
                    emit_log(f"[WARN] Clicking 'Create new notebook' failed: {exc}")

            emit_status("[HOLD] Create a new notebook in Chrome, then click Resume.")
            await on_hold(
                "Could not locate 'Create new notebook' in NotebookLM automatically.\n"
                "Please click 'Create new' in the open NotebookLM tab, then press Resume.\n"
                f"Local course folder: {course_dir.resolve()}"
            )
            await _ensure_google_authenticated(page, NOTEBOOKLM_HOME_URL, on_hold)
            if "/notebook/" in (page.url or "").lower():
                created = True
                break
    else:
        await _wait_for_notebook_url(page, timeout_sec=12.0)

    notebook_url = page.url or existing_notebook_url or NOTEBOOKLM_HOME_URL
    emit_log(f"[DONE] Active NotebookLM URL: {notebook_url}")
    if on_notebook_ready is not None:
        on_notebook_ready(notebook_url)

    # Try setting title right away if the Add Sources modal isn't blocking it.
    if creating_new and notebook_title.strip():
        await _rename_notebook_title(page, notebook_title)

    # 3. Upload files in batches.
    effective_batch_size = max(1, min(50, int(batch_size)))
    total_files = len(upload_files)
    total_batches = (total_files + effective_batch_size - 1) // effective_batch_size
    uploaded_count = 0
    all_warnings: list[str] = []

    for batch_num in range(total_batches):
        check_cancelled()
        start = batch_num * effective_batch_size
        batch = upload_files[start : start + effective_batch_size]
        batch_label = f"batch {batch_num + 1}/{total_batches} ({len(batch)} file(s))"
        emit_status(f"Uploading {batch_label} to NotebookLM...")
        emit_log(
            f"[UPLOAD] Uploading {batch_label}: " + ", ".join(p.name for p in batch)
        )

        # Ensure Add Sources dialog is open (may already be open on brand-new notebooks).
        await _ensure_add_sources_dialog_open(page)
        triggered = await _trigger_file_upload(page, batch)

        if not triggered:
            file_list_str = "\n".join(f"  - {p.name}" for p in batch)
            emit_log(
                f"[HOLD] Could not trigger NotebookLM file picker automatically for {batch_label}.\n"
                f"Local folder: {course_dir.resolve()}\n"
                f"Files in this batch:\n{file_list_str}"
            )
            emit_status(
                f"[HOLD] Drag-and-drop {batch_label} manually, then click Resume."
            )
            await on_hold(
                f"NotebookLM upload dialog could not be triggered automatically for {batch_label}.\n"
                f"Please upload/drag-and-drop these files manually from:\n{course_dir.resolve()}\n"
                "Then click Resume (or Stop)."
            )
            check_cancelled()

        warnings = await _wait_for_ingestion_settle(
            page, timeout_sec=upload_timeout_sec
        )
        all_warnings.extend(warnings)
        uploaded_count += len(batch)
        if on_batch_uploaded is not None:
            on_batch_uploaded(batch)
        emit_log(
            f"[UPLOAD] Completed {batch_label} ({uploaded_count}/{total_files} processed)."
        )

    # 4. Re-apply notebook title after uploads (NotebookLM often auto-renames new notebooks
    #    based on the first uploaded PDF).
    if creating_new and notebook_title.strip():
        await _close_dialog_if_open(page)
        await cancellable_sleep(1.5)
        await _rename_notebook_title(page, notebook_title)

    # Refresh captured URL in case NotebookLM canonicalized it.
    if "/notebook/" in (page.url or "").lower():
        notebook_url = page.url
        if on_notebook_ready is not None:
            on_notebook_ready(notebook_url)

    # 5. Optional starter study prompt (Stage 7).
    prompt_sent = False
    if prompt_text and prompt_text.strip():
        emit_status("Sending starter study prompt to NotebookLM...")
        prompt_sent = await _submit_starter_prompt(page, prompt_text)

    return notebook_url, uploaded_count, all_warnings, prompt_sent
