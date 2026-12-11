"""Playwright browser automation package (CDP, DOM visibility, and navigation helpers)."""

from vns_helper.browser.cdp import (
    get_open_course_tabs,
    get_with_tls_fallback,
    inspect_cdp_course_tabs,
    is_tls_certificate_error,
    select_active_page,
)
from vns_helper.browser.dom import first_visible
from vns_helper.browser.navigation import wait_after_navigation

__all__ = [
    "first_visible",
    "get_open_course_tabs",
    "get_with_tls_fallback",
    "inspect_cdp_course_tabs",
    "is_tls_certificate_error",
    "select_active_page",
    "wait_after_navigation",
]
