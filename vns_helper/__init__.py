"""VNS Helper — Moodle Course Lecture Exporter & NotebookLM Uploader package."""

from vns_helper.ai import GeminiCourseClassifier
from vns_helper.browser import inspect_cdp_course_tabs
from vns_helper.config import (
    CDP_URL,
    DEFAULT_ENABLE_REASONING,
    DEFAULT_ENV_EXAMPLE_PATH,
    DEFAULT_ENV_PATH,
    MODEL_NAME,
    MODEL_PRESETS,
    PROJECT_DIR,
    SolverConfig,
    load_env_settings,
    save_env_settings,
)
from vns_helper.exporter import (
    ClassifiedResource,
    CourseClassificationResult,
    CourseManifest,
    CourseOutline,
    CourseResource,
    CourseSection,
    ExportCandidateItem,
    ExportResult,
    ManifestEntry,
    export_selected_course,
    scan_and_classify_course,
)
from vns_helper.models import TabInfo
from vns_helper.runtime import SessionCancelled, SolverCallbacks

__all__ = [
    "CDP_URL",
    "ClassifiedResource",
    "CourseClassificationResult",
    "CourseManifest",
    "CourseOutline",
    "CourseResource",
    "CourseSection",
    "DEFAULT_ENABLE_REASONING",
    "DEFAULT_ENV_EXAMPLE_PATH",
    "DEFAULT_ENV_PATH",
    "ExportCandidateItem",
    "ExportResult",
    "GeminiCourseClassifier",
    "MODEL_NAME",
    "MODEL_PRESETS",
    "ManifestEntry",
    "PROJECT_DIR",
    "SessionCancelled",
    "SolverCallbacks",
    "SolverConfig",
    "TabInfo",
    "export_selected_course",
    "inspect_cdp_course_tabs",
    "load_env_settings",
    "save_env_settings",
    "scan_and_classify_course",
]
