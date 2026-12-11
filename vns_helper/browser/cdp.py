"""Chrome DevTools Protocol (CDP) connection inspection and tab selection helpers."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

from playwright.async_api import (
    APIRequestContext,
    APIResponse,
    Browser,
    Error as PlaywrightError,
    Page,
    async_playwright,
)

from vns_helper.models import TabInfo
from vns_helper.runtime import emit_log
from vns_helper.utils.text import is_vns_course_url

TLS_CERT_ERROR_MARKERS: tuple[str, ...] = (
    "unable to verify the first certificate",
    "unable to get local issuer certificate",
    "unable to get issuer certificate",
    "unable to verify leaf signature",
    "unable_to_verify_leaf_signature",
    "self-signed certificate",
    "self signed certificate",
    "depth_zero_self_signed_cert",
    "self_signed_cert_in_chain",
    "certificate has expired",
    "cert_has_expired",
    "certificate is not yet valid",
    "cert_not_yet_valid",
    "cert_untrusted",
    "err_tls_",
    "err_cert_",
    "--use-system-ca",
)


def is_tls_certificate_error(exc: Exception) -> bool:
    """Return True if an exception indicates a Node.js/Playwright TLS certificate check failure."""
    msg = str(exc).lower()
    return any(marker in msg for marker in TLS_CERT_ERROR_MARKERS)


async def get_with_tls_fallback(
    request_ctx: APIRequestContext,
    url: str,
    *,
    max_redirects: int = 10,
    timeout_ms: int = 45_000,
    insecure_hosts: set[str] | None = None,
) -> APIResponse:
    """Perform an authenticated GET, retrying with `ignore_https_errors=True` on TLS cert errors.

    Playwright's `APIRequestContext` uses bundled Node.js rather than Chrome's TLS stack, so
    servers with incomplete certificate chains or locally trusted CAs (such as university Moodle
    instances) can fail with `unable to verify the first certificate` even when Chrome trusts them.
    """
    host = urlparse(url).netloc.lower()
    use_insecure = bool(
        host and insecure_hosts is not None and host in insecure_hosts
    )

    try:
        if use_insecure:
            return await request_ctx.get(
                url,
                max_redirects=max_redirects,
                timeout=timeout_ms,
                ignore_https_errors=True,
            )
        return await request_ctx.get(
            url,
            max_redirects=max_redirects,
            timeout=timeout_ms,
        )
    except PlaywrightError as exc:
        if use_insecure or not is_tls_certificate_error(exc):
            raise
        first_time_for_host = True
        if host and insecure_hosts is not None:
            first_time_for_host = host not in insecure_hosts
            insecure_hosts.add(host)
        if first_time_for_host:
            emit_log(
                f"[WARN] TLS certificate verification failed for {host or url} in Playwright's "
                "HTTP client; retrying with ignore_https_errors=True."
            )
        return await request_ctx.get(
            url,
            max_redirects=max_redirects,
            timeout=timeout_ms,
            ignore_https_errors=True,
        )


async def select_active_page(browser: Browser) -> Page:
    """Select the active page (last open tab) from the first CDP browser context."""
    if not browser.contexts:
        raise RuntimeError("Connected to Chrome, but no browser contexts were found.")

    pages = browser.contexts[0].pages
    if not pages:
        raise RuntimeError("Connected to Chrome, but no open tabs were found.")

    # Prefer the last non-internal Chrome tab when available.
    for candidate in reversed(pages):
        url_lower = candidate.url.lower()
        if not url_lower.startswith(
            ("chrome://", "devtools://", "chrome-extension://")
        ):
            return candidate
    return pages[-1]


def get_open_course_tabs(browser: Browser) -> list[Page]:
    """Return all open VNS/Moodle course tabs (`/course/view.php`) in tab order."""
    if not browser.contexts:
        return []
    return [p for p in browser.contexts[0].pages if is_vns_course_url(p.url)]


def _probe_cdp_http_json(cdp_url: str, endpoint: str, timeout: float = 2.5) -> object:
    """Fetch a Chrome DevTools JSON endpoint synchronously (run inside a worker thread)."""
    url = f"{cdp_url.rstrip('/')}/{endpoint.lstrip('/')}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


async def inspect_cdp_course_tabs(
    cdp_url: str,
) -> tuple[bool, list[TabInfo], str]:
    """Check Chrome CDP reachability and list open VNS course tabs in tab order."""
    cleaned_url = cdp_url.strip()
    if not cleaned_url:
        return False, [], "Chrome CDP URL is empty."

    if cleaned_url.lower().startswith(("http://", "https://")):
        try:
            await asyncio.to_thread(
                _probe_cdp_http_json, cleaned_url, "/json/version", 2.5
            )
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return False, [], f"Disconnected ({exc})"

    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(cleaned_url, timeout=5_000)
            course_tabs = get_open_course_tabs(browser)
            tab_infos: list[TabInfo] = []
            for idx, tab in enumerate(course_tabs, start=1):
                try:
                    tab_title = await tab.title()
                except PlaywrightError:
                    tab_title = ""
                tab_infos.append(
                    TabInfo(index=idx, title=tab_title or tab.url, url=tab.url)
                )
            return (
                True,
                tab_infos,
                f"Connected — {len(tab_infos)} VNS course tab(s) open",
            )
    except Exception as playwright_exc:
        if cleaned_url.lower().startswith(("http://", "https://")):
            try:
                raw_targets = await asyncio.to_thread(
                    _probe_cdp_http_json, cleaned_url, "/json/list", 2.5
                )
                if isinstance(raw_targets, list):
                    tab_infos = []
                    for target in raw_targets:
                        if not isinstance(target, dict) or target.get("type") != "page":
                            continue
                        target_url = str(target.get("url", ""))
                        if is_vns_course_url(target_url):
                            tab_infos.append(
                                TabInfo(
                                    index=len(tab_infos) + 1,
                                    title=str(target.get("title") or target_url),
                                    url=target_url,
                                )
                            )
                    return (
                        True,
                        tab_infos,
                        f"Connected — {len(tab_infos)} VNS course tab(s) open",
                    )
            except Exception:
                pass
        return False, [], f"Disconnected ({playwright_exc})"
