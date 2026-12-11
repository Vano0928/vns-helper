"""Unit tests for VNS Lecture Exporter (pre-filter, dedup, sanitization, outline, manifest, pptx, CLI)."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from main import parse_args
from vns_helper.ai.course_classifier import reconcile_classification_result
from vns_helper.config import SolverConfig, load_env_settings, save_env_settings
from vns_helper.exporter.converter import extract_pptx_to_markdown
from vns_helper.exporter.downloader import (
    TOPIC_OUTLINE_FILENAME,
    deduplicate_filename,
    detect_file_extension,
    extract_resource_binary_url,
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
    ManifestEntry,
)
from vns_helper.exporter.prompts import resolve_starter_prompt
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


if __name__ == "__main__":
    unittest.main()
