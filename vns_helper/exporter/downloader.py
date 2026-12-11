"""Stage 5: Authenticated downloads, Windows sanitization, SHA-256 dedup, outline MD, and manifest."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import io
from pathlib import Path
import re
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse
import zipfile

from playwright.async_api import APIRequestContext, Error as PlaywrightError

from vns_helper.browser.cdp import get_with_tls_fallback
from vns_helper.exporter.converter import prepare_file_for_notebooklm
from vns_helper.exporter.models import (
    CourseManifest,
    CourseOutline,
    CourseSection,
    DownloadedFile,
    ExportCandidateItem,
    ManifestEntry,
)
from vns_helper.exporter.scraper import is_moodle_login_html
from vns_helper.runtime import cancellable_sleep, check_cancelled, emit_log

MANIFEST_FILENAME = "manifest.json"
TOPIC_OUTLINE_FILENAME = "00_Topic_Questions_and_Outline.md"

WINDOWS_FORBIDDEN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

MIME_TO_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/msword": ".doc",
    "application/vnd.oasis.opendocument.presentation": ".odp",
    "application/vnd.oasis.opendocument.text": ".odt",
    "application/rtf": ".rtf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/zip": ".zip",
}

HINT_TO_EXT: dict[str, str] = {
    "pdf": ".pdf",
    "pptx": ".pptx",
    "ppt": ".ppt",
    "docx": ".docx",
    "doc": ".doc",
    "md": ".md",
    "txt": ".txt",
    "google_slides": ".pdf",
    "google_drive": ".pdf",
}

GOOGLE_SLIDES_ID_RE = re.compile(
    r"docs\.google\.com/presentation/d/([a-zA-Z0-9_-]+)", re.IGNORECASE
)
GOOGLE_DOCS_ID_RE = re.compile(
    r"docs\.google\.com/document/d/([a-zA-Z0-9_-]+)", re.IGNORECASE
)
GOOGLE_DRIVE_ID_RE = re.compile(
    r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", re.IGNORECASE
)


class MoodleSessionExpiredError(RuntimeError):
    """Raised when Moodle redirects a download to `/login/index.php`."""


def sanitize_course_dirname(course_title: str, max_length: int = 70) -> str:
    """Create a Windows 11 safe directory name for a course."""
    cleaned = WINDOWS_FORBIDDEN_CHARS_RE.sub(" ", course_title or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" ._")
    if not cleaned:
        cleaned = "VNS_Course"
    if cleaned.upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def sanitize_windows_filename(
    stem: str,
    ext: str = "",
    *,
    max_stem_length: int = 85,
) -> str:
    """Sanitize a filename stem + extension for Windows 11 (safe characters & MAX_PATH guard)."""
    raw_stem = stem or ""
    # Strip trailing extension from stem if it duplicates `ext`
    norm_ext = ""
    if ext:
        clean_ext = WINDOWS_FORBIDDEN_CHARS_RE.sub("", ext.strip()).lower()
        if clean_ext and not clean_ext.startswith("."):
            clean_ext = f".{clean_ext}"
        norm_ext = clean_ext
        if norm_ext and raw_stem.lower().endswith(norm_ext):
            raw_stem = raw_stem[: -len(norm_ext)]

    cleaned = WINDOWS_FORBIDDEN_CHARS_RE.sub("_", raw_stem)
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)
    cleaned = cleaned.strip(" ._")
    if len(cleaned) > max_stem_length:
        cleaned = cleaned[:max_stem_length].rstrip(" ._")
    if not cleaned:
        cleaned = "resource"
    if cleaned.upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return f"{cleaned}{norm_ext}"


def deduplicate_filename(filename: str, used_lower: set[str]) -> str:
    """Ensure case-insensitive uniqueness on Windows by appending `_2`, `_3`, ... if needed."""
    candidate = filename
    if candidate.lower() not in used_lower:
        used_lower.add(candidate.lower())
        return candidate

    path_obj = Path(filename)
    stem = path_obj.stem
    suffix = path_obj.suffix
    counter = 2
    while True:
        candidate = f"{stem}_{counter}{suffix}"
        if candidate.lower() not in used_lower:
            used_lower.add(candidate.lower())
            return candidate
        counter += 1


def compute_sha256(data: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def normalize_notebook_url(url: str | None) -> str:
    """Normalize a NotebookLM URL for reliable manifest matching."""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.netloc:
        return url.strip().rstrip("/").lower()
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path.rstrip('/')}".lower()


def load_course_manifest(course_dir: Path) -> CourseManifest | None:
    """Load `manifest.json` from a course folder if present and valid."""
    manifest_path = course_dir / MANIFEST_FILENAME
    if not manifest_path.exists():
        return None
    try:
        return CourseManifest.model_validate_json(
            manifest_path.read_text(encoding="utf-8")
        )
    except Exception as exc:
        emit_log(f"[WARN] Could not parse existing {manifest_path.name}: {exc}")
        return None


def save_course_manifest(course_dir: Path, manifest: CourseManifest) -> Path:
    """Persist `manifest.json` cleanly inside the course download directory."""
    course_dir.mkdir(parents=True, exist_ok=True)
    manifest.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest_path = course_dir / MANIFEST_FILENAME
    manifest_path.write_text(
        manifest.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def manifest_has_uploaded(
    manifest: CourseManifest | None,
    target_notebook_url: str | None,
    *,
    url: str | None = None,
    sha256: str | None = None,
) -> bool:
    """Return True if an entry matching ``url`` or ``sha256`` was already uploaded to target notebook."""
    if manifest is None or not target_notebook_url:
        return False
    norm_target = normalize_notebook_url(target_notebook_url)
    norm_manifest = normalize_notebook_url(manifest.notebook_url)
    if not norm_target or not norm_manifest or norm_target != norm_manifest:
        return False

    norm_url = (url or "").strip().lower()
    norm_sha = (sha256 or "").strip().lower()
    for entry in manifest.entries:
        if not entry.uploaded:
            continue
        if norm_url and entry.url.strip().lower() == norm_url:
            return True
        if norm_sha and entry.sha256.strip().lower() == norm_sha:
            return True
    return False


def generate_topic_outline_markdown(
    outline: CourseOutline,
    lecture_topic_sections: set[int],
    course_dir: Path,
) -> tuple[Path, str] | None:
    """Generate `00_Topic_Questions_and_Outline.md` from lecture sections with meaningful summaries.

    Returns ``(file_path, sha256)`` or ``None`` if no sections have meaningful outline content.
    """
    selected_sections: list[CourseSection] = []
    for sec in outline.sections:
        if sec.section_index not in lecture_topic_sections:
            continue
        summary = (sec.section_summary_text or "").strip()
        if len(summary) >= 12:
            selected_sections.append(sec)

    if not selected_sections:
        return None

    is_uk = outline.detected_language == "uk"
    heading_suffix = (
        "Теми та основні питання курсу" if is_uk else "Topic Questions & Course Outline"
    )
    lines: list[str] = [
        f"# {outline.course_title} — {heading_suffix}",
        "",
        f"- **Course URL:** {outline.course_url}",
        f"- **Sections included:** {len(selected_sections)}",
        "",
        "---",
        "",
    ]

    for sec in selected_sections:
        lines.append(f"## {sec.section_title}")
        lines.append("")
        lines.append(sec.section_summary_text.strip())
        lines.append("")

    content = "\n".join(lines).rstrip() + "\n"
    data = content.encode("utf-8")
    course_dir.mkdir(parents=True, exist_ok=True)
    out_path = course_dir / TOPIC_OUTLINE_FILENAME
    out_path.write_bytes(data)
    return out_path, compute_sha256(data)


def parse_content_disposition_filename(header_value: str | None) -> str:
    """Extract decoded filename from an HTTP `Content-Disposition` header (RFC 5987 + legacy)."""
    if not header_value:
        return ""
    # Prefer RFC 5987 `filename*=UTF-8''...`
    rfc_match = re.search(
        r"filename\*\s*=\s*(?:[A-Za-z0-9_-]+'')?([^;]+)", header_value, re.IGNORECASE
    )
    if rfc_match:
        return unquote(rfc_match.group(1).strip().strip('"').strip("'"))

    plain_match = re.search(
        r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;]+)', header_value, re.IGNORECASE
    )
    if plain_match:
        raw = (
            (plain_match.group(1) or plain_match.group(2) or "")
            .strip()
            .strip('"')
            .strip("'")
        )
        return unquote(raw)
    return ""


def _sniff_extension_from_bytes(data: bytes) -> str:
    """Detect file extension from binary magic bytes (PDF, PNG, JPEG, GIF, WEBP, OOXML)."""
    if not data:
        return ""
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names:
                    return ".docx"
                if "ppt/presentation.xml" in names:
                    return ".pptx"
                if "xl/workbook.xml" in names:
                    return ".xlsx"
        except Exception:
            pass
        return ".zip"
    return ""


def detect_file_extension(
    *,
    content_disposition: str | None = None,
    final_url: str = "",
    content_type: str | None = None,
    data: bytes = b"",
    fallback_hint: str = "",
) -> str:
    """Determine accurate file extension from HTTP headers, final URL, magic bytes, or hint."""
    # 1. Content-Disposition filename
    cd_name = parse_content_disposition_filename(content_disposition)
    if cd_name:
        ext = Path(cd_name).suffix.lower()
        if ext and len(ext) <= 8:
            return ext

    # 2. Final URL path extension (ignore `.php` wrapper paths)
    if final_url:
        url_path = unquote(urlparse(final_url).path)
        ext = Path(url_path).suffix.lower()
        if (
            ext
            and ext not in {".php", ".html", ".htm", ".asp", ".aspx"}
            and len(ext) <= 8
        ):
            return ext

    # 3. Content-Type MIME mapping
    if content_type:
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime in MIME_TO_EXT:
            return MIME_TO_EXT[mime]

    # 4. Magic bytes sniffing
    sniffed = _sniff_extension_from_bytes(data)
    if sniffed:
        return sniffed

    # 5. Fallback hint
    return HINT_TO_EXT.get((fallback_hint or "").lower(), "")


class _MoodleResourceWrapperParser(HTMLParser):
    """Parses `/mod/resource/view.php` wrapper HTML to extract the direct `pluginfile.php` URL."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self._in_workaround = False
        self._workaround_depth = 0
        self.workaround_url: str | None = None
        self.object_url: str | None = None
        self.iframe_url: str | None = None
        self.pluginfile_urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        amap = {k.lower(): (v or "") for k, v in attrs}
        cls = amap.get("class", "").lower()
        el_id = amap.get("id", "").lower()

        if "resourceworkaround" in cls:
            self._in_workaround = True
            self._workaround_depth = 1
        elif self._in_workaround:
            self._workaround_depth += 1

        if t == "a":
            href = amap.get("href", "").strip()
            if href:
                abs_url = urljoin(self._base_url, href)
                if self._in_workaround and not self.workaround_url:
                    self.workaround_url = abs_url
                if "pluginfile.php" in abs_url.lower():
                    self.pluginfile_urls.append(abs_url)
        elif t == "object":
            data_url = amap.get("data", "").strip()
            if data_url and (
                el_id == "resourceobject" or "pluginfile.php" in data_url.lower()
            ):
                self.object_url = urljoin(self._base_url, data_url)
        elif t in {"iframe", "embed"}:
            src_url = amap.get("src", "").strip()
            if src_url and (
                el_id == "resourceobject" or "pluginfile.php" in src_url.lower()
            ):
                self.iframe_url = urljoin(self._base_url, src_url)

    def handle_endtag(self, tag: str) -> None:
        if self._in_workaround:
            self._workaround_depth -= 1
            if self._workaround_depth <= 0:
                self._in_workaround = False
                self._workaround_depth = 0


def extract_resource_binary_url(html_text: str, base_url: str) -> str | None:
    """Extract the actual downloadable binary URL from a Moodle `/mod/resource/view.php` wrapper."""
    parser = _MoodleResourceWrapperParser(base_url)
    parser.feed(html_text)
    parser.close()
    if parser.workaround_url:
        return parser.workaround_url
    if parser.object_url:
        return parser.object_url
    if parser.iframe_url:
        return parser.iframe_url
    for candidate in parser.pluginfile_urls:
        if "mod_resource/content" in candidate.lower():
            return candidate
    if parser.pluginfile_urls:
        return parser.pluginfile_urls[0]
    return None


def append_forcedownload_param(url: str) -> str:
    """Return URL with `forcedownload=1` query parameter appended."""
    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params["forcedownload"] = "1"
    return urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urlencode(params),
            "",
        )
    )


def resolve_download_url_for_resource(url: str) -> str:
    """Rewrite Google Slides/Docs/Drive links into direct PDF/download export URLs when applicable."""
    if not url:
        return url
    m_slides = GOOGLE_SLIDES_ID_RE.search(url)
    if m_slides:
        return f"https://docs.google.com/presentation/d/{m_slides.group(1)}/export/pdf"
    m_docs = GOOGLE_DOCS_ID_RE.search(url)
    if m_docs:
        return f"https://docs.google.com/document/d/{m_docs.group(1)}/export?format=pdf"
    m_drive = GOOGLE_DRIVE_ID_RE.search(url)
    if m_drive:
        return f"https://drive.google.com/uc?export=download&id={m_drive.group(1)}"
    return url


def _is_html_response(content_type: str, content_disposition: str, data: bytes) -> bool:
    """Return True if an HTTP response appears to be an HTML wrapper page rather than a file."""
    if content_disposition and "attachment" in content_disposition.lower():
        return False
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime in {"text/html", "application/xhtml+xml"}:
        return True
    head = data[:512].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html")):
        return True
    return False


async def _fetch_with_retries(
    request_ctx: APIRequestContext,
    url: str,
    *,
    max_attempts: int = 3,
    timeout_ms: int = 45_000,
    insecure_hosts: set[str] | None = None,
) -> tuple[bytes, dict[str, str], str, int]:
    """Perform an authenticated GET request with bounded retries on transient errors."""
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        check_cancelled()
        try:
            resp = await get_with_tls_fallback(
                request_ctx,
                url,
                max_redirects=10,
                timeout_ms=timeout_ms,
                insecure_hosts=insecure_hosts,
            )
            status = resp.status
            headers = {k.lower(): v for k, v in resp.headers.items()}
            final_url = resp.url or url
            body = await resp.body()
            if status >= 500 and attempt < max_attempts:
                delay = 1.5 * attempt
                emit_log(
                    f"[BACKOFF] Server HTTP {status} downloading {url}; retrying in {delay:.1f}s..."
                )
                await cancellable_sleep(delay)
                continue
            return body, headers, final_url, status
        except PlaywrightError as exc:
            last_exc = exc
            if attempt >= max_attempts:
                raise
            delay = 1.5 * attempt
            emit_log(
                f"[BACKOFF] Download attempt {attempt}/{max_attempts} failed ({exc}); "
                f"retrying in {delay:.1f}s..."
            )
            await cancellable_sleep(delay)

    assert last_exc is not None
    raise last_exc


async def fetch_authenticated_resource_bytes(
    request_ctx: APIRequestContext,
    url: str,
    *,
    insecure_hosts: set[str] | None = None,
) -> tuple[bytes, dict[str, str], str]:
    """Download a Moodle resource (resolving `/mod/resource/view.php` wrappers & checking login).

    Raises:
    - ``MoodleSessionExpiredError`` if redirected to Moodle login.
    - ``RuntimeError`` if HTTP error or unresolvable HTML page.
    """
    effective_insecure_hosts = set() if insecure_hosts is None else insecure_hosts
    target_url = resolve_download_url_for_resource(url)
    data, headers, final_url, status = await _fetch_with_retries(
        request_ctx, target_url, insecure_hosts=effective_insecure_hosts
    )

    content_type = headers.get("content-type", "")
    content_disp = headers.get("content-disposition", "")

    if _is_html_response(content_type, content_disp, data):
        html_text = data.decode("utf-8", errors="replace")
        if is_moodle_login_html(html_text, final_url):
            raise MoodleSessionExpiredError(
                "Moodle session expired (redirected to /login/index.php)."
            )

        # Resolve Moodle `/mod/resource/view.php` HTML wrapper page.
        resolved = extract_resource_binary_url(html_text, final_url)
        if resolved and resolved != target_url:
            data, headers, final_url, status = await _fetch_with_retries(
                request_ctx, resolved, insecure_hosts=effective_insecure_hosts
            )
            content_type = headers.get("content-type", "")
            content_disp = headers.get("content-disposition", "")

        # Fallback: retry original Moodle resource URL with ?forcedownload=1.
        if (
            _is_html_response(content_type, content_disp, data)
            and "/mod/resource/view.php" in target_url.lower()
        ):
            fd_url = append_forcedownload_param(target_url)
            data, headers, final_url, status = await _fetch_with_retries(
                request_ctx, fd_url, insecure_hosts=effective_insecure_hosts
            )
            content_type = headers.get("content-type", "")
            content_disp = headers.get("content-disposition", "")

        if _is_html_response(content_type, content_disp, data):
            html_again = data.decode("utf-8", errors="replace")
            if is_moodle_login_html(html_again, final_url):
                raise MoodleSessionExpiredError(
                    "Moodle session expired (redirected to /login/index.php)."
                )
            raise RuntimeError(
                f"Expected binary file but received HTML page from {final_url} (HTTP {status})."
            )

    if status >= 400:
        raise RuntimeError(f"HTTP {status} while downloading {final_url}")
    if not data:
        raise RuntimeError(f"Downloaded empty 0-byte response from {final_url}")

    return data, headers, final_url


async def download_and_prepare_selected(
    request_ctx: APIRequestContext,
    *,
    outline: CourseOutline,
    selected_items: list[ExportCandidateItem],
    course_dir: Path,
    manifest: CourseManifest | None,
    target_notebook_url: str | None,
    convert_pptx: bool = True,
    max_concurrency: int = 3,
) -> tuple[list[DownloadedFile], int, int, list[str], list[str]]:
    """Download all selected items concurrently, deduplicate by SHA-256, and convert if needed.

    Returns:
        ``(downloaded_files, duplicate_binary_count, already_uploaded_count, failed_downloads, skipped_unsupported)``
    """
    course_dir.mkdir(parents=True, exist_ok=True)
    total = len(selected_items)
    pad_width = 3 if total >= 100 else 2

    # 1. Pre-check manifest URL skips before hitting the network.
    items_to_fetch: list[tuple[int, ExportCandidateItem]] = []
    already_uploaded_count = 0

    for order_idx, item in enumerate(selected_items, start=1):
        check_cancelled()
        if manifest_has_uploaded(manifest, target_notebook_url, url=item.resource.url):
            already_uploaded_count += 1
            emit_log(
                f"[SKIP] Already uploaded to target notebook (manifest URL match): "
                f"{item.resource.title}"
            )
            continue
        items_to_fetch.append((order_idx, item))

    if not items_to_fetch:
        return [], 0, already_uploaded_count, [], []

    # 2. Bounded concurrent authenticated download.
    sem = asyncio.Semaphore(max(1, max_concurrency))
    insecure_hosts: set[str] = set()
    raw_results: dict[
        int, tuple[ExportCandidateItem, bytes, dict[str, str], str] | Exception
    ] = {}

    async def _download_one(order_idx: int, item: ExportCandidateItem) -> None:
        async with sem:
            check_cancelled()
            emit_log(
                f"[DOWNLOAD] ({order_idx}/{total}) Fetching: {item.resource.title} ..."
            )
            try:
                data, headers, final_url = await fetch_authenticated_resource_bytes(
                    request_ctx,
                    item.resource.url,
                    insecure_hosts=insecure_hosts,
                )
                raw_results[order_idx] = (item, data, headers, final_url)
            except MoodleSessionExpiredError:
                raise
            except Exception as exc:
                raw_results[order_idx] = exc

    tasks = [
        asyncio.create_task(_download_one(idx, item)) for idx, item in items_to_fetch
    ]
    try:
        await asyncio.gather(*tasks)
    except MoodleSessionExpiredError:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise

    # 3. Deterministic ordering, SHA-256 binary deduplication, save to disk, and conversion.
    downloaded_files: list[DownloadedFile] = []
    failed_downloads: list[str] = []
    skipped_unsupported: list[str] = []
    duplicate_binary_count = 0
    seen_hashes: dict[str, str] = {}
    used_filenames_lower: set[str] = {
        TOPIC_OUTLINE_FILENAME.lower(),
        MANIFEST_FILENAME.lower(),
    }
    if (
        manifest is not None
        and target_notebook_url
        and normalize_notebook_url(manifest.notebook_url)
        == normalize_notebook_url(target_notebook_url)
    ):
        for entry in manifest.entries:
            if entry.uploaded:
                used_filenames_lower.add(entry.local_filename.lower())
                if entry.upload_filename:
                    used_filenames_lower.add(entry.upload_filename.lower())

    for order_idx, item in items_to_fetch:
        check_cancelled()
        res_obj = raw_results.get(order_idx)
        if res_obj is None:
            continue
        if isinstance(res_obj, Exception):
            msg = f"{item.resource.title}: {res_obj}"
            failed_downloads.append(msg)
            emit_log(f"[ERROR] Download failed — {msg}")
            continue

        item_obj, data, headers, final_url = res_obj
        sha256 = compute_sha256(data)

        # Check manifest SHA-256 skip (catches identical file uploaded under a different URL).
        if manifest_has_uploaded(manifest, target_notebook_url, sha256=sha256):
            already_uploaded_count += 1
            emit_log(
                f"[SKIP] Already uploaded to target notebook (SHA-256 match): "
                f"{item_obj.resource.title}"
            )
            continue

        # Check exact binary duplicate within this run.
        if sha256 in seen_hashes:
            duplicate_binary_count += 1
            emit_log(
                f"[SKIP] Exact binary duplicate (SHA-256 matches {seen_hashes[sha256]}): "
                f"{item_obj.resource.title}"
            )
            continue

        ext = detect_file_extension(
            content_disposition=headers.get("content-disposition"),
            final_url=final_url,
            content_type=headers.get("content-type"),
            data=data,
            fallback_hint=item_obj.resource.file_hint,
        )

        prefix = f"{order_idx:0{pad_width}d}_"
        base_name = sanitize_windows_filename(
            f"{prefix}{item_obj.resource.title}",
            ext,
        )
        unique_name = deduplicate_filename(base_name, used_filenames_lower)
        local_path = course_dir / unique_name
        local_path.write_bytes(data)
        seen_hashes[sha256] = unique_name

        size_kb = max(1, len(data) // 1024)
        emit_log(f"[DOWNLOAD] Saved {unique_name} ({size_kb} KB)")

        # Format compatibility conversion for NotebookLM.
        upload_path, converted_from, skip_warn = await prepare_file_for_notebooklm(
            local_path,
            convert_pptx=convert_pptx,
        )
        if skip_warn:
            skipped_unsupported.append(skip_warn)
            emit_log(f"[WARN] {skip_warn}")
        elif upload_path is not None and upload_path != local_path:
            used_filenames_lower.add(upload_path.name.lower())

        downloaded_files.append(
            DownloadedFile(
                item_id=item_obj.resource.item_id,
                title=item_obj.resource.title,
                url=item_obj.resource.url,
                local_path=local_path,
                upload_path=upload_path,
                sha256=sha256,
                ext=ext,
                converted_from=converted_from,
                skipped_reason=skip_warn,
            )
        )

    return (
        downloaded_files,
        duplicate_binary_count,
        already_uploaded_count,
        failed_downloads,
        skipped_unsupported,
    )
