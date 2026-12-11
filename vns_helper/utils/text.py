"""Pure text normalization and Moodle/VNS URL helpers."""

from __future__ import annotations

import re

CHAR_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u02bc": "'",
        "\u0060": "'",
        "\u00b4": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00ab": '"',
        "\u00bb": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00a0": " ",
    }
)


def normalize_whitespace(text: str) -> str:
    """Normalize typographic punctuation/NBSP, collapse whitespace, and trim."""
    return re.sub(r"\s+", " ", text.translate(CHAR_TRANSLATION)).strip()


def is_vns_course_url(url: str) -> bool:
    """Return True if URL points to a Moodle/VNS course view page (`/course/view.php`)."""
    return "/course/view.php" in url.lower()
