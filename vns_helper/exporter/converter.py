"""Format compatibility converter for NotebookLM uploads (.pptx/.ppt/.doc -> .pdf or .md)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import posixpath
import re
import shutil
import sys
import xml.etree.ElementTree as ET
import zipfile

from vns_helper.runtime import check_cancelled, emit_log

DIRECTLY_SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".txt", ".md", ".docx"}
)
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
CONVERTIBLE_OFFICE_EXTENSIONS: frozenset[str] = frozenset(
    {".pptx", ".ppt", ".doc", ".odp", ".odt"}
)

_WINDOWS_LIBREOFFICE_CANDIDATES: tuple[Path, ...] = (
    Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
)

_SLIDE_NUM_RE = re.compile(r"ppt/slides/slide(\d+)\.xml$", re.IGNORECASE)

_XML_NS: dict[str, str] = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


def find_libreoffice_executable() -> str | None:
    """Locate LibreOffice `soffice` executable on PATH or standard Windows install locations."""
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    if sys.platform == "win32":
        for candidate in _WINDOWS_LIBREOFFICE_CANDIDATES:
            if candidate.exists():
                return str(candidate)
    return None


async def convert_via_libreoffice_pdf(
    source_path: Path,
    output_dir: Path,
    *,
    timeout_sec: float = 90.0,
) -> Path | None:
    """Convert an Office presentation/document to PDF using headless LibreOffice."""
    soffice = find_libreoffice_executable()
    if not soffice:
        return None

    check_cancelled()
    target_pdf = output_dir / f"{source_path.stem}.pdf"
    if target_pdf.exists() and target_pdf.resolve() != source_path.resolve():
        try:
            target_pdf.unlink()
        except OSError:
            pass

    try:
        proc = await asyncio.create_subprocess_exec(
            soffice,
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(output_dir),
            str(source_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            proc.kill()
            emit_log(f"[WARN] LibreOffice conversion timed out for {source_path.name}.")
            return None
    except OSError as exc:
        emit_log(f"[WARN] LibreOffice failed to start for {source_path.name}: {exc}")
        return None

    if proc.returncode == 0 and target_pdf.exists() and target_pdf.stat().st_size > 0:
        return target_pdf
    return None


def _convert_via_windows_com_sync(source_path: Path, target_pdf: Path) -> Path | None:
    """Best-effort Windows PowerPoint/Word COM PDF export (returns None if unavailable)."""
    if sys.platform != "win32":
        return None
    ext = source_path.suffix.lower()
    if ext not in {".pptx", ".ppt", ".doc"}:
        return None

    try:
        import pythoncom  # type: ignore[import-not-found]
        import win32com.client  # type: ignore[import-not-found]
    except Exception:
        return None

    pythoncom.CoInitialize()
    app = None
    doc = None
    try:
        abs_src = str(source_path.resolve())
        abs_pdf = str(target_pdf.resolve())

        if ext in {".pptx", ".ppt"}:
            app = win32com.client.Dispatch("PowerPoint.Application")
            doc = app.Presentations.Open(
                abs_src, ReadOnly=True, Untitled=False, WithWindow=False
            )
            # 32 == ppSaveAsPDF
            doc.SaveAs(abs_pdf, 32)
        else:
            app = win32com.client.Dispatch("Word.Application")
            app.Visible = False
            doc = app.Documents.Open(abs_src, ReadOnly=True)
            # 17 == wdFormatPDF
            doc.SaveAs(abs_pdf, FileFormat=17)

        if target_pdf.exists() and target_pdf.stat().st_size > 0:
            return target_pdf
        return None
    except Exception:
        return None
    finally:
        try:
            if doc is not None:
                doc.Close()
        except Exception:
            pass
        try:
            if app is not None:
                app.Quit()
        except Exception:
            pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


async def convert_via_windows_com_pdf(
    source_path: Path, output_dir: Path
) -> Path | None:
    """Async wrapper around Windows PowerPoint/Word COM PDF conversion."""
    if sys.platform != "win32":
        return None
    target_pdf = output_dir / f"{source_path.stem}.pdf"
    return await asyncio.to_thread(
        _convert_via_windows_com_sync, source_path, target_pdf
    )


def _extract_paragraphs_from_txbody(txbody: ET.Element) -> list[tuple[int, str]]:
    """Extract `(indent_level, text)` pairs from a DrawingML `<p:txBody>` or `<a:txBody>`."""
    results: list[tuple[int, str]] = []
    for p_el in txbody.findall("a:p", _XML_NS):
        ppr = p_el.find("a:pPr", _XML_NS)
        level = 0
        if ppr is not None and ppr.attrib.get("lvl"):
            try:
                level = max(0, int(ppr.attrib["lvl"]))
            except ValueError:
                level = 0
        parts: list[str] = []
        for node in p_el.iter():
            tag = node.tag.split("}")[-1]
            if tag == "t" and node.text:
                parts.append(node.text)
            elif tag == "br":
                parts.append("\n")
            elif tag == "tab":
                parts.append(" ")
        text = re.sub(r"[ \t]+", " ", "".join(parts)).strip()
        if text:
            results.append((level, text))
    return results


def _render_table_markdown(tbl_el: ET.Element) -> list[str]:
    """Render a DrawingML `<a:tbl>` element as a GitHub-Flavored Markdown table."""
    rows: list[list[str]] = []
    for tr in tbl_el.findall("a:tr", _XML_NS):
        cells: list[str] = []
        for tc in tr.findall("a:tc", _XML_NS):
            txbody = tc.find("a:txBody", _XML_NS)
            cell_lines = (
                [txt for _, txt in _extract_paragraphs_from_txbody(txbody)]
                if txbody is not None
                else []
            )
            cell_text = (
                " ".join(cell_lines).replace("|", "\\|").replace("\n", " ").strip()
            )
            cells.append(cell_text)
        if any(cells):
            rows.append(cells)

    if not rows:
        return []

    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    md_lines = [
        "| " + " | ".join(normalized[0]) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for row in normalized[1:]:
        md_lines.append("| " + " | ".join(row) + " |")
    return md_lines


def _resolve_notes_target(zf: zipfile.ZipFile, slide_member: str) -> str | None:
    """Resolve the notesSlide XML path for a given `ppt/slides/slideN.xml` member."""
    slide_name = posixpath.basename(slide_member)
    rels_member = f"ppt/slides/_rels/{slide_name}.rels"
    if rels_member not in zf.namelist():
        return None
    try:
        rels_root = ET.fromstring(zf.read(rels_member))
    except Exception:
        return None
    for rel in rels_root:
        rel_type = (rel.attrib.get("Type") or "").lower()
        target = rel.attrib.get("Target") or ""
        if rel_type.endswith("/notesslide") and target:
            resolved = posixpath.normpath(posixpath.join("ppt/slides", target))
            if resolved in zf.namelist():
                return resolved
    return None


def extract_pptx_to_markdown(source_path: Path, output_md_path: Path) -> Path | None:
    """Pure-Python `.pptx` -> `.md` extractor (slide titles, body text, tables, speaker notes).

    Requires zero third-party dependencies by reading OOXML slide & notes XML directly.
    """
    if not source_path.exists() or source_path.suffix.lower() != ".pptx":
        return None

    try:
        zf = zipfile.ZipFile(source_path, "r")
    except (zipfile.BadZipFile, OSError):
        return None

    slide_members: list[tuple[int, str]] = []
    with zf:
        for name in zf.namelist():
            match = _SLIDE_NUM_RE.match(name)
            if match:
                slide_members.append((int(match.group(1)), name))
        slide_members.sort(key=lambda pair: pair[0])

        if not slide_members:
            return None

        md_blocks: list[str] = [f"# {source_path.stem}", ""]
        extracted_any_text = False

        for slide_num, slide_member in slide_members:
            try:
                root = ET.fromstring(zf.read(slide_member))
            except Exception:
                continue

            slide_title = ""
            body_lines: list[str] = []
            table_blocks: list[list[str]] = []

            sp_tree = root.find("p:cSld/p:spTree", _XML_NS)
            if sp_tree is not None:
                for sp in sp_tree.findall(".//p:sp", _XML_NS):
                    ph = sp.find("p:nvSpPr/p:nvPr/p:ph", _XML_NS)
                    ph_type = (
                        (ph.attrib.get("type") or "").lower() if ph is not None else ""
                    )
                    if ph_type in {"sldnum", "ftr", "dt"}:
                        continue
                    txbody = sp.find("p:txBody", _XML_NS)
                    if txbody is None:
                        continue
                    paras = _extract_paragraphs_from_txbody(txbody)
                    if not paras:
                        continue

                    if ph_type in {"title", "ctrtitle"} and not slide_title:
                        slide_title = " ".join(txt for _, txt in paras).strip()
                        extracted_any_text = True
                    else:
                        for level, txt in paras:
                            indent = "  " * min(level, 4)
                            body_lines.append(f"{indent}- {txt}" if level > 0 else txt)
                            extracted_any_text = True

                for tbl in sp_tree.findall(".//a:tbl", _XML_NS):
                    md_tbl = _render_table_markdown(tbl)
                    if md_tbl:
                        table_blocks.append(md_tbl)
                        extracted_any_text = True

            # Extract speaker notes if present.
            notes_lines: list[str] = []
            notes_member = _resolve_notes_target(zf, slide_member)
            if notes_member:
                try:
                    notes_root = ET.fromstring(zf.read(notes_member))
                    for sp in notes_root.findall(".//p:sp", _XML_NS):
                        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", _XML_NS)
                        ph_type = (
                            (ph.attrib.get("type") or "").lower()
                            if ph is not None
                            else ""
                        )
                        if ph_type == "sldnum":
                            continue
                        txbody = sp.find("p:txBody", _XML_NS)
                        if txbody is None:
                            continue
                        for _, txt in _extract_paragraphs_from_txbody(txbody):
                            notes_lines.append(txt)
                            extracted_any_text = True
                except Exception:
                    pass

            heading = (
                f"## Slide {slide_num}: {slide_title}"
                if slide_title
                else f"## Slide {slide_num}"
            )
            md_blocks.append(heading)
            md_blocks.append("")
            if body_lines:
                md_blocks.extend(body_lines)
                md_blocks.append("")
            for tbl_md in table_blocks:
                md_blocks.extend(tbl_md)
                md_blocks.append("")
            if notes_lines:
                md_blocks.append("> **Speaker Notes:** " + " ".join(notes_lines))
                md_blocks.append("")

        if not extracted_any_text:
            return None

        output_md_path.write_text("\n".join(md_blocks).strip() + "\n", encoding="utf-8")
        return output_md_path


async def prepare_file_for_notebooklm(
    source_path: Path,
    *,
    convert_pptx: bool = True,
) -> tuple[Path | None, str | None, str | None]:
    """Prepare a downloaded file for NotebookLM upload.

    Returns ``(upload_path, converted_from_ext, skip_warning)``:
    - Directly supported formats (`.pdf`, `.txt`, `.md`, `.docx`) and images return
      ``(source_path, None, None)``.
    - Office slides/legacy docs (`.pptx`, `.ppt`, `.doc`, `.odp`, `.odt`) are converted
      via LibreOffice -> Windows COM -> pure-Python `.pptx` to `.md` fallback when
      ``convert_pptx=True``.
    - Unsupported formats return ``(None, None, warning_reason)`` so upload skips them cleanly.
    """
    ext = source_path.suffix.lower()
    if ext in DIRECTLY_SUPPORTED_EXTENSIONS or ext in IMAGE_EXTENSIONS:
        return source_path, None, None

    if ext in CONVERTIBLE_OFFICE_EXTENSIONS:
        if not convert_pptx:
            return (
                None,
                None,
                f"Skipped upload of {source_path.name} ({ext}): PPTX/Office conversion is disabled in Settings.",
            )

        out_dir = source_path.parent
        # 1. LibreOffice headless PDF conversion.
        pdf_path = await convert_via_libreoffice_pdf(source_path, out_dir)
        if pdf_path is not None:
            emit_log(f"[CONVERT] LibreOffice: {source_path.name} -> {pdf_path.name}")
            return pdf_path, ext, None

        # 2. Windows PowerPoint / Word COM automation (if MS Office & pywin32 installed).
        com_pdf = await convert_via_windows_com_pdf(source_path, out_dir)
        if com_pdf is not None:
            emit_log(f"[CONVERT] Office COM: {source_path.name} -> {com_pdf.name}")
            return com_pdf, ext, None

        # 3. Pure-Python `.pptx` -> `.md` fallback.
        if ext == ".pptx":
            md_target = out_dir / f"{source_path.stem}.md"
            md_path = await asyncio.to_thread(
                extract_pptx_to_markdown, source_path, md_target
            )
            if md_path is not None:
                emit_log(
                    f"[CONVERT] Extracted .pptx text/tables/notes -> {md_path.name} "
                    "(LibreOffice not found)."
                )
                return md_path, ext, None
            return (
                None,
                None,
                f"Could not extract readable text from {source_path.name} (image-only slides and LibreOffice not installed).",
            )

        return (
            None,
            None,
            f"Unsupported binary format for NotebookLM ({source_path.name}): install LibreOffice on PATH to auto-convert {ext} to PDF.",
        )

    return (
        None,
        None,
        f"Unsupported format for NotebookLM upload: {source_path.name} ({ext or 'no extension'}).",
    )
