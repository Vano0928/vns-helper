"""AI course resource classification and Gemini API helper package."""

from vns_helper.ai.course_classifier import (
    COURSE_CLASSIFIER_INSTRUCTION,
    FORMAT_PRIORITY_RANK,
    GeminiCourseClassifier,
    reconcile_classification_result,
)
from vns_helper.ai.gemini import (
    build_thinking_config,
    compute_backoff_delay,
    is_non_retryable_api_error,
    is_rate_limit_or_overload_error,
)

__all__ = [
    "COURSE_CLASSIFIER_INSTRUCTION",
    "FORMAT_PRIORITY_RANK",
    "GeminiCourseClassifier",
    "build_thinking_config",
    "compute_backoff_delay",
    "is_non_retryable_api_error",
    "is_rate_limit_or_overload_error",
    "reconcile_classification_result",
]
