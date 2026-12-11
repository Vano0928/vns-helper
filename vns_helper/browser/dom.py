"""Playwright DOM visibility helpers shared by browser automation modules."""

from __future__ import annotations

from playwright.async_api import Error as PlaywrightError, Locator


async def first_visible(locator: Locator) -> Locator | None:
    """Return the first visible element matched by a Locator, or None."""
    try:
        count = await locator.count()
    except PlaywrightError:
        return None

    for idx in range(count):
        candidate = locator.nth(idx)
        try:
            if await candidate.is_visible():
                return candidate
        except PlaywrightError:
            continue
    return None
