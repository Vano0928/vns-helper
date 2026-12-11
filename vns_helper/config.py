"""Configuration constants and `.env` synchronization for Lecture Exporter."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re

from dotenv import dotenv_values, load_dotenv

load_dotenv()

# Repository root (parent of the `vns_helper/` package directory).
PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_DIR / ".env"
DEFAULT_ENV_EXAMPLE_PATH = PROJECT_DIR / ".env.example"

DEFAULT_MODEL_NAME = "gemini-3.5-flash-lite"

MODEL_PRESETS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
)

PROMPT_PRESET_KEYS: tuple[str, ...] = (
    "roadmap",
    "cheatsheet",
    "selftest",
    "custom",
    "none",
)


def sanitize_prompt_preset(preset: str | None) -> str:
    """Normalize a starter prompt preset key to a valid value."""
    cleaned = (preset or "").strip().lower()
    if cleaned in PROMPT_PRESET_KEYS:
        return cleaned
    return "roadmap"


def sanitize_model_name(model_name: str | None) -> str:
    """Normalize model ID and fall back from deprecated Gemini 2.5 models."""
    cleaned = (model_name or "").strip()
    if not cleaned or "gemini-2.5" in cleaned.lower():
        return DEFAULT_MODEL_NAME
    return cleaned


def parse_bool_env(raw: str | None, default: bool = False) -> bool:
    """Parse common truthy strings from environment variables."""
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_float_env(raw: str | None, default: float) -> float:
    """Parse a float environment variable with a safe fallback."""
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def parse_int_env(raw: str | None, default: int) -> int:
    """Parse an integer environment variable with a safe fallback."""
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


# Default runtime settings sourced from the environment at import time.
CDP_URL = os.getenv("CHROME_CDP_URL") or os.getenv("CDP_URL") or "http://localhost:9222"
MODEL_NAME = sanitize_model_name(os.getenv("GEMINI_MODEL", DEFAULT_MODEL_NAME))
DEFAULT_ENABLE_REASONING = parse_bool_env(os.getenv("ENABLE_REASONING"), False)

POST_NAVIGATION_SETTLE_SEC = 0.9
NAVIGATION_TIMEOUT_MS = 30_000
RETRY_BASE_DELAY_SEC = 1.5
RETRY_RATE_LIMIT_BASE_DELAY_SEC = 3.0
RETRY_MAX_DELAY_SEC = 30.0

# Lecture Exporter -> NotebookLM defaults
DEFAULT_EXPORTER_DOWNLOAD_DIR = os.getenv("EXPORTER_DOWNLOAD_DIR", "./downloads")
DEFAULT_EXPORTER_UPLOAD_BATCH_SIZE = parse_int_env(
    os.getenv("EXPORTER_UPLOAD_BATCH_SIZE"), 10
)
DEFAULT_EXPORTER_UPLOAD_TIMEOUT_SEC = parse_int_env(
    os.getenv("EXPORTER_UPLOAD_TIMEOUT_SEC"), 180
)
DEFAULT_EXPORTER_INCLUDE_TOPIC_OUTLINE = parse_bool_env(
    os.getenv("EXPORTER_INCLUDE_TOPIC_OUTLINE"), True
)
DEFAULT_EXPORTER_CONVERT_PPTX = parse_bool_env(os.getenv("EXPORTER_CONVERT_PPTX"), True)
DEFAULT_EXPORTER_DELETE_AFTER_UPLOAD = parse_bool_env(
    os.getenv("EXPORTER_DELETE_AFTER_UPLOAD"), False
)
DEFAULT_EXPORTER_PROMPT_PRESET = sanitize_prompt_preset(
    os.getenv("EXPORTER_DEFAULT_PROMPT_PRESET", "roadmap")
)


@dataclass
class SolverConfig:
    """Runtime configuration shared by CLI and GUI exporter sessions."""

    api_key: str = ""
    model_name: str = MODEL_NAME
    enable_reasoning: bool = DEFAULT_ENABLE_REASONING
    cdp_url: str = CDP_URL
    exporter_download_dir: str = DEFAULT_EXPORTER_DOWNLOAD_DIR
    exporter_upload_batch_size: int = DEFAULT_EXPORTER_UPLOAD_BATCH_SIZE
    exporter_upload_timeout_sec: int = DEFAULT_EXPORTER_UPLOAD_TIMEOUT_SEC
    exporter_include_topic_outline: bool = DEFAULT_EXPORTER_INCLUDE_TOPIC_OUTLINE
    exporter_convert_pptx: bool = DEFAULT_EXPORTER_CONVERT_PPTX
    exporter_delete_after_upload: bool = DEFAULT_EXPORTER_DELETE_AFTER_UPLOAD
    exporter_default_prompt_preset: str = DEFAULT_EXPORTER_PROMPT_PRESET

    def normalized(self) -> SolverConfig:
        """Return a copy with validated/clamped numeric parameters."""
        batch_size = max(1, min(50, int(self.exporter_upload_batch_size)))
        upload_timeout = max(15, min(900, int(self.exporter_upload_timeout_sec)))
        download_dir = (self.exporter_download_dir or "").strip() or "./downloads"
        return SolverConfig(
            api_key=self.api_key.strip(),
            model_name=sanitize_model_name(self.model_name),
            enable_reasoning=bool(self.enable_reasoning),
            cdp_url=self.cdp_url.strip() or "http://localhost:9222",
            exporter_download_dir=download_dir,
            exporter_upload_batch_size=batch_size,
            exporter_upload_timeout_sec=upload_timeout,
            exporter_include_topic_outline=bool(self.exporter_include_topic_outline),
            exporter_convert_pptx=bool(self.exporter_convert_pptx),
            exporter_delete_after_upload=bool(self.exporter_delete_after_upload),
            exporter_default_prompt_preset=sanitize_prompt_preset(
                self.exporter_default_prompt_preset
            ),
        )


def default_solver_config() -> SolverConfig:
    """Build a SolverConfig from current environment variables and defaults."""
    return SolverConfig(
        api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "",
        model_name=MODEL_NAME,
        enable_reasoning=DEFAULT_ENABLE_REASONING,
        cdp_url=CDP_URL,
        exporter_download_dir=os.getenv(
            "EXPORTER_DOWNLOAD_DIR", DEFAULT_EXPORTER_DOWNLOAD_DIR
        ),
        exporter_upload_batch_size=parse_int_env(
            os.getenv("EXPORTER_UPLOAD_BATCH_SIZE"), DEFAULT_EXPORTER_UPLOAD_BATCH_SIZE
        ),
        exporter_upload_timeout_sec=parse_int_env(
            os.getenv("EXPORTER_UPLOAD_TIMEOUT_SEC"),
            DEFAULT_EXPORTER_UPLOAD_TIMEOUT_SEC,
        ),
        exporter_include_topic_outline=parse_bool_env(
            os.getenv("EXPORTER_INCLUDE_TOPIC_OUTLINE"),
            DEFAULT_EXPORTER_INCLUDE_TOPIC_OUTLINE,
        ),
        exporter_convert_pptx=parse_bool_env(
            os.getenv("EXPORTER_CONVERT_PPTX"), DEFAULT_EXPORTER_CONVERT_PPTX
        ),
        exporter_delete_after_upload=parse_bool_env(
            os.getenv("EXPORTER_DELETE_AFTER_UPLOAD"),
            DEFAULT_EXPORTER_DELETE_AFTER_UPLOAD,
        ),
        exporter_default_prompt_preset=sanitize_prompt_preset(
            os.getenv("EXPORTER_DEFAULT_PROMPT_PRESET", DEFAULT_EXPORTER_PROMPT_PRESET)
        ),
    )


def load_env_settings(
    env_path: Path = DEFAULT_ENV_PATH,
    example_path: Path = DEFAULT_ENV_EXAMPLE_PATH,
) -> SolverConfig:
    """Load configuration from `.env`, falling back to `.env.example` and built-in defaults."""
    merged: dict[str, str] = {}
    if example_path.exists():
        for k, v in dotenv_values(example_path).items():
            if v is not None:
                merged[k] = v
    if env_path.exists():
        for k, v in dotenv_values(env_path).items():
            if v is not None:
                merged[k] = v

    api_key = merged.get("GEMINI_API_KEY", "").strip()
    if api_key.lower() in {"your_api_key_here", "your-api-key-here"}:
        api_key = ""
    if not api_key and not env_path.exists():
        api_key = (
            os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
        ).strip()

    raw_cdp = (
        merged.get("CHROME_CDP_URL") or merged.get("CDP_URL") or "http://localhost:9222"
    ).strip()

    return SolverConfig(
        api_key=api_key,
        model_name=sanitize_model_name(merged.get("GEMINI_MODEL", DEFAULT_MODEL_NAME)),
        enable_reasoning=parse_bool_env(merged.get("ENABLE_REASONING"), False),
        cdp_url=raw_cdp or "http://localhost:9222",
        exporter_download_dir=merged.get("EXPORTER_DOWNLOAD_DIR", "./downloads").strip()
        or "./downloads",
        exporter_upload_batch_size=parse_int_env(
            merged.get("EXPORTER_UPLOAD_BATCH_SIZE"), 10
        ),
        exporter_upload_timeout_sec=parse_int_env(
            merged.get("EXPORTER_UPLOAD_TIMEOUT_SEC"), 180
        ),
        exporter_include_topic_outline=parse_bool_env(
            merged.get("EXPORTER_INCLUDE_TOPIC_OUTLINE"), True
        ),
        exporter_convert_pptx=parse_bool_env(merged.get("EXPORTER_CONVERT_PPTX"), True),
        exporter_delete_after_upload=parse_bool_env(
            merged.get("EXPORTER_DELETE_AFTER_UPLOAD"), False
        ),
        exporter_default_prompt_preset=sanitize_prompt_preset(
            merged.get("EXPORTER_DEFAULT_PROMPT_PRESET", "roadmap")
        ),
    ).normalized()


def save_env_settings(
    config: SolverConfig,
    env_path: Path = DEFAULT_ENV_PATH,
    example_path: Path = DEFAULT_ENV_EXAMPLE_PATH,
) -> None:
    """Persist SolverConfig values to `.env` while preserving comments and other keys."""
    cfg = config.normalized()
    updates: dict[str, str] = {
        "GEMINI_API_KEY": cfg.api_key,
        "GEMINI_MODEL": cfg.model_name,
        "ENABLE_REASONING": "true" if cfg.enable_reasoning else "false",
        "CHROME_CDP_URL": cfg.cdp_url,
        "EXPORTER_DOWNLOAD_DIR": cfg.exporter_download_dir,
        "EXPORTER_UPLOAD_BATCH_SIZE": str(cfg.exporter_upload_batch_size),
        "EXPORTER_UPLOAD_TIMEOUT_SEC": str(cfg.exporter_upload_timeout_sec),
        "EXPORTER_INCLUDE_TOPIC_OUTLINE": (
            "true" if cfg.exporter_include_topic_outline else "false"
        ),
        "EXPORTER_CONVERT_PPTX": "true" if cfg.exporter_convert_pptx else "false",
        "EXPORTER_DELETE_AFTER_UPLOAD": (
            "true" if cfg.exporter_delete_after_upload else "false"
        ),
        "EXPORTER_DEFAULT_PROMPT_PRESET": cfg.exporter_default_prompt_preset,
    }

    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()
    elif example_path.exists():
        existing_lines = example_path.read_text(encoding="utf-8").splitlines()
    else:
        existing_lines = []

    seen: set[str] = set()
    new_lines: list[str] = []
    key_pattern = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")

    for line in existing_lines:
        match = key_pattern.match(line)
        if match and match.group(1) in updates:
            key = match.group(1)
            new_lines.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            new_lines.append(line)

    missing = [k for k in updates if k not in seen]
    if missing:
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
        for key in missing:
            new_lines.append(f"{key}={updates[key]}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    # Keep current process environment synchronized as well.
    for key, value in updates.items():
        os.environ[key] = value
