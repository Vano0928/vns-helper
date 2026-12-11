# VNS Helper — Course Lecture Exporter for NotebookLM

**VNS Helper** connects to your existing authenticated Google Chrome session over the Chrome DevTools Protocol (CDP), scrapes a VNS / Moodle course page, uses **Google Gemini** to identify and deduplicate core lecture materials, downloads and converts them into NotebookLM-friendly formats, and uploads everything straight into **Google NotebookLM** — with an optional starter study prompt.

Available as both a **CustomTkinter desktop app** and a **CLI tool**.

---

## Key Features

- **Structured Moodle DOM Scraping** — Automatically expands collapsed course sections and traverses both inline and standalone Moodle folders (`mod_folder`) to discover course files, slides, and Google Slides/Drive links.
- **AI Classification & Format-Priority Deduplication** — Deterministic pre-filtering drops non-lecture Moodle activities (forums, assignments, glossaries, etc.), then Gemini classifies remaining files into `KEEP`, `OPTIONAL`, and `SKIP`, grouping duplicates of the same lecture and keeping only the best format for NotebookLM (`pdf > docx > md > txt > pptx > doc/ppt > image`).
- **Interactive Review Table** — Inspect every detected file, format badge, section, decision pill, and AI reason before downloading or uploading, with quick toggles (_Select Keep Only_, _Select Keep + Optional_, _Select All_, _Select None_, _Show Skipped_).
- **Automatic Topic Outline Export** — Extracts meaningful topic plans and key exam/study questions from Moodle section summaries into `00_Topic_Questions_and_Outline.md` so NotebookLM can cross-reference required course topics against your slides.
- **Incremental `manifest.json` Updates** — Tracks downloaded files, URLs, SHA-256 hashes, and upload status per course so re-running against an existing NotebookLM URL appends only new or changed materials.
- **PPTX / Legacy Office Conversion Fallback** — Converts `.pptx`, `.ppt`, `.doc`, `.odp`, and `.odt` files to `.pdf` using LibreOffice when installed, automatically falling back to a pure-Python `.pptx` → `.md` extractor (slides, tables, and speaker notes) if LibreOffice is unavailable.
- **Batched NotebookLM Upload via CDP with `[HOLD]` Safety** — Creates a new notebook (or opens an existing one), titles it, uploads sources in configurable batches, and safely pauses with `[HOLD]` if Google requires sign-in or an unexpected UI change occurs so you can intervene in Chrome and click **Resume**.
- **Optional Study-Prep Starter Prompts** — Automatically sends a bilingual (Ukrainian or English, matching the detected course language) starter prompt once ingestion completes: _Exam Study Roadmap_ (`roadmap`), _High-Yield Exam Cheat Sheet_ (`cheatsheet`), _Exam Self-Test Generator_ (`selftest`), `custom`, or `none`.
- **Download Only Mode** — Download, organize, and convert course lecture files locally into `./downloads/<Course Name>/` without touching NotebookLM.

---

## Prerequisites

- **Python** `>= 3.10`
- **[`uv`](https://docs.astral.sh/uv/)** package and environment manager
- **Google Gemini API key** — create one in [Google AI Studio](https://aistudio.google.com/apikey)
- **Google Chrome** launched with remote debugging enabled (`--remote-debugging-port=9222`) and signed in to your VNS/Moodle portal and Google NotebookLM account
- **LibreOffice** _(optional)_ — enables high-fidelity `.pptx` / `.ppt` / `.doc` → `.pdf` conversion before upload (without it, `.pptx` files automatically fall back to Markdown text extraction)

---

## Installation & Setup

### 1. Clone and install dependencies

```bash
git clone https://github.com/<your-username>/vns-helper.git
cd vns-helper
uv sync
```

### 2. Configure `.env`

Copy `.env.example` to `.env` and add your Gemini API key:

```bash
cp .env.example .env
```

Or on Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set `GEMINI_API_KEY` (you can also configure and save all settings directly inside the **Settings** tab of the desktop GUI).

### 3. Launch Chrome with Remote Debugging (CDP)

Start Chrome with a dedicated debug profile so Playwright can attach to your authenticated session:

**Windows (PowerShell):**

```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="$env:TEMP\chrome-debug-profile"
```

**macOS:**

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir="/tmp/chrome-debug-profile"
```

**Linux:**

```bash
google-chrome --remote-debugging-port=9222 --user-data-dir="/tmp/chrome-debug-profile"
```

In that Chrome window, log in to your VNS/Moodle course page (`/course/view.php?id=...`) and make sure you are signed in to [NotebookLM](https://notebooklm.google.com/).

---

## Usage

### Desktop GUI (Recommended)

Launch the native CustomTkinter application with either command:

```bash
uv run gui.py
```

or:

```bash
uv run main.py --ui
```

1. Open the **Settings** tab to verify your `GEMINI_API_KEY`, Gemini model, and Chrome CDP connection (_Test Connection_).
2. Switch to **Lecture Exporter**, click **Scan Open Tabs** (or leave _Active Tab_ selected), and click **Scan & Classify**.
3. Review and adjust the selected files in the review table, choose a Notebook title (or paste an **Existing Notebook URL** to append), pick a **Starter Prompt** preset (or check **Download Only**), and click **Export Selected to NotebookLM**.
4. If NotebookLM requests login or pauses on a UI step, complete the action in Chrome and click **Resume**.

### CLI Mode

Running `main.py` without `--ui` executes the Lecture Exporter directly in your terminal:

```bash
# Scan the active Chrome tab, review the classification table, and export to NotebookLM
uv run main.py

# Target a specific course URL and download locally without uploading
uv run main.py --course-url "https://vns.lpnu.ua/course/view.php?id=12345" --download-only

# Append only new/un-uploaded lectures to an existing NotebookLM notebook
uv run main.py --notebook-url "https://notebooklm.google.com/notebook/..." --yes

# Include OPTIONAL reference sheets, set a custom title, and use the cheat sheet starter prompt
uv run main.py --include-optional --notebook-title "Discrete Math" --prompt-preset cheatsheet
```

#### CLI Options

| Flag                                                 | Description                                                                                  |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `--ui`                                               | Launch the CustomTkinter desktop GUI instead of CLI mode.                                    |
| `--cdp-url URL`                                      | Chrome CDP endpoint URL (default: `CHROME_CDP_URL` or `http://localhost:9222`).              |
| `--reasoning` / `--no-reasoning`                     | Enable or minimize Gemini thinking/reasoning during course resource classification.          |
| `--course-url URL`                                   | Explicit VNS/Moodle course URL (`/course/view.php?id=...`) instead of the active Chrome tab. |
| `--notebook-url URL`                                 | Existing NotebookLM notebook URL to append only new/un-uploaded files.                       |
| `--notebook-title TITLE`                             | Custom title for the newly created NotebookLM notebook.                                      |
| `--download-only`                                    | Download and prepare lecture files locally without uploading to NotebookLM.                  |
| `--include-optional`                                 | Automatically include `OPTIONAL` reference/formula sheets alongside `KEEP` lecture files.    |
| `--no-topic-outline`                                 | Skip generating and uploading `00_Topic_Questions_and_Outline.md`.                           |
| `--prompt-preset {roadmap,cheatsheet,selftest,none}` | Starter study prompt preset to send after NotebookLM upload finishes.                        |
| `--yes`                                              | Skip the interactive confirmation prompt after classification (unattended mode).             |

---

## Configuration (`.env`)

All settings can be edited in `.env` or managed through the GUI **Settings** tab:

| Variable                         | Default                 | Description                                                                                                                     |
| -------------------------------- | ----------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `GEMINI_API_KEY`                 | _(required)_            | Google Gemini API key from Google AI Studio (`GOOGLE_API_KEY` is also accepted as a fallback).                                  |
| `GEMINI_MODEL`                   | `gemini-3.5-flash-lite` | Gemini model ID used for classifying and deduplicating course resources (presets: `gemini-3.5-flash-lite`, `gemini-3.8-flash`). |
| `ENABLE_REASONING`               | `false`                 | Enables medium thinking level (`true`) vs minimal/low thinking (`false`) for Gemini 3+/4+ models.                               |
| `CHROME_CDP_URL`                 | `http://localhost:9222` | Chrome DevTools Protocol HTTP endpoint (`CDP_URL` is also supported as a fallback).                                             |
| `EXPORTER_DOWNLOAD_DIR`          | `./downloads`           | Local base directory where per-course lecture folders and `manifest.json` files are saved.                                      |
| `EXPORTER_UPLOAD_BATCH_SIZE`     | `10`                    | Number of source files uploaded per NotebookLM batch (`1`–`50`).                                                                |
| `EXPORTER_UPLOAD_TIMEOUT_SEC`    | `180`                   | Maximum seconds to wait for NotebookLM source ingestion per batch (`15`–`900`).                                                 |
| `EXPORTER_INCLUDE_TOPIC_OUTLINE` | `true`                  | Generates and uploads `00_Topic_Questions_and_Outline.md` from lecture section summaries.                                       |
| `EXPORTER_CONVERT_PPTX`          | `true`                  | Converts `.pptx`/`.ppt`/`.doc`/`.odp`/`.odt` to `.pdf` (LibreOffice) or `.md` fallback before upload.                           |
| `EXPORTER_DELETE_AFTER_UPLOAD`   | `false`                 | Deletes local downloaded files after a successful NotebookLM upload (keeps `manifest.json`).                                    |
| `EXPORTER_DEFAULT_PROMPT_PRESET` | `roadmap`               | Default NotebookLM starter prompt preset (`roadmap`, `cheatsheet`, `selftest`, `custom`, `none`).                               |

---

## NotebookLM UI Selector Disclaimer

Google periodically updates the NotebookLM web interface. All NotebookLM DOM selectors and multilingual (EN/UK) button patterns are isolated in [`vns_helper/notebooklm/selectors.py`](vns_helper/notebooklm/selectors.py) for easy maintenance. If Google changes a control or prompts for re-authentication, **VNS Helper** will never blindly fail or lose your downloaded files — it pauses safely in `[HOLD]` state so you can complete the step in Chrome and resume cleanly.
