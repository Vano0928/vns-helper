"""NotebookLM CDP browser automation package."""

from vns_helper.notebooklm.selectors import NOTEBOOKLM_HOME_URL
from vns_helper.notebooklm.uploader import (
    is_google_auth_url,
    upload_sources_to_notebooklm,
)

__all__ = [
    "NOTEBOOKLM_HOME_URL",
    "is_google_auth_url",
    "upload_sources_to_notebooklm",
]
