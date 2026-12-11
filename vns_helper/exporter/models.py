"""Domain models, Pydantic classification schemas, and manifest schemas for Lecture Exporter."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ResourceDecision = Literal["keep", "optional", "skip"]

ResourceCategory = Literal[
    "lecture_slides",
    "lecture_notes",
    "exam_questions",
    "reference_sheet",
    "lab_work",
    "practical_work",
    "admin_doc",
    "literature",
    "duplicate",
    "other",
]

CourseLanguage = Literal["uk", "en"]


@dataclass
class CourseSection:
    """Single Moodle course section/topic with cleaned rich-text summary."""

    section_index: int
    section_title: str
    section_summary_text: str = ""
    was_collapsed: bool = False


@dataclass
class CourseResource:
    """Single activity or folder file discovered on a Moodle course page."""

    item_id: str
    section_index: int
    section_title: str
    parent_folder: str | None = None
    title: str = ""
    mod_type: str = "resource"
    url: str = ""
    file_hint: str = "unknown"
    details: str = ""
    is_folder_item: bool = False
    pre_filtered_reason: str | None = None


@dataclass
class CourseOutline:
    """Structured course outline scraped from a Moodle `/course/view.php` page."""

    course_title: str
    course_url: str
    detected_language: CourseLanguage = "uk"
    sections: list[CourseSection] = field(default_factory=list)
    all_resources: list[CourseResource] = field(default_factory=list)
    candidates: list[CourseResource] = field(default_factory=list)
    pre_filtered: list[CourseResource] = field(default_factory=list)


class ClassifiedResource(BaseModel):
    """Gemini classification & deduplication decision for one candidate course resource."""

    item_id: str = Field(description="Exact item_id from the input candidate list.")
    decision: ResourceDecision = Field(
        description="'keep' for core lecture/exam materials, 'optional' for useful reference sheets, 'skip' otherwise."
    )
    category: ResourceCategory = Field(
        description="Semantic category of the resource."
    )
    duplicate_group: str | None = Field(
        default=None,
        description="Short shared group slug when two or more items represent the same lecture/topic in different formats or locations.",
    )
    duplicate_of: str | None = Field(
        default=None,
        description="When category is 'duplicate', the item_id of the higher-priority file being kept.",
    )
    reason: str = Field(
        default="",
        description="Short, crisp explanation matching the course language.",
    )
    section_is_lecture_topic: bool = Field(
        default=False,
        description="True if this item's section summary contains high-value lecture outlines or key topic/exam questions.",
    )


class CourseClassificationResult(BaseModel):
    """Structured JSON output returned by Gemini for an entire course (or chunk)."""

    items: list[ClassifiedResource] = Field(
        default_factory=list,
        description="Classification decision for every candidate item_id provided.",
    )
    lecture_topic_sections: list[int] = Field(
        default_factory=list,
        description="List of section_index values whose summaries contain useful lecture topic outlines or key study/exam questions.",
    )


@dataclass
class ExportCandidateItem:
    """Combined candidate resource + AI classification + user selection state for review UI."""

    resource: CourseResource
    classification: ClassifiedResource
    selected: bool = False
    already_uploaded: bool = False
    duplicate_of_title: str | None = None


class ManifestEntry(BaseModel):
    """Tracks one downloaded and/or uploaded source file inside `manifest.json`."""

    item_id: str
    title: str
    url: str
    local_filename: str
    upload_filename: str | None = None
    sha256: str
    uploaded: bool = False
    uploaded_at: str | None = None
    converted_from: str | None = None


class CourseManifest(BaseModel):
    """Per-course persistence manifest enabling incremental NotebookLM updates."""

    course_url: str
    course_title: str
    notebook_url: str | None = None
    notebook_title: str | None = None
    updated_at: str | None = None
    entries: list[ManifestEntry] = Field(default_factory=list)


@dataclass
class DownloadedFile:
    """Result of downloading and optionally converting a single selected resource."""

    item_id: str
    title: str
    url: str
    local_path: Path
    upload_path: Path | None
    sha256: str
    ext: str
    converted_from: str | None = None
    skipped_reason: str | None = None


@dataclass
class ExportResult:
    """Final execution summary for a Lecture Exporter run."""

    course_title: str
    course_url: str
    download_dir: Path
    notebook_url: str | None
    notebook_title: str
    selected_count: int = 0
    downloaded_count: int = 0
    converted_count: int = 0
    duplicate_binary_count: int = 0
    already_uploaded_count: int = 0
    uploaded_count: int = 0
    failed_downloads: list[str] = field(default_factory=list)
    failed_uploads: list[str] = field(default_factory=list)
    skipped_unsupported: list[str] = field(default_factory=list)
    topic_outline_path: Path | None = None
    prompt_sent: bool = False
    download_only: bool = False
    cleaned_up_local: bool = False
    status: Literal["completed", "downloaded", "aborted", "error"] = "completed"
    detail: str = ""
