"""Playwright page navigation settlement helper."""

from __future__ import annotations

from playwright.async_api import Error as PlaywrightError, Page

from vns_helper.config import POST_NAVIGATION_SETTLE_SEC
from vns_helper.runtime import cancellable_sleep, check_cancelled


async def wait_after_navigation(page: Page) -> None:
    """Wait for page load and a short DOM settle delay."""
    check_cancelled()
    try:
        await page.wait_for_load_state("load", timeout=20_000)
    except PlaywrightError:
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=10_000)
        except PlaywrightError:
            pass
    await cancellable_sleep(POST_NAVIGATION_SETTLE_SEC)
