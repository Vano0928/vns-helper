"""Unit tests for VNS Lecture Exporter (pre-filter, dedup, sanitization, outline, manifest, pptx, CLI)."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from main import parse_args
from playwright.async_api import Error as PlaywrightError
from vns_helper.ai.course_classifier import reconcile_classification_result
from vns_helper.browser.cdp import get_with_tls_fallback, is_tls_certificate_error
from vns_helper.config import SolverConfig, load_env_settings, save_env_settings
from vns_helper.exporter.converter import extract_pptx_to_markdown
from vns_helper.exporter.downloader import (
    TOPIC_OUTLINE_FILENAME,
    deduplicate_filename,
    detect_file_extension,
    download_and_prepare_selected,
    extract_resource_binary_url,
    fetch_authenticated_resource_bytes,
    generate_topic_outline_markdown,
    load_course_manifest,
    manifest_has_uploaded,
    sanitize_course_dirname,
    sanitize_windows_filename,
    save_course_manifest,
)
from vns_helper.exporter.models import (
    ClassifiedResource,
    CourseClassificationResult,
    CourseManifest,
    CourseOutline,
    CourseResource,
    CourseSection,
    ExportCandidateItem,
    ManifestEntry,
)
from vns_helper.exporter.prompts import (
    PRESET_LABELS,
    get_preset_key_from_label,
    get_preset_label,
    resolve_starter_prompt,
)
from vns_helper.exporter.scraper import (
    clean_course_title,
    detect_course_language,
    extract_mod_type,
    infer_file_hint,
    is_moodle_login_html,
    parse_moodle_folder_html,
    prefilter_resources,
)
from vns_helper.utils.text import is_vns_course_url


class TestScraperAndPrefilter(unittest.TestCase):
    def test_course_url_detection(self) -> None:
        self.assertTrue(
            is_vns_course_url("https://vns.lpnu.ua/course/view.php?id=12345")
        )
        self.assertFalse(
            is_vns_course_url("https://vns.lpnu.ua/mod/resource/view.php?id=99")
        )

    def test_mod_type_and_file_hint_detection(self) -> None:
        self.assertEqual(
            extract_mod_type("activity resource modtype_resource "),
            "resource",
        )
        self.assertEqual(
            extract_mod_type("activity assign modtype_assign"),
            "assign",
        )
        self.assertEqual(
            extract_mod_type("", "https://vns.lpnu.ua/mod/folder/view.php?id=55"),
            "folder",
        )
        self.assertEqual(
            infer_file_hint(
                title="Конспект Лекцій",
                url="https://vns.lpnu.ua/mod/resource/view.php?id=11",
                icon_src="https://vns.lpnu.ua/theme/image.php/boost/core/1700/f/pdf",
            ),
            "pdf",
        )
        self.assertEqual(
            infer_file_hint(
                title="Лекція 1",
                url="https://docs.google.com/presentation/d/abc123/edit",
                mod_type="url",
            ),
            "google_slides",
        )
        self.assertEqual(
            infer_file_hint(
                title="Таблиця символів дискретної математики",
                url="https://vns.lpnu.ua/mod/resource/view.php?id=44",
                icon_src="https://vns.lpnu.ua/theme/image.php/boost/core/1700/f/jpeg",
            ),
            "image",
        )

    def test_deterministic_prefilter_matches_real_vns_screenshots(self) -> None:
        resources = [
            # Screenshot 4 general section mixed items
            CourseResource(
                "m1",
                0,
                "Загальне",
                None,
                "Новини",
                "forum",
                "https://vns/mod/forum/view.php?id=1",
                "unknown",
            ),
            CourseResource(
                "m2",
                0,
                "Загальне",
                None,
                "Відомості про лектора",
                "page",
                "https://vns/mod/page/view.php?id=2",
                "unknown",
            ),
            CourseResource(
                "m3",
                0,
                "Загальне",
                None,
                "Конспект Лекцій",
                "resource",
                "https://vns/mod/resource/view.php?id=3",
                "pdf",
            ),
            CourseResource(
                "m4",
                0,
                "Загальне",
                None,
                "Посібник",
                "url",
                "https://example.org/textbook",
                "url",
            ),
            CourseResource(
                "m5",
                0,
                "Загальне",
                None,
                "Глосарій",
                "glossary",
                "https://vns/mod/glossary/view.php?id=5",
                "unknown",
            ),
            CourseResource(
                "m6",
                0,
                "Загальне",
                None,
                "Слайди (Google Slides)",
                "url",
                "https://docs.google.com/presentation/d/xyz987/edit",
                "google_slides",
            ),
            # Screenshot 3 lab submission assignments
            CourseResource(
                "m7",
                3,
                "Звіти до лабораторних робіт",
                None,
                "Звіти до ЛР №1",
                "assign",
                "https://vns/mod/assign/view.php?id=7",
                "unknown",
            ),
            # Screenshot 2 inline folder item
            CourseResource(
                "m8-f1",
                2,
                "Лабораторні",
                "Методичні вказівки",
                "ОП__ЛР-1-2.pdf",
                "folder",
                "https://vns/pluginfile.php/10/mod_folder/content/0/LR1.pdf",
                "pdf",
                is_folder_item=True,
            ),
            # Screenshot 1 unlabeled lecture PDF
            CourseResource(
                "m9",
                1,
                "Тема 1",
                None,
                "Системи числення, переведення чисел з однієї системи в іншу",
                "resource",
                "https://vns/mod/resource/view.php?id=9",
                "pdf",
            ),
        ]

        candidates, excluded = prefilter_resources(resources)
        cand_ids = [c.item_id for c in candidates]
        excl_ids = [e.item_id for e in excluded]

        self.assertEqual(cand_ids, ["m3", "m6", "m8-f1", "m9"])
        self.assertEqual(excl_ids, ["m1", "m2", "m4", "m5", "m7"])

    def test_moodle_folder_html_and_resource_wrapper_parsing(self) -> None:
        folder_html = """
        <div class="foldertree">
          <ul>
            <li><span class="fp-filename-icon">
              <a href="https://vns.lpnu.ua/pluginfile.php/100/mod_folder/content/0/Lec_01.pdf?forcedownload=1">
                <img src="/f/pdf" alt="PDF"/>
                <span class="fp-filename">Lec_01.pdf</span>
              </a>
            </span></li>
          </ul>
        </div>
        """
        parsed = parse_moodle_folder_html(
            folder_html, "https://vns.lpnu.ua/mod/folder/view.php?id=10"
        )
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["title"], "Lec_01.pdf")
        self.assertIn("pluginfile.php", parsed[0]["url"])

        wrapper_html = """
        <div id="region-main">
          <div class="resourceworkaround">
            Click <a href="https://vns.lpnu.ua/pluginfile.php/200/mod_resource/content/1/Slides.pdf">here</a>
          </div>
        </div>
        """
        resolved = extract_resource_binary_url(
            wrapper_html, "https://vns.lpnu.ua/mod/resource/view.php?id=20"
        )
        self.assertEqual(
            resolved,
            "https://vns.lpnu.ua/pluginfile.php/200/mod_resource/content/1/Slides.pdf",
        )

        login_html = '<form id="login" action="/login/index.php"><input name="username"/><input name="password"/></form>'
        self.assertTrue(
            is_moodle_login_html(login_html, "https://vns.lpnu.ua/login/index.php")
        )

    def test_course_title_and_language_detection(self) -> None:
        self.assertEqual(
            clean_course_title("Курс: Дискретна математика | ВНС"),
            "Дискретна математика",
        )
        lang_uk = detect_course_language(
            "Дискретна математика",
            [CourseSection(1, "Тема 1. Множини")],
            [],
        )
        lang_en = detect_course_language(
            "Operating Systems",
            [CourseSection(1, "Week 1: Processes and Threads")],
            [],
        )
        self.assertEqual(lang_uk, "uk")
        self.assertEqual(lang_en, "en")


class TestDeduplicationAndReconciliation(unittest.TestCase):
    def test_strict_format_priority_overrides_lower_format_keep(self) -> None:
        # Simulate Gemini mistakenly marking PPTX as keep and PDF as duplicate:
        # reconciler MUST enforce pdf > docx > md > txt > pptx > doc/ppt > image.
        candidates = [
            CourseResource(
                "a_pptx",
                1,
                "Тема 3",
                None,
                "Lec_03.pptx",
                "resource",
                "https://vns/1",
                "pptx",
            ),
            CourseResource(
                "b_pdf",
                1,
                "Тема 3",
                None,
                "Lec_03.pdf",
                "resource",
                "https://vns/2",
                "pdf",
            ),
            CourseResource(
                "c_doc",
                1,
                "Тема 3",
                None,
                "Lec_03.doc",
                "resource",
                "https://vns/3",
                "doc",
            ),
            CourseResource(
                "d_missing",
                2,
                "Тема 4",
                None,
                "Unclassified.pdf",
                "resource",
                "https://vns/4",
                "pdf",
            ),
        ]
        raw = CourseClassificationResult(
            items=[
                ClassifiedResource(
                    item_id="a_pptx",
                    decision="keep",
                    category="lecture_slides",
                    duplicate_group="lec-03",
                    reason="Slides",
                    section_is_lecture_topic=True,
                ),
                ClassifiedResource(
                    item_id="b_pdf",
                    decision="skip",
                    category="duplicate",
                    duplicate_group="lec-03",
                    duplicate_of="a_pptx",
                    reason="Duplicate",
                ),
                ClassifiedResource(
                    item_id="c_doc",
                    decision="skip",
                    category="duplicate",
                    duplicate_group="lec-03",
                    duplicate_of="a_pptx",
                    reason="Duplicate",
                ),
                # Hallucinated ID must be ignored
                ClassifiedResource(
                    item_id="hallucinated_999",
                    decision="keep",
                    category="lecture_slides",
                    reason="Ghost",
                ),
            ],
            lecture_topic_sections=[1],
        )

        review_items, topic_sections = reconcile_classification_result(
            candidates,
            raw,
            detected_language="en",
            valid_section_indices=[1, 2],
        )

        by_id = {item.resource.item_id: item for item in review_items}
        self.assertEqual(len(review_items), 4)
        # PDF wins!
        self.assertEqual(by_id["b_pdf"].classification.decision, "keep")
        self.assertTrue(by_id["b_pdf"].selected)
        self.assertIsNone(by_id["b_pdf"].classification.duplicate_of)
        # PPTX & DOC become duplicates of PDF
        self.assertEqual(by_id["a_pptx"].classification.decision, "skip")
        self.assertEqual(by_id["a_pptx"].classification.category, "duplicate")
        self.assertEqual(by_id["a_pptx"].classification.duplicate_of, "b_pdf")
        self.assertEqual(by_id["a_pptx"].duplicate_of_title, "Lec_03.pdf")
        self.assertFalse(by_id["a_pptx"].selected)
        self.assertEqual(by_id["c_doc"].classification.duplicate_of, "b_pdf")
        # Missing item defaults to optional (unchecked)
        self.assertEqual(by_id["d_missing"].classification.decision, "optional")
        self.assertFalse(by_id["d_missing"].selected)
        self.assertIn(1, topic_sections)


class TestSanitizationOutlineAndManifest(unittest.TestCase):
    def test_windows_filename_and_dirname_sanitization(self) -> None:
        self.assertEqual(
            sanitize_course_dirname('  Основи: програмування? / "Частина 1"...  '),
            "Основи програмування Частина 1",
        )
        self.assertEqual(sanitize_course_dirname("CON"), "_CON")
        self.assertEqual(
            sanitize_windows_filename('01_Системи: числення / "Тест".pdf', ".pdf"),
            "01_Системи_числення_Тест.pdf",
        )
        long_name = sanitize_windows_filename(
            "02_" + "А" * 150, ".pdf", max_stem_length=80
        )
        self.assertTrue(long_name.endswith(".pdf"))
        self.assertLessEqual(len(Path(long_name).stem), 80)

        used: set[str] = set()
        f1 = deduplicate_filename("01_Lecture.pdf", used)
        f2 = deduplicate_filename("01_lecture.pdf", used)
        f3 = deduplicate_filename("01_Lecture.pdf", used)
        self.assertEqual(
            (f1, f2, f3), ("01_Lecture.pdf", "01_lecture_2.pdf", "01_Lecture_3.pdf")
        )

    def test_extension_detection(self) -> None:
        self.assertEqual(
            detect_file_extension(
                content_disposition="attachment; filename*=UTF-8''%D0%9B%D0%B5%D0%BA%D1%86%D1%96%D1%8F.pdf",
                final_url="https://vns/mod/resource/view.php?id=1",
            ),
            ".pdf",
        )
        self.assertEqual(
            detect_file_extension(
                content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ),
            ".pptx",
        )
        self.assertEqual(detect_file_extension(data=b"%PDF-1.7\n..."), ".pdf")

    def test_topic_outline_md_generation_and_manifest_incremental_skipping(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            course_dir = Path(tmp) / "course"
            outline = CourseOutline(
                course_title="Основи програмування",
                course_url="https://vns.lpnu.ua/course/view.php?id=777",
                detected_language="uk",
                sections=[
                    CourseSection(0, "Загальне", "Новини та оголошення курсу"),
                    CourseSection(
                        1,
                        "Тема 1. Системи числення",
                        "Основні питання теми, які потрібно знати:\n1. Позиційні системи\n2. Переведення чисел",
                    ),
                    CourseSection(2, "Тема 2. Порожня", ""),
                ],
            )
            generated = generate_topic_outline_markdown(outline, {1, 2}, course_dir)
            self.assertIsNotNone(generated)
            assert generated is not None
            md_path, sha = generated
            self.assertEqual(md_path.name, TOPIC_OUTLINE_FILENAME)
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("Тема 1. Системи числення", md_text)
            self.assertIn("1. Позиційні системи", md_text)
            self.assertNotIn("Загальне", md_text)
            self.assertNotIn("Тема 2. Порожня", md_text)
            self.assertEqual(len(sha), 64)

            nb_url = "https://notebooklm.google.com/notebook/abc-123"
            manifest = CourseManifest(
                course_url=outline.course_url,
                course_title=outline.course_title,
                notebook_url=nb_url,
                entries=[
                    ManifestEntry(
                        item_id="m1",
                        title="Lecture 1",
                        url="https://vns/mod/resource/view.php?id=1",
                        local_filename="01_Lecture_1.pdf",
                        upload_filename="01_Lecture_1.pdf",
                        sha256="deadbeef" * 8,
                        uploaded=True,
                        uploaded_at="2026-12-11T12:00:00+00:00",
                    )
                ],
            )
            save_course_manifest(course_dir, manifest)
            loaded = load_course_manifest(course_dir)
            self.assertIsNotNone(loaded)
            # Matches by URL or SHA-256 on same notebook
            self.assertTrue(
                manifest_has_uploaded(
                    loaded, nb_url + "/", url="https://vns/mod/resource/view.php?id=1"
                )
            )
            self.assertTrue(
                manifest_has_uploaded(loaded, nb_url, sha256="deadbeef" * 8)
            )
            # Does NOT skip for a different notebook or brand-new notebook (None)
            self.assertFalse(
                manifest_has_uploaded(
                    loaded,
                    "https://notebooklm.google.com/notebook/other",
                    sha256="deadbeef" * 8,
                )
            )
            self.assertFalse(
                manifest_has_uploaded(
                    loaded, None, url="https://vns/mod/resource/view.php?id=1"
                )
            )

    def test_pptx_to_markdown_pure_python_fallback(self) -> None:
        slide1_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
               xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
          <p:cSld><p:spTree>
            <p:sp>
              <p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>
              <p:txBody><a:p><a:r><a:t>Системи числення</a:t></a:r></a:p></p:txBody>
            </p:sp>
            <p:sp>
              <p:nvSpPr><p:nvPr/></p:nvSpPr>
              <p:txBody>
                <a:p><a:r><a:t>Двійкова та шістнадцяткова системи</a:t></a:r></a:p>
              </p:txBody>
            </p:sp>
            <a:tbl>
              <a:tr><a:tc><a:txBody><a:p><a:r><a:t>Dec</a:t></a:r></a:p></a:txBody></a:tc>
                    <a:tc><a:txBody><a:p><a:r><a:t>Bin</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
              <a:tr><a:tc><a:txBody><a:p><a:r><a:t>10</a:t></a:r></a:p></a:txBody></a:tc>
                    <a:tc><a:txBody><a:p><a:r><a:t>1010</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
            </a:tbl>
          </p:spTree></p:cSld>
        </p:sld>
        """
        rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
          <Relationship Id="rId1"
            Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
            Target="../notesSlides/notesSlide1.xml"/>
        </Relationships>
        """
        notes_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
                 xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
          <p:cSld><p:spTree>
            <p:sp><p:nvSpPr><p:nvPr/></p:nvSpPr>
              <p:txBody><a:p><a:r><a:t>Важливо для іспиту</a:t></a:r></a:p></p:txBody>
            </p:sp>
          </p:spTree></p:cSld>
        </p:notes>
        """
        with tempfile.TemporaryDirectory() as tmp:
            pptx_path = Path(tmp) / "01_NumSys.pptx"
            md_path = Path(tmp) / "01_NumSys.md"
            with zipfile.ZipFile(pptx_path, "w") as zf:
                zf.writestr("ppt/slides/slide1.xml", slide1_xml)
                zf.writestr("ppt/slides/_rels/slide1.xml.rels", rels_xml)
                zf.writestr("ppt/notesSlides/notesSlide1.xml", notes_xml)

            out = extract_pptx_to_markdown(pptx_path, md_path)
            self.assertEqual(out, md_path)
            text = md_path.read_text(encoding="utf-8")
            self.assertIn("## Slide 1: Системи числення", text)
            self.assertIn("Двійкова та шістнадцяткова системи", text)
            self.assertIn("| Dec | Bin |", text)
            self.assertIn("| 10 | 1010 |", text)
            self.assertIn("Важливо для іспиту", text)


class TestConfigPromptsAndCLI(unittest.TestCase):
    def test_env_roundtrip_preserves_exporter_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            example_file = Path(tmp) / ".env.example"
            example_file.write_text("# comment\nGEMINI_API_KEY=\n", encoding="utf-8")

            cfg = SolverConfig(
                api_key="test-key",
                model_name="gemini-3.8-flash",
                enable_reasoning=True,
                exporter_download_dir="./my_lectures",
                exporter_upload_batch_size=8,
                exporter_upload_timeout_sec=240,
                exporter_include_topic_outline=False,
                exporter_convert_pptx=True,
                exporter_delete_after_upload=True,
                exporter_default_prompt_preset="cheatsheet",
            )
            save_env_settings(cfg, env_file, example_file)
            loaded = load_env_settings(env_file, example_file)

            self.assertEqual(loaded.api_key, "test-key")
            self.assertEqual(loaded.model_name, "gemini-3.8-flash")
            self.assertEqual(loaded.exporter_download_dir, "./my_lectures")
            self.assertEqual(loaded.exporter_upload_batch_size, 8)
            self.assertEqual(loaded.exporter_upload_timeout_sec, 240)
            self.assertFalse(loaded.exporter_include_topic_outline)
            self.assertTrue(loaded.exporter_convert_pptx)
            self.assertTrue(loaded.exporter_delete_after_upload)
            self.assertEqual(loaded.exporter_default_prompt_preset, "cheatsheet")

    def test_prompt_presets_bilingual(self) -> None:
        uk_roadmap = resolve_starter_prompt("roadmap", language="uk")
        en_roadmap = resolve_starter_prompt("roadmap", language="en")
        self.assertIsNotNone(uk_roadmap)
        self.assertIsNotNone(en_roadmap)
        assert uk_roadmap and en_roadmap
        self.assertIn("00_Topic_Questions_and_Outline.md", uk_roadmap)
        self.assertIn("00_Topic_Questions_and_Outline.md", en_roadmap)
        self.assertIsNone(resolve_starter_prompt("none", language="uk"))
        self.assertEqual(resolve_starter_prompt("custom", custom_text="  Hi  "), "Hi")

    def test_prompt_preset_labels_are_ukrainian_and_roundtrip(self) -> None:
        expected = {
            "roadmap": "План підготовки до іспиту",
            "cheatsheet": "Конспект-шпаргалка",
            "selftest": "Тест для самоперевірки",
            "custom": "Власний промпт",
            "none": "Без промпту (лише завантаження)",
        }
        self.assertEqual(len(PRESET_LABELS), len(expected))
        for key, label in expected.items():
            self.assertEqual(get_preset_label(key), label)
            self.assertEqual(get_preset_key_from_label(label), key)
            self.assertEqual(get_preset_key_from_label(key), key)

    def test_cli_flags_exporter_and_ui_modes(self) -> None:
        ui_args = parse_args(["--ui", "--no-reasoning"])
        self.assertTrue(ui_args.ui)
        self.assertFalse(ui_args.enable_reasoning)

        exp_args = parse_args(
            [
                "--course-url",
                "https://vns.lpnu.ua/course/view.php?id=5",
                "--notebook-url",
                "https://notebooklm.google.com/notebook/123",
                "--notebook-title",
                "Discrete Math",
                "--download-only",
                "--include-optional",
                "--no-topic-outline",
                "--prompt-preset",
                "selftest",
                "--yes",
            ]
        )
        self.assertFalse(exp_args.ui)
        self.assertEqual(
            exp_args.course_url, "https://vns.lpnu.ua/course/view.php?id=5"
        )
        self.assertEqual(
            exp_args.notebook_url, "https://notebooklm.google.com/notebook/123"
        )
        self.assertEqual(exp_args.notebook_title, "Discrete Math")
        self.assertTrue(exp_args.download_only)
        self.assertTrue(exp_args.include_optional)
        self.assertTrue(exp_args.no_topic_outline)
        self.assertEqual(exp_args.prompt_preset, "selftest")
        self.assertTrue(exp_args.yes)

        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            parse_args(["--help"])
        self.assertEqual(ctx.exception.code, 0)


class TestGuiLifecycle(unittest.TestCase):
    def test_launch_gui_handles_keyboard_interrupt_and_restores_sigint(self) -> None:
        import signal
        from unittest import mock

        from vns_helper.ui import app as app_module

        prev_handler = signal.getsignal(signal.SIGINT)
        fake_app = mock.MagicMock()
        fake_app.mainloop.side_effect = KeyboardInterrupt()

        with mock.patch.object(app_module, "VNSHelperApp", return_value=fake_app):
            app_module.launch_gui()

        fake_app._on_close.assert_called_once()
        self.assertIs(signal.getsignal(signal.SIGINT), prev_handler)

    def test_launch_gui_sigint_handler_requests_close(self) -> None:
        import signal
        from unittest import mock

        from vns_helper.ui import app as app_module

        prev_handler = signal.getsignal(signal.SIGINT)
        fake_app = mock.MagicMock()

        def _simulate_mainloop() -> None:
            handler = signal.getsignal(signal.SIGINT)
            assert callable(handler)
            handler(signal.SIGINT, None)

        fake_app.mainloop.side_effect = _simulate_mainloop

        with mock.patch.object(app_module, "VNSHelperApp", return_value=fake_app):
            app_module.launch_gui()

        fake_app.request_close.assert_called_once()
        self.assertIs(signal.getsignal(signal.SIGINT), prev_handler)


class TestTlsFallbackDownloads(unittest.IsolatedAsyncioTestCase):
    def test_is_tls_certificate_error_detection(self) -> None:
        self.assertTrue(
            is_tls_certificate_error(
                PlaywrightError(
                    "APIRequestContext.get: unable to verify the first certificate; "
                    "if the root CA is installed locally, try running Node.js with --use-system-ca"
                )
            )
        )
        self.assertTrue(
            is_tls_certificate_error(
                PlaywrightError("APIRequestContext.get: self-signed certificate in chain")
            )
        )
        self.assertTrue(
            is_tls_certificate_error(
                PlaywrightError("APIRequestContext.get: unable to get local issuer certificate")
            )
        )
        self.assertFalse(
            is_tls_certificate_error(PlaywrightError("Timeout 45000ms exceeded"))
        )
        self.assertFalse(
            is_tls_certificate_error(PlaywrightError("read ECONNRESET"))
        )

    async def test_tls_fallback_caches_host_and_keeps_other_hosts_strict(self) -> None:
        calls: list[tuple[str, bool]] = []

        class _FakeResponse:
            def __init__(self, url: str, payload: bytes, content_type: str = "application/pdf") -> None:
                self.url = url
                self.status = 200
                self.headers = {"content-type": content_type}
                self._payload = payload

            async def body(self) -> bytes:
                return self._payload

        class _FakeRequestContext:
            async def get(
                self,
                url: str,
                *,
                max_redirects: int = 10,
                timeout: int = 45_000,
                ignore_https_errors: bool | None = None,
            ) -> _FakeResponse:
                ignored = bool(ignore_https_errors)
                calls.append((url, ignored))
                if "vns.lpnu.ua" in url and not ignored:
                    raise PlaywrightError(
                        "APIRequestContext.get: unable to verify the first certificate; "
                        "if the root CA is installed locally, try running Node.js with --use-system-ca"
                    )
                return _FakeResponse(url, b"%PDF-1.7\nlecture-bytes")

        req_ctx = _FakeRequestContext()
        insecure_hosts: set[str] = set()

        # First call to vns.lpnu.ua fails TLS check and immediately retries with ignore_https_errors=True.
        data1, _, _ = await fetch_authenticated_resource_bytes(
            req_ctx,  # type: ignore[arg-type]
            "https://vns.lpnu.ua/mod/resource/view.php?id=1039468",
            insecure_hosts=insecure_hosts,
        )
        self.assertEqual(data1, b"%PDF-1.7\nlecture-bytes")
        self.assertIn("vns.lpnu.ua", insecure_hosts)

        # Second call to vns.lpnu.ua immediately uses ignore_https_errors=True (no failed attempt).
        data2, _, _ = await fetch_authenticated_resource_bytes(
            req_ctx,  # type: ignore[arg-type]
            "https://vns.lpnu.ua/mod/resource/view.php?id=1042854",
            insecure_hosts=insecure_hosts,
        )
        self.assertEqual(data2, b"%PDF-1.7\nlecture-bytes")

        # Call to a different host stays verified (ignore_https_errors not set).
        resp_other = await get_with_tls_fallback(
            req_ctx,  # type: ignore[arg-type]
            "https://docs.google.com/presentation/d/abc123/export/pdf",
            insecure_hosts=insecure_hosts,
        )
        self.assertEqual(await resp_other.body(), b"%PDF-1.7\nlecture-bytes")

        self.assertEqual(
            calls,
            [
                ("https://vns.lpnu.ua/mod/resource/view.php?id=1039468", False),
                ("https://vns.lpnu.ua/mod/resource/view.php?id=1039468", True),
                ("https://vns.lpnu.ua/mod/resource/view.php?id=1042854", True),
                ("https://docs.google.com/presentation/d/abc123/export/pdf", False),
            ],
        )

    async def test_download_and_prepare_selected_recovers_from_tls_cert_error(self) -> None:
        class _FakeResponse:
            def __init__(self, url: str, payload: bytes) -> None:
                self.url = url
                self.status = 200
                self.headers = {"content-type": "application/pdf"}
                self._payload = payload

            async def body(self) -> bytes:
                return self._payload

        class _FakeRequestContext:
            async def get(
                self,
                url: str,
                *,
                max_redirects: int = 10,
                timeout: int = 45_000,
                ignore_https_errors: bool | None = None,
            ) -> _FakeResponse:
                if not ignore_https_errors:
                    raise PlaywrightError(
                        "APIRequestContext.get: unable to verify the first certificate; "
                        "if the root CA is installed locally, try running Node.js with --use-system-ca"
                    )
                return _FakeResponse(url, f"%PDF-1.7\n{url}".encode("utf-8"))

        outline = CourseOutline(
            course_title="Дискретна математика",
            course_url="https://vns.lpnu.ua/course/view.php?id=100",
            detected_language="uk",
        )
        selected = [
            ExportCandidateItem(
                resource=CourseResource(
                    item_id="m1",
                    section_index=1,
                    section_title="Тема 1",
                    parent_folder=None,
                    title="Лекція 2",
                    mod_type="resource",
                    url="https://vns.lpnu.ua/mod/resource/view.php?id=1039468",
                    file_hint="pdf",
                ),
                classification=ClassifiedResource(
                    item_id="m1",
                    decision="keep",
                    category="lecture_notes",
                    reason="Lecture",
                ),
                selected=True,
            ),
            ExportCandidateItem(
                resource=CourseResource(
                    item_id="m2",
                    section_index=2,
                    section_title="Тема 2",
                    parent_folder=None,
                    title="Лекція 3",
                    mod_type="resource",
                    url="https://vns.lpnu.ua/mod/resource/view.php?id=1042854",
                    file_hint="pdf",
                ),
                classification=ClassifiedResource(
                    item_id="m2",
                    decision="keep",
                    category="lecture_notes",
                    reason="Lecture",
                ),
                selected=True,
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            course_dir = Path(tmp) / "course"
            downloaded, dup_cnt, already_cnt, failed, skipped = (
                await download_and_prepare_selected(
                    _FakeRequestContext(),  # type: ignore[arg-type]
                    outline=outline,
                    selected_items=selected,
                    course_dir=course_dir,
                    manifest=None,
                    target_notebook_url=None,
                    max_concurrency=2,
                )
            )
            self.assertEqual(len(downloaded), 2)
            self.assertEqual(dup_cnt, 0)
            self.assertEqual(already_cnt, 0)
            self.assertEqual(failed, [])
            self.assertEqual(skipped, [])
            for item in downloaded:
                self.assertTrue(item.local_path.exists())
                self.assertEqual(item.ext, ".pdf")


class TestNotebookLMUploaderReadiness(unittest.IsolatedAsyncioTestCase):
    async def test_batch_one_waits_for_delayed_auto_opened_dialog_without_hold(
        self,
    ) -> None:
        from contextlib import asynccontextmanager
        from unittest import mock

        from vns_helper.notebooklm import uploader as uploader_mod

        uploaded_batches: list[list[str]] = []
        hold_reasons: list[str] = []
        rename_calls: list[str] = []

        class _FakeFileChooser:
            async def set_files(self, paths: list[str]) -> None:
                uploaded_batches.append(list(paths))

        class _FakeLocator:
            def __init__(
                self,
                *,
                visible: bool = False,
                count: int = 0,
                on_click=None,
                children: dict[str, "_FakeLocator"] | None = None,
            ) -> None:
                self._visible = visible
                self._count = count if count else (1 if visible else 0)
                self._on_click = on_click
                self._children = children or {}

            async def count(self) -> int:
                return self._count

            def nth(self, _idx: int) -> "_FakeLocator":
                return self

            async def is_visible(self) -> bool:
                return self._visible

            async def click(self, timeout: int = 5_000) -> None:
                if self._on_click is not None:
                    self._on_click()

            def locator(self, selector: str) -> "_FakeLocator":
                return self._children.get(selector, _FakeLocator())

            def get_by_role(self, *_args, **_kwargs) -> "_FakeLocator":
                return _FakeLocator()

            def get_by_text(self, *_args, **_kwargs) -> "_FakeLocator":
                return _FakeLocator()

        class _FakePage:
            def __init__(self) -> None:
                self.url = "https://notebooklm.google.com/"
                self.polls_after_create = 0
                self.dialog_open = False
                self.upload_ready = False

            async def goto(self, url: str, **_kwargs) -> None:
                self.url = url

            def _click_create(self) -> None:
                # Angular switches URL immediately, before modal/toolbar finish mounting.
                self.url = "https://notebooklm.google.com/notebook/nb-123"
                self.polls_after_create = 0
                self.dialog_open = False
                self.upload_ready = False

            def _click_add_sources(self) -> None:
                self.dialog_open = True
                self.upload_ready = True

            def _click_upload(self) -> None:
                # Uploading a batch closes the dialog (just like NotebookLM does).
                self.dialog_open = False
                self.upload_ready = False

            def _advance_hydration(self) -> None:
                if "/notebook/" in self.url and not uploaded_batches:
                    self.polls_after_create += 1
                    # Simulate Angular SPA taking 3 polls before auto-opening Add Sources dialog.
                    if self.polls_after_create >= 3:
                        self.dialog_open = True
                        self.upload_ready = True

            def locator(self, selector: str) -> _FakeLocator:
                if selector == "button.create-new-button" and "/notebook/" not in self.url:
                    return _FakeLocator(visible=True, on_click=self._click_create)

                self._advance_hydration()

                if "mat-dialog-container" in selector:
                    if self.dialog_open:
                        upload_btn = _FakeLocator(
                            visible=self.upload_ready,
                            on_click=self._click_upload,
                        )
                        return _FakeLocator(
                            visible=True,
                            children={"button.upload-button": upload_btn},
                        )
                    return _FakeLocator(visible=False)

                if selector == "button.upload-button":
                    return _FakeLocator(
                        visible=self.upload_ready,
                        on_click=self._click_upload,
                    )

                if selector == "button.add-source-button":
                    # Add sources button appears once notebook is past initial mount.
                    return _FakeLocator(
                        visible=("/notebook/" in self.url and self.polls_after_create >= 3),
                        on_click=self._click_add_sources,
                    )

                return _FakeLocator()

            def get_by_role(self, *_args, **_kwargs) -> _FakeLocator:
                return _FakeLocator()

            def get_by_text(self, *_args, **_kwargs) -> _FakeLocator:
                return _FakeLocator()

            @asynccontextmanager
            async def expect_file_chooser(self, timeout: int = 8_000):
                class _Info:
                    @property
                    async def value(self) -> _FakeFileChooser:
                        return _FakeFileChooser()

                yield _Info()

        class _FakeContext:
            def __init__(self, page: _FakePage) -> None:
                self._page = page

            async def new_page(self) -> _FakePage:
                return self._page

        class _FakeBrowser:
            def __init__(self, page: _FakePage) -> None:
                self.contexts = [_FakeContext(page)]

        fake_page = _FakePage()
        fake_browser = _FakeBrowser(fake_page)

        async def _fast_sleep(_seconds: float) -> None:
            return None

        async def _fake_hold(reason: str) -> None:
            hold_reasons.append(reason)

        async def _fake_rename(_page, title: str) -> bool:
            rename_calls.append(title)
            return True

        async def _fake_settle(_page, *, timeout_sec: int = 180) -> list[str]:
            return []

        with tempfile.TemporaryDirectory() as tmp:
            course_dir = Path(tmp)
            files = []
            for idx in range(1, 13):
                p = course_dir / f"{idx:02d}_lecture.pdf"
                p.write_bytes(b"%PDF-1.7\n")
                files.append(p)

            with (
                mock.patch.object(uploader_mod, "cancellable_sleep", _fast_sleep),
                mock.patch.object(uploader_mod, "_rename_notebook_title", _fake_rename),
                mock.patch.object(uploader_mod, "_wait_for_ingestion_settle", _fake_settle),
            ):
                nb_url, count, warnings, prompt_sent = (
                    await uploader_mod.upload_sources_to_notebooklm(
                        fake_browser,  # type: ignore[arg-type]
                        upload_files=files,
                        course_dir=course_dir,
                        notebook_title="Дискретна математика",
                        batch_size=10,
                        on_hold=_fake_hold,
                    )
                )

        self.assertEqual(nb_url, "https://notebooklm.google.com/notebook/nb-123")
        self.assertEqual(count, 12)
        self.assertEqual(warnings, [])
        self.assertFalse(prompt_sent)
        self.assertEqual(hold_reasons, [])
        self.assertEqual([len(b) for b in uploaded_batches], [10, 2])
        # Pre-upload rename should be skipped while the auto-opened Add Sources dialog is open;
        # post-upload rename runs once after uploads finish.
        self.assertEqual(rename_calls, ["Дискретна математика"])

    async def test_two_step_empty_state_upload_button_opens_modal_then_triggers_picker(
        self,
    ) -> None:
        from contextlib import asynccontextmanager
        from unittest import mock

        from vns_helper.notebooklm import uploader as uploader_mod

        attached: list[list[str]] = []

        class _FakeFileChooser:
            async def set_files(self, paths: list[str]) -> None:
                attached.append(list(paths))

        class _FakeLocator:
            def __init__(
                self,
                *,
                visible: bool = False,
                on_click=None,
                children: dict[str, "_FakeLocator"] | None = None,
            ) -> None:
                self._visible = visible
                self._on_click = on_click
                self._children = children or {}

            async def count(self) -> int:
                return 1 if self._visible else 0

            def nth(self, _idx: int) -> "_FakeLocator":
                return self

            async def is_visible(self) -> bool:
                return self._visible

            async def click(self, timeout: int = 5_000) -> None:
                if self._on_click is not None:
                    self._on_click()

            def locator(self, selector: str) -> "_FakeLocator":
                return self._children.get(selector, _FakeLocator())

            def get_by_role(self, *_args, **_kwargs) -> "_FakeLocator":
                return _FakeLocator()

            def get_by_text(self, *_args, **_kwargs) -> "_FakeLocator":
                return _FakeLocator()

        class _TwoStepPage:
            def __init__(self) -> None:
                self.dialog_open = False
                self.chooser_opened = False

            def _click_outer_upload(self) -> None:
                # Clicking outer empty-state button opens the modal instead of OS file picker.
                self.dialog_open = True

            def _click_dialog_upload(self) -> None:
                self.chooser_opened = True

            def locator(self, selector: str) -> _FakeLocator:
                if "mat-dialog-container" in selector:
                    if self.dialog_open:
                        inner_btn = _FakeLocator(
                            visible=True,
                            on_click=self._click_dialog_upload,
                        )
                        return _FakeLocator(
                            visible=True,
                            children={"button.upload-button": inner_btn},
                        )
                    return _FakeLocator(visible=False)

                if selector == "button.upload-button" and not self.dialog_open:
                    return _FakeLocator(
                        visible=True,
                        on_click=self._click_outer_upload,
                    )

                return _FakeLocator()

            def get_by_role(self, *_args, **_kwargs) -> _FakeLocator:
                return _FakeLocator()

            def get_by_text(self, *_args, **_kwargs) -> _FakeLocator:
                return _FakeLocator()

            @asynccontextmanager
            async def expect_file_chooser(self, timeout: int = 8_000):
                page_ref = self
                page_ref.chooser_opened = False

                class _Info:
                    @property
                    async def value(self) -> _FakeFileChooser:
                        if not page_ref.chooser_opened:
                            raise PlaywrightError("Timeout 8000ms exceeded waiting for event 'filechooser'")
                        return _FakeFileChooser()

                yield _Info()

        async def _fast_sleep(_seconds: float) -> None:
            return None

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "01_lecture.pdf"
            p.write_bytes(b"%PDF-1.7\n")
            with mock.patch.object(uploader_mod, "cancellable_sleep", _fast_sleep):
                ok = await uploader_mod._trigger_file_upload(
                    _TwoStepPage(),  # type: ignore[arg-type]
                    [p],
                )

        self.assertTrue(ok)
        self.assertEqual(len(attached), 1)
        self.assertEqual(len(attached[0]), 1)

    def test_log_panel_preserves_newlines_on_prefixed_lines(self) -> None:
        from vns_helper.ui.components.log_panel import LiveLogPanel

        inserted: list[tuple[str, str]] = []

        class _FakeTextbox:
            def insert(self, _index: str, text: str, tag: str = "") -> None:
                inserted.append((text, tag))

        panel = object.__new__(LiveLogPanel)
        panel.textbox = _FakeTextbox()  # type: ignore[assignment]

        panel._insert_highlighted_line("info", "[UPLOAD] Uploading batch 1/2\n")
        panel._insert_highlighted_line("hold", "[HOLD] Could not trigger\n")

        rendered = "".join(text for text, _ in inserted)
        self.assertEqual(
            rendered,
            "[UPLOAD] Uploading batch 1/2\n[HOLD] Could not trigger\n",
        )

    async def test_ukrainian_studio_video_overview_and_chat_chips_never_match_upload_trigger(
        self,
    ) -> None:
        from vns_helper.notebooklm import uploader as uploader_mod

        class _TextButtonLocator:
            def __init__(self, label: str, visible: bool = True) -> None:
                self.label = label
                self._visible = visible

            async def count(self) -> int:
                return 1 if self._visible else 0

            def nth(self, _idx: int) -> "_TextButtonLocator":
                return self

            async def is_visible(self) -> bool:
                return self._visible

        class _EmptyLocator:
            async def count(self) -> int:
                return 0

            def nth(self, _idx: int) -> "_EmptyLocator":
                return self

            async def is_visible(self) -> bool:
                return False

        class _UkStudioPage:
            buttons = (
                "Аудіопереказ",
                "Презентація",
                "Відеоогляд",
                "Ментальна карта",
                "Звіти",
                "Флешкартки",
                "Тест",
                "Інфографіка",
                "Комікси",
                "Я хочу завантажити власні матеріали",
                "Створити відеоогляд",
            )

            def locator(self, _selector: str) -> _EmptyLocator:
                return _EmptyLocator()

            def get_by_role(self, _role: str, *, name: str = "", exact: bool = False):
                needle = name.lower()
                for label in self.buttons:
                    if (label.lower() == needle) if exact else (needle in label.lower()):
                        return _TextButtonLocator(label)
                return _EmptyLocator()

            def get_by_text(self, text: str, *, exact: bool = False):
                return self.get_by_role("text", name=text, exact=exact)

        trigger, in_dialog = await uploader_mod._find_upload_trigger(
            _UkStudioPage()  # type: ignore[arg-type]
        )
        self.assertIsNone(trigger)
        self.assertFalse(in_dialog)

    async def test_ukrainian_gemini_notebook_dodaty_faily_and_creating_url_handling(
        self,
    ) -> None:
        from vns_helper.notebooklm import uploader as uploader_mod

        # Transient `/notebook/creating` must NOT be treated as a ready notebook URL.
        self.assertFalse(
            uploader_mod.is_ready_notebook_url(
                "https://notebooklm.google.com/notebook/creating"
            )
        )
        self.assertFalse(
            uploader_mod.is_ready_notebook_url(
                "https://notebook.google.com/notebook/new"
            )
        )
        self.assertTrue(
            uploader_mod.is_ready_notebook_url(
                "https://notebook.google.com/notebook/a4439e09-3cc9-41be-a39e-fa4139ab31d7?addSource=true"
            )
        )
        self.assertEqual(
            uploader_mod.canonicalize_notebook_url(
                "https://notebook.google.com/notebook/a4439e09-3cc9-41be-a39e-fa4139ab31d7?addSource=true"
            ),
            "https://notebook.google.com/notebook/a4439e09-3cc9-41be-a39e-fa4139ab31d7",
        )
        self.assertTrue(
            uploader_mod.is_notebooklm_host(
                "https://notebook.google.com/notebook/a4439e09-3cc9-41be-a39e-fa4139ab31d7"
            )
        )
        self.assertTrue(
            uploader_mod.is_notebooklm_host("https://notebooklm.google.com/")
        )

        class _MatchedButton:
            def __init__(self, label: str) -> None:
                self.label = label

            async def count(self) -> int:
                return 1

            def nth(self, _idx: int) -> "_MatchedButton":
                return self

            async def is_visible(self) -> bool:
                return True

        class _EmptyLoc:
            async def count(self) -> int:
                return 0

            def nth(self, _idx: int) -> "_EmptyLoc":
                return self

            async def is_visible(self) -> bool:
                return False

        class _UkModalDialog:
            buttons = (
                "Додати файли",
                "Вебсайти",
                "Play Книги",
                "Диск",
                "Підручники",
                "Скопійований текст",
            )

            async def count(self) -> int:
                return 1

            def nth(self, _idx: int) -> "_UkModalDialog":
                return self

            async def is_visible(self) -> bool:
                return True

            def locator(self, _selector: str) -> _EmptyLoc:
                return _EmptyLoc()

            def get_by_role(self, role: str, *, name: str = "", exact: bool = False):
                if role != "button":
                    return _EmptyLoc()
                needle = name.lower()
                for label in self.buttons:
                    if (label.lower() == needle) if exact else (needle in label.lower()):
                        return _MatchedButton(label)
                return _EmptyLoc()

            def get_by_text(self, _text: str, *, exact: bool = False) -> _EmptyLoc:
                return _EmptyLoc()

        class _UkGeminiNotebookPage:
            def locator(self, selector: str):
                if "mat-dialog-container" in selector:
                    return _UkModalDialog()
                return _EmptyLoc()

            def get_by_role(self, *_args, **_kwargs) -> _EmptyLoc:
                return _EmptyLoc()

            def get_by_text(self, *_args, **_kwargs) -> _EmptyLoc:
                return _EmptyLoc()

        trigger, in_dialog = await uploader_mod._find_upload_trigger(
            _UkGeminiNotebookPage()  # type: ignore[arg-type]
        )
        self.assertIsNotNone(trigger)
        self.assertTrue(in_dialog)
        self.assertEqual(getattr(trigger, "label", None), "Додати файли")


class TestTouchpadAndMouseScrollRouting(unittest.TestCase):
    def test_decode_touchpad_delta_and_compute_scroll_pixels(self) -> None:
        from vns_helper.ui.components.scrolling import (
            compute_scroll_pixels,
            decode_touchpad_delta,
        )

        # Packed (dx=0, dy=-24) -> scroll down 24px at 100% DPI
        packed_down = (0 << 16) | (-24 & 0xFFFF)
        self.assertEqual(decode_touchpad_delta(packed_down), (0, -24))
        self.assertEqual(
            compute_scroll_pixels(packed_down, is_touchpad=True, dpi_scale=1.0),
            24,
        )

        # Packed (dx=-5, dy=15) -> scroll up 15px at 100% DPI
        packed_up = ((-5 & 0xFFFF) << 16) | (15 & 0xFFFF)
        self.assertEqual(decode_touchpad_delta(packed_up), (-5, 15))
        self.assertEqual(
            compute_scroll_pixels(packed_up, is_touchpad=True, dpi_scale=1.0),
            -15,
        )

        # Horizontal-only swipe produces 0 vertical scroll
        packed_horiz = ((18 & 0xFFFF) << 16) | 0
        self.assertEqual(
            compute_scroll_pixels(packed_horiz, is_touchpad=True, dpi_scale=1.0),
            0,
        )

        # MouseWheel standard Windows detent (+/-120) and small high-res increments
        self.assertEqual(
            compute_scroll_pixels(-120, is_touchpad=False, dpi_scale=1.0, platform="win32"),
            60,
        )
        self.assertEqual(
            compute_scroll_pixels(120, is_touchpad=False, dpi_scale=1.0, platform="win32"),
            -60,
        )
        self.assertEqual(
            compute_scroll_pixels(-1, is_touchpad=False, dpi_scale=1.0, platform="win32"),
            1,
        )
        self.assertEqual(
            compute_scroll_pixels(0, event_num=4, dpi_scale=1.0),
            -60,
        )
        self.assertEqual(
            compute_scroll_pixels(0, event_num=5, dpi_scale=1.0),
            60,
        )

    def test_canvas_scrolls_with_touchpad_and_mousewheel_events(self) -> None:
        import tkinter as tk

        from vns_helper.ui.components.scrolling import bind_scrollable_canvas

        root = tk.Tk()
        try:
            root.geometry("320x220")
            container = tk.Frame(root)
            container.pack(fill="both", expand=True)

            canvas = tk.Canvas(container, width=300, height=200)
            canvas.pack(fill="both", expand=True)

            body = tk.Frame(canvas, width=300, height=1200)
            body.pack_propagate(False)
            child_lbl = tk.Label(body, text="Row 1")
            child_lbl.pack()
            canvas.create_window((0, 0), window=body, anchor="nw")
            canvas.configure(scrollregion=(0, 0, 300, 1200))

            bind_scrollable_canvas(container, canvas)
            root.update()
            canvas.yview_moveto(0.0)
            root.update()

            y0 = canvas.yview()[0]

            # Simulate Tk 9.0 Precision Touchpad gesture over a child label inside the block
            packed_down = (0 << 16) | (-80 & 0xFFFF)
            try:
                child_lbl.event_generate("<TouchpadScroll>", delta=packed_down)
                root.update()
                y_after_touchpad = canvas.yview()[0]
                self.assertGreater(y_after_touchpad, y0)
            except tk.TclError:
                # Tk 8.6 does not define <TouchpadScroll>
                y_after_touchpad = y0

            # Simulate standard MouseWheel scroll down over the same child label
            child_lbl.event_generate("<MouseWheel>", delta=-120)
            root.update()
            y_after_wheel = canvas.yview()[0]
            self.assertGreater(y_after_wheel, y_after_touchpad)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
