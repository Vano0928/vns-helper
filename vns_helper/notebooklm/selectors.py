"""Centralized, resilient NotebookLM DOM selectors and multilingual (EN/UK) patterns."""

from __future__ import annotations

NOTEBOOKLM_HOME_URL = "https://notebooklm.google.com/"

NOTEBOOKLM_HOSTS: tuple[str, ...] = (
    "notebooklm.google.com",
    "notebook.google.com",
)

GOOGLE_AUTH_URL_MARKERS: tuple[str, ...] = (
    "accounts.google.com",
    "/servicelogin",
    "/v3/signin",
    "/signin/v2",
)

GOOGLE_AUTH_FORM_SELECTORS: tuple[str, ...] = (
    "input#identifierId:visible",
    "input[type='email'][name='identifier']:visible",
    "input[type='password'][name='Passwd']:visible",
)

# ---------------------------------------------------------------------------
# 1. Create New Notebook
# ---------------------------------------------------------------------------
CREATE_NOTEBOOK_TEXT_PATTERNS: tuple[str, ...] = (
    "Create new notebook",
    "Create new",
    "New notebook",
    "Створити новий блокнот",
    "Створити новий",
    "Новий блокнот",
    "Створити блокнот",
    "Створити",
)

CREATE_NOTEBOOK_CSS_SELECTORS: tuple[str, ...] = (
    "button.create-new-button",
    "mat-card.create-new-action-button",
    "[data-testid='create-notebook-button']",
    "button[aria-label*='Create new' i]",
    "button[aria-label*='New notebook' i]",
    "button[aria-label*='Створити новий' i]",
    "button[aria-label*='Новий блокнот' i]",
    "button[aria-label*='Створити' i]",
)

# ---------------------------------------------------------------------------
# 2. Notebook Title Input
# ---------------------------------------------------------------------------
NOTEBOOK_TITLE_CSS_SELECTORS: tuple[str, ...] = (
    "input.title-input",
    "input[aria-label*='notebook title' i]",
    "input[aria-label*='Rename' i]",
    "input[aria-label*='title' i]",
    "input[aria-label*='назв' i]",
    "input[placeholder*='Untitled' i]",
    "input[placeholder*='Без назви' i]",
    "[contenteditable='true'].title-input",
    "header input[type='text']",
    ".notebook-title input",
)

# ---------------------------------------------------------------------------
# 3. Add Sources Button (toolbar / sources panel)
# ---------------------------------------------------------------------------
ADD_SOURCES_TEXT_PATTERNS: tuple[str, ...] = (
    "Add sources",
    "Add source",
    "Upload a source",
    "Додати джерела",
    "Додати джерело",
    "Завантажити джерело",
    "Add",
    "Додати",
)

ADD_SOURCES_CSS_SELECTORS: tuple[str, ...] = (
    "button.add-source-button",
    "[data-testid='add-source-button']",
    "button[aria-label*='Add source' i]",
    "button[aria-label*='Add sources' i]",
    "button[aria-label*='Додати джерел' i]",
)

# ---------------------------------------------------------------------------
# 4. Upload Files / Choose File Trigger (inside Add Sources dialog)
# ---------------------------------------------------------------------------
# Full patterns safe ONLY inside an active Add Sources modal dialog.
# Never include generic Ukrainian words like "Огляд" (substring of "Відеоогляд").
UPLOAD_FILES_TEXT_PATTERNS: tuple[str, ...] = (
    "Add files",
    "Add file",
    "Upload sources",
    "Upload files",
    "Choose file",
    "Select files",
    "Select from device",
    "Upload from your computer",
    "Upload from your device",
    "Додати файли",
    "Додати файл",
    "Завантажити джерела",
    "Завантажити файли",
    "Вибрати файл",
    "Виберіть файл",
    "Вибрати з пристрою",
    "Завантажити з комп'ютера",
    "Завантажити з пристрою",
    "Upload",
    "Завантажити",
)

# Strict multi-word patterns safe when searching outside a detected dialog container
# (avoids matching Studio cards like "Відеоогляд" or chat chips like "Я хочу завантажити...").
UPLOAD_FILES_STRICT_TEXT_PATTERNS: tuple[str, ...] = (
    "Add files",
    "Add file",
    "Upload files",
    "Choose file",
    "Select files",
    "Select from device",
    "Upload from your computer",
    "Upload from your device",
    "Додати файли",
    "Додати файл",
    "Завантажити файли",
    "Вибрати файл",
    "Виберіть файл",
    "Вибрати з пристрою",
    "Завантажити з комп'ютера",
    "Завантажити з пристрою",
)

UPLOAD_FILES_CSS_SELECTORS: tuple[str, ...] = (
    "button.upload-button",
    "[data-testid='upload-source-button']",
    "button[aria-label*='Add file' i]",
    "button[aria-label*='Upload' i]",
    "button[aria-label*='Choose file' i]",
    "button[aria-label*='Додати файл' i]",
    "button[aria-label*='Завантаж' i]",
    "button[aria-label*='Вибрати файл' i]",
    ".dropzone button",
    ".upload-dropzone button",
    ".dropzone",
)

# Strict CSS selectors safe outside a detected dialog container (avoids generic
# aria-label*='Завантаж' which in Ukrainian also matches "Download").
UPLOAD_FILES_STRICT_CSS_SELECTORS: tuple[str, ...] = (
    "button.upload-button",
    "[data-testid='upload-source-button']",
    "button[aria-label*='Add file' i]",
    "button[aria-label*='Upload file' i]",
    "button[aria-label*='Upload source' i]",
    "button[aria-label*='Choose file' i]",
    "button[aria-label*='Додати файл' i]",
    "button[aria-label*='Завантажити файл' i]",
    "button[aria-label*='Завантажити джерел' i]",
    "button[aria-label*='Вибрати файл' i]",
    ".dropzone button",
    ".upload-dropzone button",
    ".dropzone",
)

FILE_INPUT_SELECTOR = "input[type='file']"

DIALOG_CONTAINER_SELECTOR = "mat-dialog-container:visible, [role='dialog']:visible"

MODAL_CLOSE_CSS_SELECTORS: tuple[str, ...] = (
    "mat-dialog-container button[aria-label*='Close' i]",
    "mat-dialog-container button[aria-label*='Закрити' i]",
    "[role='dialog'] button[aria-label*='Close' i]",
    "[role='dialog'] button[aria-label*='Закрити' i]",
    "button.close-button",
)

# ---------------------------------------------------------------------------
# 5. Upload / Ingestion Progress & Error Indicators
# ---------------------------------------------------------------------------
INGESTION_PROGRESS_SELECTORS: tuple[str, ...] = (
    "mat-spinner:visible",
    "mat-progress-spinner:visible",
    "mat-progress-bar:visible",
    "[role='progressbar']:visible",
    ".source-uploading:visible",
    ".uploading-indicator:visible",
    ".source-loading:visible",
    "[aria-busy='true']:visible",
)

SOURCE_ERROR_SELECTORS: tuple[str, ...] = (
    "mat-snack-bar-container:visible",
    ".mat-mdc-snack-bar-label:visible",
    "[role='alert']:visible",
    ".source-error:visible",
    ".upload-error:visible",
)

# ---------------------------------------------------------------------------
# 6. Chat / Query Input & Submit Control (Stage 7)
# ---------------------------------------------------------------------------
CHAT_INPUT_CSS_SELECTORS: tuple[str, ...] = (
    "textarea.query-box-input",
    "textarea[aria-label*='Query' i]",
    "textarea[aria-label*='Ask' i]",
    "textarea[aria-label*='запит' i]",
    "textarea[aria-label*='Поставте' i]",
    "textarea[placeholder*='Start typing' i]",
    "textarea[placeholder*='Почніть вводити' i]",
    "textarea[placeholder*='Ask' i]",
    "textarea[placeholder*='Поставте' i]",
    "textarea[placeholder*='Запит' i]",
    "textarea[placeholder*='Напишіть' i]",
    "form textarea",
    "[role='textbox'][contenteditable='true']",
)

CHAT_SUBMIT_CSS_SELECTORS: tuple[str, ...] = (
    "button.submit-button",
    "button[aria-label*='Submit' i]",
    "button[aria-label*='Send' i]",
    "button[aria-label*='Надіслати' i]",
    "button[aria-label*='Відправити' i]",
    "form button[type='submit']",
)
