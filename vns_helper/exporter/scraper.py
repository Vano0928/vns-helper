"""Stage 1 & Stage 2: Moodle course DOM outline scraper, folder traversal, and pre-filter."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse, urlunparse

from playwright.async_api import Error as PlaywrightError, Page

from vns_helper.browser.cdp import get_with_tls_fallback
from vns_helper.exporter.models import (
    CourseLanguage,
    CourseOutline,
    CourseResource,
    CourseSection,
)
from vns_helper.runtime import cancellable_sleep, check_cancelled, emit_log
from vns_helper.utils.text import is_vns_course_url, normalize_whitespace

# Module types excluded deterministically before calling Gemini (Stage 2).
EXCLUDED_MOD_TYPES: frozenset[str] = frozenset(
    {
        "assign",
        "quiz",
        "forum",
        "choice",
        "feedback",
        "attendance",
        "bigbluebuttonbn",
        "lti",
        "label",
        "page",
        "glossary",
        "workshop",
        "survey",
        "chat",
        "wiki",
    }
)

# File extensions mapped to normalized format hints.
EXT_TO_HINT: dict[str, str] = {
    ".pdf": "pdf",
    ".pptx": "pptx",
    ".odp": "pptx",
    ".ppt": "ppt",
    ".docx": "docx",
    ".odt": "docx",
    ".rtf": "docx",
    ".doc": "doc",
    ".md": "md",
    ".markdown": "md",
    ".txt": "txt",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".bmp": "image",
    ".svg": "image",
    ".zip": "archive",
    ".rar": "archive",
    ".7z": "archive",
    ".tar": "archive",
    ".gz": "archive",
    ".tgz": "archive",
    ".xlsx": "xlsx",
    ".xls": "xlsx",
    ".csv": "xlsx",
    ".ods": "xlsx",
    ".cpp": "code",
    ".cc": "code",
    ".c": "code",
    ".h": "code",
    ".hpp": "code",
    ".py": "code",
    ".java": "code",
    ".cs": "code",
    ".js": "code",
    ".ts": "code",
    ".html": "code",
    ".css": "code",
    ".sql": "code",
    ".ipynb": "code",
    ".mp3": "media",
    ".wav": "media",
    ".mp4": "media",
    ".mkv": "media",
    ".avi": "media",
}

# Section/folder name patterns indicating lab-report submission areas where fetching
# standalone `/mod/folder/view.php` pages is unnecessary.
LAB_SUBMISSION_FOLDER_PATTERNS: tuple[str, ...] = (
    "звіти до лабораторних",
    "звіт до лабораторної",
    "здача лабораторних",
    "здача звітів",
    "lab report submission",
    "lab reports",
    "assignment submission",
)

COURSE_TITLE_PREFIX_RE = re.compile(r"^(?:курс|course)\s*:\s*", re.IGNORECASE)
COURSE_TITLE_SUFFIX_RE = re.compile(
    r"\s*(?:\||—|–|-)\s*(?:внс(?:\s+ну\s+лп)?|vns|moodle).*$",
    re.IGNORECASE,
)
MODTYPE_CLASS_RE = re.compile(r"\bmodtype_([a-z0-9_]+)\b", re.IGNORECASE)
MOD_URL_RE = re.compile(r"/mod/([a-z0-9_]+)/", re.IGNORECASE)
CYRILLIC_RE = re.compile(r"[а-яА-ЯіїєґІЇЄҐ]")
UKRAINIAN_MARKER_RE = re.compile(r"[іїєґІЇЄҐ]")
LATIN_RE = re.compile(r"[a-zA-Z]")

LOGIN_HTML_MARKERS: tuple[str, ...] = (
    "/login/index.php",
    'id="login"',
    "id='login'",
    'name="logintoken"',
    "вхід на сайт",
)


def canonicalize_course_url(url: str) -> str:
    """Return a clean canonical Moodle course URL (keeping `?id=...` without fragments)."""
    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.netloc:
        return url.strip()
    qs = parse_qs(parsed.query)
    clean_query = (
        urlencode({"id": qs["id"][0]}) if "id" in qs and qs["id"] else parsed.query
    )
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", clean_query, ""))


def clean_course_title(raw_title: str) -> str:
    """Strip Moodle/VNS title chrome ('Курс: ...', '| ВНС') and collapse whitespace."""
    cleaned = normalize_whitespace(raw_title or "")
    cleaned = COURSE_TITLE_PREFIX_RE.sub("", cleaned)
    cleaned = COURSE_TITLE_SUFFIX_RE.sub("", cleaned)
    return cleaned.strip(" -|—–:") or "VNS Course"


def detect_course_language(
    course_title: str,
    sections: list[CourseSection],
    resources: list[CourseResource],
) -> CourseLanguage:
    """Detect whether the course is primarily Ukrainian ('uk') or English ('en')."""
    sample_parts = [course_title]
    sample_parts.extend(s.section_title for s in sections[:12])
    sample_parts.extend(r.title for r in resources[:25])
    sample = " ".join(sample_parts)

    if UKRAINIAN_MARKER_RE.search(sample):
        return "uk"

    cyr_count = len(CYRILLIC_RE.findall(sample))
    lat_count = len(LATIN_RE.findall(sample))
    if cyr_count >= 5 and cyr_count >= lat_count * 0.25:
        return "uk"
    return "en"


def extract_mod_type(class_attr: str, url: str = "") -> str:
    """Extract Moodle module type (e.g. 'resource', 'folder', 'assign') from CSS classes or URL."""
    match = MODTYPE_CLASS_RE.search(class_attr or "")
    if match:
        return match.group(1).lower()
    url_match = MOD_URL_RE.search(url or "")
    if url_match:
        return url_match.group(1).lower()
    if "pluginfile.php" in (url or "").lower():
        return "resource"
    return "unknown"


def is_google_slides_or_drive_url(url: str) -> bool:
    """Return True if URL points to a direct Google Slides or Google Drive presentation/doc."""
    if not url:
        return False
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    path = parsed.path.lower()
    if host == "docs.google.com":
        return "/presentation/" in path or "/document/" in path
    if host == "drive.google.com":
        return "/file/" in path or "/open" in path or "/uc" in path
    return False


def infer_file_hint(
    *,
    title: str = "",
    url: str = "",
    icon_src: str = "",
    icon_alt: str = "",
    details: str = "",
    mod_type: str = "",
) -> str:
    """Infer a compact normalized format hint from URL, filename, Moodle icons, and details."""
    url_lower = (url or "").lower()
    if "docs.google.com/presentation" in url_lower:
        return "google_slides"
    if is_google_slides_or_drive_url(url):
        return "google_drive"

    # 1. Extension from URL path (especially pluginfile.php URLs).
    if url:
        parsed_path = unquote(urlparse(url).path)
        ext = Path(parsed_path).suffix.lower()
        if ext in EXT_TO_HINT:
            return EXT_TO_HINT[ext]

    # 2. Extension from visible title / filename.
    if title:
        clean_title = title.strip().rstrip(".,;:")
        ext = Path(clean_title).suffix.lower()
        if ext in EXT_TO_HINT:
            return EXT_TO_HINT[ext]

    # 3. Moodle icon src & alt attributes (e.g. `theme/image.php/.../f/pdf`).
    icon_combined = f"{icon_src} {icon_alt}".lower()
    icon_rules: tuple[tuple[tuple[str, ...], str], ...] = (
        (("f/pdf", "/pdf", "pdf document", "документ pdf", "pdf"), "pdf"),
        (("f/powerpoint", "f/impress", "powerpoint", "презентац", "pptx"), "pptx"),
        (("f/document", "f/writer", "msword", "word", "документ", "docx"), "docx"),
        (("f/spreadsheet", "f/calc", "excel", "таблиц", "xlsx"), "xlsx"),
        (
            (
                "f/image",
                "f/jpeg",
                "f/png",
                "f/bmp",
                "f/gif",
                "image",
                "зображ",
                "малюн",
            ),
            "image",
        ),
        (("f/archive", "archive", "архів", "zip"), "archive"),
        (("f/text", "text file", "текстов"), "txt"),
        (("f/sourcecode", "source code", "код"), "code"),
        (("f/audio", "f/video", "f/mpeg", "f/mp3", "f/avi", "video", "audio"), "media"),
    )
    for markers, hint in icon_rules:
        if any(m in icon_combined for m in markers):
            return hint

    # 4. Moodle `.resourcelinkdetails` (e.g. "1.2MB PDF document", "PowerPoint").
    details_lower = (details or "").lower()
    if details_lower:
        for markers, hint in icon_rules:
            if any(m in details_lower for m in markers):
                return hint

    if mod_type == "url":
        return "url"
    return "unknown"


def should_skip_standalone_folder_fetch(section_title: str, folder_title: str) -> bool:
    """Return True if a standalone folder obviously belongs to a lab-report submission area."""
    combined = f"{section_title} {folder_title}".lower()
    return any(pat in combined for pat in LAB_SUBMISSION_FOLDER_PATTERNS)


def prefilter_resources(
    resources: list[CourseResource],
) -> tuple[list[CourseResource], list[CourseResource]]:
    """Stage 2 deterministic pre-filter.

    Returns ``(candidates, pre_filtered)`` without mutating the input list order.
    """
    candidates: list[CourseResource] = []
    pre_filtered: list[CourseResource] = []

    for res in resources:
        mod = (res.mod_type or "unknown").lower()

        if mod in EXCLUDED_MOD_TYPES:
            res.pre_filtered_reason = f"Excluded Moodle module type ({mod})"
            pre_filtered.append(res)
            continue

        if mod == "url":
            if is_google_slides_or_drive_url(res.url):
                candidates.append(res)
            else:
                res.pre_filtered_reason = "External URL activity (excluded by default)"
                pre_filtered.append(res)
            continue

        if mod in {"resource", "folder"}:
            if not res.url.strip():
                res.pre_filtered_reason = "Resource link has no downloadable URL"
                pre_filtered.append(res)
                continue
            candidates.append(res)
            continue

        res.pre_filtered_reason = f"Unsupported/non-lecture module type ({mod})"
        pre_filtered.append(res)

    return candidates, pre_filtered


class _MoodleFolderHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser extracting `pluginfile.php` links from `/mod/folder/view.php`."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self.files: list[dict[str, str]] = []
        self._seen_urls: set[str] = set()
        self._in_anchor = False
        self._current_href = ""
        self._current_text_parts: list[str] = []
        self._current_icon_src = ""
        self._current_icon_alt = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag.lower() == "a":
            href = attr_map.get("href", "").strip()
            if "pluginfile.php" in href.lower():
                abs_url = urljoin(self._base_url, href)
                self._in_anchor = True
                self._current_href = abs_url
                self._current_text_parts = []
                self._current_icon_src = ""
                self._current_icon_alt = ""
        elif self._in_anchor and tag.lower() == "img":
            if not self._current_icon_src:
                self._current_icon_src = attr_map.get("src", "").strip()
            if not self._current_icon_alt:
                self._current_icon_alt = attr_map.get("alt", "").strip()

    def handle_data(self, data: str) -> None:
        if self._in_anchor:
            self._current_text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_anchor:
            self._in_anchor = False
            url = self._current_href
            if url and url not in self._seen_urls:
                self._seen_urls.add(url)
                text = normalize_whitespace(" ".join(self._current_text_parts))
                if not text:
                    text = unquote(Path(urlparse(url).path).name)
                self.files.append(
                    {
                        "title": text,
                        "url": url,
                        "icon_src": self._current_icon_src,
                        "icon_alt": self._current_icon_alt,
                    }
                )
            self._current_href = ""
            self._current_text_parts = []


def parse_moodle_folder_html(html_text: str, base_url: str) -> list[dict[str, str]]:
    """Extract all `pluginfile.php` file entries from a `/mod/folder/view.php` HTML page."""
    parser = _MoodleFolderHTMLParser(base_url)
    parser.feed(html_text)
    parser.close()
    return parser.files


def is_moodle_login_html(html_text: str, final_url: str = "") -> bool:
    """Return True if an HTTP response appears to be a Moodle login redirect/page."""
    if "/login/index.php" in (final_url or "").lower():
        return True
    sample = (html_text or "")[:6000].lower()
    if any(marker in sample for marker in LOGIN_HTML_MARKERS):
        if (
            'name="username"' in sample
            or 'name="password"' in sample
            or "/login/index.php" in sample
        ):
            return True
    return False


# JavaScript helper executed inside the open Moodle course page to safely expand
# only lazily-collapsed sections whose activities are not yet present in the DOM.
_EXPAND_LAZY_SECTIONS_JS = r"""
() => {
    const sections = Array.from(document.querySelectorAll(
        'li.section.main, li.section.course-section, div.course-content > ul.topics > li.section, div.course-content > ul.weeks > li.section, [data-for="section"]'
    ));
    const unique = sections.filter(el => !sections.some(other => other !== el && other.contains(el)));
    let clicked = 0;
    for (const sec of unique) {
        const hasActivities = sec.querySelectorAll('li.activity').length > 0;
        if (hasActivities) continue;
        const toggle = sec.querySelector(
            'a[data-toggle="collapse"][aria-expanded="false"], ' +
            'button[data-toggle="collapse"][aria-expanded="false"], ' +
            'a[data-bs-toggle="collapse"][aria-expanded="false"], ' +
            'button[data-bs-toggle="collapse"][aria-expanded="false"], ' +
            '.course-section-header .icons-collapse-expand.collapsed, ' +
            '.the_toggle.toggle_closed'
        );
        if (toggle && typeof toggle.click === 'function') {
            try {
                toggle.click();
                clicked += 1;
            } catch (e) {}
        }
    }
    return clicked;
}
"""

# JavaScript DOM outline extractor supporting Moodle 3.x and 4.x (Boost / Classic /
# Collapsed Topics) without relying on screenshots or element visibility.
_SCRAPE_COURSE_DOM_JS = r"""
() => {
    const isCourseDom = Boolean(
        document.querySelector(
            '.course-content, ul.topics, ul.weeks, [data-for="course_sectionlist"], body.path-course-view'
        )
    );
    if (!isCourseDom) {
        return { is_course: false, course_title: document.title || '', sections: [] };
    }

    const cleanSpaces = (str) => (str || '').replace(/\u00a0/g, ' ').replace(/[ \t]+/g, ' ').trim();

    const extractCleanTitle = (node) => {
        if (!node) return '';
        const clone = node.cloneNode(true);
        clone.querySelectorAll(
            '.accesshide, .sr-only, .visually-hidden, .badge, .activitybadge, .resourcelinkdetails, script, style'
        ).forEach(el => el.remove());
        return cleanSpaces(clone.textContent || '');
    };

    const htmlNodeToMarkdown = (root) => {
        if (!root) return '';
        const clone = root.cloneNode(true);
        clone.querySelectorAll('.accesshide, .sr-only, .visually-hidden, script, style').forEach(el => el.remove());

        const lines = [];
        const walk = (node, listCtx = null) => {
            if (!node) return;
            if (node.nodeType === Node.TEXT_NODE) {
                const txt = (node.nodeValue || '').replace(/\u00a0/g, ' ');
                if (txt.trim()) {
                    if (lines.length === 0) lines.push(txt.trim());
                    else lines[lines.length - 1] += (lines[lines.length - 1].endsWith('\n') || lines[lines.length - 1] === '' ? '' : ' ') + txt.trim();
                }
                return;
            }
            if (node.nodeType !== Node.ELEMENT_NODE) return;

            const tag = node.tagName.toLowerCase();
            if (tag === 'br') {
                lines.push('');
                return;
            }
            if (tag === 'ol' || tag === 'ul') {
                let idx = 1;
                for (const child of Array.from(node.children)) {
                    if (child.tagName && child.tagName.toLowerCase() === 'li') {
                        const prefix = tag === 'ol' ? `${idx}. ` : '- ';
                        const itemText = cleanSpaces(child.textContent || '');
                        if (itemText) lines.push(prefix + itemText);
                        idx += 1;
                    }
                }
                lines.push('');
                return;
            }
            if (/^h[1-6]$/.test(tag)) {
                const heading = cleanSpaces(node.textContent || '');
                if (heading) {
                    lines.push(`### ${heading}`);
                    lines.push('');
                }
                return;
            }
            if (tag === 'p' || tag === 'div' || tag === 'section' || tag === 'blockquote' || tag === 'tr') {
                const hasBlockChild = Array.from(node.children).some(c =>
                    ['p', 'div', 'ul', 'ol', 'table', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote'].includes(c.tagName.toLowerCase())
                );
                if (!hasBlockChild) {
                    const text = cleanSpaces(node.textContent || '');
                    if (text) lines.push(text);
                    return;
                }
                for (const child of Array.from(node.childNodes)) {
                    walk(child, listCtx);
                }
                lines.push('');
                return;
            }
            for (const child of Array.from(node.childNodes)) {
                walk(child, listCtx);
            }
        };

        walk(clone);
        return lines
            .map(line => line.replace(/[ \t]+/g, ' ').trim())
            .join('\n')
            .replace(/\n{3,}/g, '\n\n')
            .trim();
    };

    const headingEl = document.querySelector(
        '.page-header-headings h1, #page-header h1, header#page-header h1, h1.h2, main h1'
    );
    const courseTitle = extractCleanTitle(headingEl) || cleanSpaces(document.title || '');

    const rawSections = Array.from(document.querySelectorAll(
        'li.section.main, li.section.course-section, div.course-content > ul.topics > li.section, div.course-content > ul.weeks > li.section, [data-for="section"]'
    ));
    const sectionNodes = rawSections.filter(el => !rawSections.some(other => other !== el && other.contains(el)));

    const sections = [];
    sectionNodes.forEach((sec, seqIdx) => {
        // Determine section index from id="section-N" or data-number or sequential fallback.
        let sectionIndex = seqIdx;
        const idAttr = sec.getAttribute('id') || '';
        const idMatch = idAttr.match(/section-(\d+)/);
        if (idMatch) {
            sectionIndex = parseInt(idMatch[1], 10);
        } else if (sec.dataset && sec.dataset.number !== undefined && /^\d+$/.test(sec.dataset.number)) {
            sectionIndex = parseInt(sec.dataset.number, 10);
        }

        const titleEl = sec.querySelector(
            '.course-section-header .sectionname, .course-section-header h3, .course-section-header h2, ' +
            'h3.sectionname, h2.sectionname, .sectionname, .section-title, .the_toggle h3'
        );
        let sectionTitle = extractCleanTitle(titleEl);
        if (!sectionTitle) {
            sectionTitle = sectionIndex === 0 ? 'Загальне' : `Section ${sectionIndex}`;
        }

        // Check collapsed state (Bootstrap 4/5 or Collapsed Topics).
        const collapseToggle = sec.querySelector(
            '.course-section-header [aria-expanded], .icons-collapse-expand, .the_toggle'
        );
        const collapseContent = sec.querySelector('.course-content-item-content.collapse, .content.collapse');
        let wasCollapsed = false;
        if (collapseToggle) {
            if (collapseToggle.getAttribute('aria-expanded') === 'false' || collapseToggle.classList.contains('collapsed') || collapseToggle.classList.contains('toggle_closed')) {
                wasCollapsed = true;
            }
        } else if (collapseContent && !collapseContent.classList.contains('show')) {
            wasCollapsed = true;
        }

        // Section summary text (excluding activity items).
        const summaryEl = sec.querySelector(
            '[data-for="sectioninfo"] .summarytext, .summary .no-overflow, .summarytext, .summary'
        );
        let summaryText = '';
        if (summaryEl && !summaryEl.closest('li.activity')) {
            summaryText = htmlNodeToMarkdown(summaryEl);
        }

        // Activities directly inside this section.
        const activityNodes = Array.from(sec.querySelectorAll('li.activity')).filter(act => {
            const parentSec = act.closest('li.section, [data-for="section"]');
            return !parentSec || parentSec === sec;
        });

        const activities = [];
        activityNodes.forEach((act, actIdx) => {
            const actId = (act.getAttribute('id') || '').trim() || `sec${sectionIndex}-act${actIdx + 1}`;
            const classAttr = act.className || '';
            const detailsEl = act.querySelector('.resourcelinkdetails, .activity-altcontent .resourcelinkdetails');
            const detailsText = detailsEl ? cleanSpaces(detailsEl.textContent || '') : '';

            // Check if this activity is an inline Moodle folder tree (mod_folder).
            const isFolderClass = /\bmodtype_folder\b/i.test(classAttr);
            const pluginLinks = Array.from(act.querySelectorAll('a[href*="pluginfile.php"]'));

            if (isFolderClass && pluginLinks.length > 0) {
                const folderHeadingEl = act.querySelector(
                    '.activityname .instancename, .activityname a, .activityinstance .instancename, .activity-instance .activityname, .fp-filename-icon .fp-filename'
                );
                const folderTitle = extractCleanTitle(folderHeadingEl) || 'Folder';
                const seenHrefs = new Set();
                let fileSeq = 0;

                for (const link of pluginLinks) {
                    const href = link.href || '';
                    if (!href || seenHrefs.has(href)) continue;
                    seenHrefs.add(href);
                    fileSeq += 1;

                    const fnEl = link.querySelector('.fp-filename') || link;
                    let fileTitle = extractCleanTitle(fnEl);
                    if (!fileTitle) {
                        try {
                            fileTitle = decodeURIComponent(new URL(href).pathname.split('/').pop() || '');
                        } catch (e) {
                            fileTitle = href;
                        }
                    }

                    const iconImg = link.querySelector('img') || (link.parentElement ? link.parentElement.querySelector('img') : null);
                    activities.push({
                        item_id: `${actId}-f${fileSeq}`,
                        parent_folder: folderTitle,
                        title: fileTitle,
                        class_attr: classAttr,
                        url: href,
                        icon_src: iconImg ? (iconImg.getAttribute('src') || '') : '',
                        icon_alt: iconImg ? (iconImg.getAttribute('alt') || '') : '',
                        details: detailsText,
                        is_folder_item: true,
                    });
                }
                return;
            }

            // Regular activity or standalone linked folder (`/mod/folder/view.php`).
            const mainLink = act.querySelector(
                '.activityname a.aalink, .activityname a, .activityinstance a.aalink, .activityinstance a, a.aalink, a[href*="/mod/"]'
            );
            const href = mainLink ? (mainLink.href || '') : '';
            const nameEl = act.querySelector(
                '.activityname .instancename, .activityname a, .activityinstance .instancename, .instancename'
            ) || mainLink;
            const title = extractCleanTitle(nameEl);

            const iconImg = act.querySelector(
                'img.activityicon, .activityiconcontainer img, .activityinstance img.icon, img.icon'
            );
            const iconSrc = iconImg ? (iconImg.getAttribute('src') || '') : '';
            const iconAlt = iconImg ? (iconImg.getAttribute('alt') || '') : '';

            activities.push({
                item_id: actId,
                parent_folder: null,
                title: title,
                class_attr: classAttr,
                url: href,
                icon_src: iconSrc,
                icon_alt: iconAlt,
                details: detailsText,
                is_folder_item: false,
            });
        });

        sections.push({
            section_index: sectionIndex,
            section_title: sectionTitle,
            section_summary_text: summaryText,
            was_collapsed: wasCollapsed,
            activities: activities,
        });
    });

    return {
        is_course: true,
        course_title: courseTitle,
        sections: sections,
    };
}
"""


async def scrape_course_outline(page: Page) -> CourseOutline:
    """Stage 1 & Stage 2: Scrape a Moodle course DOM, expand linked folders, and pre-filter.

    Raises ``ValueError`` if the target page is not a Moodle course page or contains no sections.
    """
    check_cancelled()
    current_url = page.url or ""
    if not is_vns_course_url(current_url):
        # Still inspect DOM in case a custom Moodle URL alias renders a course page,
        # but fail cleanly with a helpful message if it's not a course page.
        emit_log(
            f"[WARN] Active tab URL does not contain '/course/view.php': {current_url}. "
            "Checking page DOM for Moodle course structure..."
        )

    emit_log(f"[SCAN] Inspecting Moodle course DOM: {current_url}")

    # Step 1a: Safely expand lazily-collapsed sections (only those missing activities in DOM).
    try:
        expanded_count = await page.evaluate(_EXPAND_LAZY_SECTIONS_JS)
        if expanded_count:
            emit_log(
                f"[SCAN] Expanded {expanded_count} lazily-collapsed section(s) to load activities..."
            )
            await cancellable_sleep(0.7)
    except PlaywrightError as exc:
        emit_log(f"[WARN] Could not check collapsed sections: {exc}")

    check_cancelled()

    # Step 1b: Extract full structured outline directly from DOM.
    try:
        raw = await page.evaluate(_SCRAPE_COURSE_DOM_JS)
    except PlaywrightError as exc:
        raise ValueError(f"Failed to read course page DOM: {exc}") from exc

    if not isinstance(raw, dict) or not raw.get("is_course"):
        raise ValueError(
            "The selected browser tab does not appear to be an open VNS (Moodle) course page "
            "(/course/view.php). Open a VNS course page in Chrome and try again."
        )

    raw_sections = raw.get("sections") or []
    if not raw_sections:
        raise ValueError(
            "Course page loaded, but no Moodle course sections were found in the DOM. "
            "Ensure you are logged into VNS and on a valid course page."
        )

    course_title = clean_course_title(str(raw.get("course_title") or ""))
    canonical_url = canonicalize_course_url(current_url)

    sections: list[CourseSection] = []
    all_resources: list[CourseResource] = []
    standalone_folders: list[CourseResource] = []
    seen_item_ids: set[str] = set()

    for sec_data in raw_sections:
        sec_idx = int(sec_data.get("section_index", len(sections)))
        sec_title = normalize_whitespace(str(sec_data.get("section_title") or "")) or (
            "Загальне" if sec_idx == 0 else f"Section {sec_idx}"
        )
        sec_summary = str(sec_data.get("section_summary_text") or "").strip()
        was_collapsed = bool(sec_data.get("was_collapsed", False))

        sections.append(
            CourseSection(
                section_index=sec_idx,
                section_title=sec_title,
                section_summary_text=sec_summary,
                was_collapsed=was_collapsed,
            )
        )

        for act in sec_data.get("activities") or []:
            raw_id = str(
                act.get("item_id") or f"sec{sec_idx}-item{len(all_resources) + 1}"
            )
            item_id = raw_id
            suffix = 2
            while item_id in seen_item_ids:
                item_id = f"{raw_id}-{suffix}"
                suffix += 1
            seen_item_ids.add(item_id)

            url = str(act.get("url") or "").strip()
            class_attr = str(act.get("class_attr") or "")
            mod_type = extract_mod_type(class_attr, url)
            title = normalize_whitespace(str(act.get("title") or ""))
            parent_folder_raw = act.get("parent_folder")
            parent_folder = (
                normalize_whitespace(str(parent_folder_raw))
                if parent_folder_raw
                else None
            )
            details = normalize_whitespace(str(act.get("details") or ""))
            is_folder_item = bool(act.get("is_folder_item", False))
            icon_src = str(act.get("icon_src") or "")
            icon_alt = str(act.get("icon_alt") or "")

            file_hint = infer_file_hint(
                title=title,
                url=url,
                icon_src=icon_src,
                icon_alt=icon_alt,
                details=details,
                mod_type=mod_type,
            )

            res = CourseResource(
                item_id=item_id,
                section_index=sec_idx,
                section_title=sec_title,
                parent_folder=parent_folder,
                title=title or url,
                mod_type=mod_type,
                url=url,
                file_hint=file_hint,
                details=details,
                is_folder_item=is_folder_item,
            )

            if (
                mod_type == "folder"
                and not is_folder_item
                and "/mod/folder/view.php" in url.lower()
            ):
                standalone_folders.append(res)
            else:
                all_resources.append(res)

    # Step 1c: Traverse standalone `/mod/folder/view.php` pages via authenticated context.request.
    if standalone_folders:
        insecure_hosts: set[str] = set()
        emit_log(
            f"[SCAN] Found {len(standalone_folders)} standalone folder link(s); inspecting..."
        )
        for folder_res in standalone_folders:
            check_cancelled()
            if should_skip_standalone_folder_fetch(
                folder_res.section_title, folder_res.title
            ):
                folder_res.pre_filtered_reason = (
                    "Skipped standalone lab-report submission folder fetch"
                )
                all_resources.append(folder_res)
                emit_log(
                    f"[SKIP] Skipping lab-report folder fetch: {folder_res.title!r} "
                    f"(section: {folder_res.section_title!r})"
                )
                continue

            try:
                resp = await get_with_tls_fallback(
                    page.context.request,
                    folder_res.url,
                    max_redirects=10,
                    timeout_ms=20_000,
                    insecure_hosts=insecure_hosts,
                )
                html_text = await resp.text()
                if is_moodle_login_html(html_text, resp.url):
                    emit_log(
                        f"[WARN] Moodle session appears expired while reading folder "
                        f"{folder_res.title!r}; please ensure you are logged into VNS."
                    )
                    continue
                folder_files = parse_moodle_folder_html(
                    html_text, resp.url or folder_res.url
                )
                if not folder_files:
                    emit_log(
                        f"[INFO] Standalone folder {folder_res.title!r} contained 0 file links."
                    )
                    continue

                emit_log(
                    f"[SCAN] Extracted {len(folder_files)} file(s) from folder {folder_res.title!r}."
                )
                for f_idx, f_info in enumerate(folder_files, start=1):
                    f_id = f"{folder_res.item_id}-f{f_idx}"
                    while f_id in seen_item_ids:
                        f_id = f"{f_id}x"
                    seen_item_ids.add(f_id)

                    f_title = f_info["title"]
                    f_url = f_info["url"]
                    f_hint = infer_file_hint(
                        title=f_title,
                        url=f_url,
                        icon_src=f_info.get("icon_src", ""),
                        icon_alt=f_info.get("icon_alt", ""),
                        mod_type="folder",
                    )
                    all_resources.append(
                        CourseResource(
                            item_id=f_id,
                            section_index=folder_res.section_index,
                            section_title=folder_res.section_title,
                            parent_folder=folder_res.title,
                            title=f_title,
                            mod_type="folder",
                            url=f_url,
                            file_hint=f_hint,
                            is_folder_item=True,
                        )
                    )
            except PlaywrightError as exc:
                emit_log(
                    f"[WARN] Failed to fetch standalone folder {folder_res.title!r}: {exc}"
                )

    # Step 2: Deterministic Pre-Filtering.
    # Keep any standalone folders already tagged with pre_filtered_reason out of candidates.
    already_skipped = [r for r in all_resources if r.pre_filtered_reason is not None]
    unfiltered = [r for r in all_resources if r.pre_filtered_reason is None]
    candidates, newly_filtered = prefilter_resources(unfiltered)
    pre_filtered = already_skipped + newly_filtered

    detected_lang = detect_course_language(course_title, sections, all_resources)

    emit_log(
        f"[SCAN] Course: {course_title!r} ({detected_lang.upper()}) | "
        f"Sections: {len(sections)} | Total activities/files: {len(all_resources)} | "
        f"Pre-filtered: {len(pre_filtered)} | Candidates for AI: {len(candidates)}"
    )

    return CourseOutline(
        course_title=course_title,
        course_url=canonical_url,
        detected_language=detected_lang,
        sections=sections,
        all_resources=all_resources,
        candidates=candidates,
        pre_filtered=pre_filtered,
    )
