"""Utility helpers for text normalization and Moodle course URL detection."""

from vns_helper.utils.text import (
    CHAR_TRANSLATION,
    is_vns_course_url,
    normalize_whitespace,
)

__all__ = [
    "CHAR_TRANSLATION",
    "is_vns_course_url",
    "normalize_whitespace",
]
