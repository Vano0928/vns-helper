"""Stage 3: Semantic course resource classification & deduplication via Gemini."""

from __future__ import annotations

import json
import os
from typing import Iterable

from google import genai
from google.genai import types

from vns_helper.ai.gemini import (
    build_thinking_config,
    compute_backoff_delay,
    is_non_retryable_api_error,
    is_rate_limit_or_overload_error,
)
from vns_helper.config import DEFAULT_ENABLE_REASONING, MODEL_NAME
from vns_helper.exporter.models import (
    ClassifiedResource,
    CourseClassificationResult,
    CourseLanguage,
    CourseOutline,
    CourseResource,
    ExportCandidateItem,
    ResourceCategory,
)
from vns_helper.runtime import cancellable_sleep, check_cancelled, emit_log

# Strict NotebookLM-optimized format preference (lower rank = higher preference):
# pdf > docx > md > txt > pptx > doc/ppt > image
FORMAT_PRIORITY_RANK: dict[str, int] = {
    "pdf": 1,
    "docx": 2,
    "md": 3,
    "txt": 4,
    "pptx": 5,
    "google_slides": 5,
    "google_drive": 5,
    "doc": 6,
    "ppt": 6,
    "image": 7,
    "unknown": 8,
    "xlsx": 9,
    "code": 10,
    "archive": 11,
    "media": 12,
    "url": 13,
}

MAX_SINGLE_REQUEST_CANDIDATES = 120
CHUNK_SIZE_CANDIDATES = 100
SUMMARY_SNIPPET_MAX_CHARS = 900

COURSE_CLASSIFIER_INSTRUCTION = """\
You are an expert academic course curator for university Moodle/VNS courses across ALL \
disciplines and languages (primarily Ukrainian and English).

Your task is to classify candidate downloadable files from a university course so that ONLY \
core lecture and exam study materials are uploaded into a NotebookLM study notebook.

You will receive a JSON object containing:
- `course_title`: Display title of the course.
- `course_language`: Primary detected language (`"uk"` or `"en"`).
- `sections`: Ordered course sections (`section_index`, `section_title`, `summary_snippet`).
- `candidates`: Ordered candidate files (`item_id`, `section_index`, `parent_folder`, `title`, `file_hint`, `details`).

CLASSIFICATION RULES:
1. `decision = "keep"` (HIGH-VALUE CORE MATERIALS):
   - Lecture slides and presentations (`category = "lecture_slides"`).
   - Lecture PDFs or documents named directly after course topics inside thematic/topic \
sections — NOTE: lecture PDFs often do NOT contain the word "lecture", "лекція", or \
"presentation" in their title (e.g., "Системи числення, переведення чисел з однієї системи в іншу", \
"Формати внутрішнього збереження даних у комп'ютерах"). Recognize them as `keep` \
(`lecture_slides` or `lecture_notes`) using section context and topic naming!
   - Compiled lecture notes (`Конспект лекцій`, `Lecture notes`, `Course notes` -> `category = "lecture_notes"`).
   - Official exam, credit, or module question lists (`Питання до екзамену`, `Питання до іспиту`, \
`Питання до заліку`, `Питання до модулю`, `Exam questions` -> `category = "exam_questions"`).

2. `decision = "optional"` (USER OPT-IN SUPPLEMENTS):
   - Compact reference sheets, formula sheets, symbol tables (`Таблиця символів`), \
cheat sheets, quick-reference diagrams/images that supplement lectures (`category = "reference_sheet"`).

3. `decision = "skip"` (EXCLUDE):
   - Laboratory manuals, lab instructions, individual task variants (`ЛР`, `лабораторна`, \
`лабораторні роботи`, `індивідуальні завдання`, `lab manual`, `lab 1`, `ОП__ЛР-1-2.pdf`) \
-> `category = "lab_work"`.
   - Report templates, title pages, example lab reports, formatting guides (`титулка`, \
`взірець`, `приклад звіту`, `вимоги до оформлення`, `template`, `title page`) \
-> `category = "lab_work"`.
   - Practical / seminar / tutorial workbooks and problem sets (`методичні вказівки до \
практичних занять`, `практична робота`, `семінарські`, `practice exercises`, `tutorial`) \
-> `category = "practical_work"`.
   - Administrative and organizational documents (`робоча програма`, `силабус`, `syllabus`, \
`критерії оцінювання`, `grading criteria`, `графік`, `розклад`, `відомості про викладача`, \
`відомості про лектора`) -> `category = "admin_doc"`.
   - Recommended literature / bibliography lists (`рекомендована література`, `список літератури`) \
and full external textbooks/manuals (`посібник`, `підручник`, `textbook`, `manual`) \
-> `category = "literature"`.
   - Raw source code files and archives (`.zip`, `.rar`, `.7z`, `.cpp`, `.py`, `.java`, etc.) \
-> `category = "other"` (or `"lab_work"` if inside a lab folder).

DEDUPLICATION RULES (CRITICAL):
- Detect when the SAME lecture or topic appears multiple times:
  * In different file formats (e.g., `Lec_03.pptx` and `Lec_03.pdf`, or `Лекція 2.docx` and `Лекція 2.pdf`).
  * In both a topic section and a shared folder such as `"Презентації до лекцій"`.
- Assign all versions of the same lecture the SAME short `duplicate_group` slug (e.g., `"lec-03"`).
- Prefer formats in this STRICT order (optimized for NotebookLM compatibility):
  `pdf` > `docx` > `md` > `txt` > `pptx` > `doc`/`ppt` > `image`
- Mark ONLY the single highest-priority version as `decision = "keep"` (with `duplicate_of = null`).
- Mark all other versions in that group as `decision = "skip"`, `category = "duplicate"`, \
and set `duplicate_of` to the exact `item_id` of the kept item.

TOPIC QUESTIONS / OUTLINE SECTIONS:
- Populate `lecture_topic_sections` with every `section_index` whose `summary_snippet` \
contains meaningful lecture study outlines, topic plans, or key exam/topic questions \
(e.g., "Основні питання теми, які потрібно знати" with a numbered/bulleted list of questions).
- Do NOT include purely administrative sections (syllabus/news/grading/lab submission deadlines) \
or sections with empty/trivial summaries.
- Also set `section_is_lecture_topic = true` on classified items belonging to those topic sections.

STRICT OUTPUT REQUIREMENTS:
- Return one entry in `items` for EVERY `item_id` present in `candidates` (never omit or invent IDs).
- Keep `reason` short, crisp (<= 12 words), and written in `course_language` \
(Ukrainian if `"uk"`, English if `"en"`).
"""


def _format_rank(file_hint: str) -> int:
    return FORMAT_PRIORITY_RANK.get((file_hint or "unknown").lower(), 99)


def _normalize_url_key(url: str) -> str:
    return (url or "").strip().rstrip("/").lower()


def _fallback_reason(lang: CourseLanguage, kind: str, extra: str = "") -> str:
    if lang == "uk":
        if kind == "unclassified":
            return "Не класифіковано — перевірте вручну"
        if kind == "duplicate":
            return f"Дублікат ({extra})" if extra else "Дублікат кращого формату"
        if kind == "kept_preferred":
            return f"Основний формат ({extra})" if extra else "Основний формат лекції"
        return "Перевірте вручну"
    if kind == "unclassified":
        return "Not classified — please review"
    if kind == "duplicate":
        return (
            f"Duplicate ({extra})" if extra else "Duplicate of higher-priority format"
        )
    if kind == "kept_preferred":
        return f"Preferred format ({extra})" if extra else "Preferred lecture format"
    return "Please review"


def reconcile_classification_result(
    candidates: list[CourseResource],
    raw_result: CourseClassificationResult,
    *,
    detected_language: CourseLanguage = "uk",
    valid_section_indices: Iterable[int] | None = None,
) -> tuple[list[ExportCandidateItem], set[int]]:
    """Sanity-check AI classification output and enforce strict format-priority deduplication.

    Guarantees:
    - Every candidate appears exactly once in original course order.
    - Hallucinated item_ids are dropped.
    - Missing candidates default to ``optional`` ("Not classified — please review").
    - Within every duplicate group, the highest-priority format
      (``pdf > docx > md > txt > pptx > doc/ppt > image``) is kept and others are marked
      ``skip`` / ``duplicate`` with ``duplicate_of`` pointing to the winner.
    - Exact duplicate URLs are also deduplicated deterministically.
    """
    cand_by_id: dict[str, CourseResource] = {c.item_id: c for c in candidates}
    order_index: dict[str, int] = {c.item_id: idx for idx, c in enumerate(candidates)}

    classified_by_id: dict[str, ClassifiedResource] = {}
    hallucinated = 0
    for item in raw_result.items:
        if item.item_id not in cand_by_id:
            hallucinated += 1
            continue
        if item.item_id not in classified_by_id:
            classified_by_id[item.item_id] = item.model_copy(deep=True)

    if hallucinated:
        emit_log(
            f"[WARN] Ignored {hallucinated} unrecognized item_id(s) returned by classifier."
        )

    missing_count = 0
    for cand in candidates:
        if cand.item_id not in classified_by_id:
            missing_count += 1
            classified_by_id[cand.item_id] = ClassifiedResource(
                item_id=cand.item_id,
                decision="optional",
                category="other",
                duplicate_group=None,
                duplicate_of=None,
                reason=_fallback_reason(detected_language, "unclassified"),
                section_is_lecture_topic=False,
            )

    if missing_count:
        emit_log(
            f"[WARN] {missing_count} candidate(s) were not returned by Gemini and defaulted to OPTIONAL."
        )

    # 1. Normalize invalid duplicate_of links (self-reference or unknown target).
    for item_id, cls in classified_by_id.items():
        if cls.duplicate_of and (
            cls.duplicate_of == item_id or cls.duplicate_of not in cand_by_id
        ):
            cls.duplicate_of = None

    # 2. Build duplicate clusters from both `duplicate_group` and `duplicate_of` edges.
    parent: dict[str, str] = {c.item_id: c.item_id for c in candidates}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    group_anchor: dict[str, str] = {}
    for cand in candidates:
        cls = classified_by_id[cand.item_id]
        if cls.duplicate_group:
            gkey = cls.duplicate_group.strip().lower()
            if gkey:
                if gkey in group_anchor:
                    union(group_anchor[gkey], cand.item_id)
                else:
                    group_anchor[gkey] = cand.item_id
        if cls.duplicate_of and cls.duplicate_of in cand_by_id:
            union(cls.duplicate_of, cand.item_id)

    # Also cluster exact identical URLs deterministically.
    url_anchor: dict[str, str] = {}
    for cand in candidates:
        ukey = _normalize_url_key(cand.url)
        if not ukey:
            continue
        if ukey in url_anchor:
            union(url_anchor[ukey], cand.item_id)
        else:
            url_anchor[ukey] = cand.item_id

    clusters: dict[str, list[str]] = {}
    for cand in candidates:
        root = find(cand.item_id)
        clusters.setdefault(root, []).append(cand.item_id)

    # 3. Enforce strict format priority inside every multi-item cluster.
    for member_ids in clusters.values():
        if len(member_ids) < 2:
            continue

        member_cls = [classified_by_id[mid] for mid in member_ids]
        # Only pick a kept winner if at least one member is keep or optional (not all skipped non-duplicates).
        has_keep = any(c.decision == "keep" for c in member_cls)
        has_optional = any(c.decision == "optional" for c in member_cls)
        if not has_keep and not has_optional:
            continue

        # Sort by strict NotebookLM format preference, breaking ties by original course order.
        sorted_ids = sorted(
            member_ids,
            key=lambda mid: (_format_rank(cand_by_id[mid].file_hint), order_index[mid]),
        )
        winner_id = sorted_ids[0]
        winner_cls = classified_by_id[winner_id]
        winner_res = cand_by_id[winner_id]

        # Preserve a meaningful non-duplicate category from whichever item was previously kept.
        kept_category: ResourceCategory | None = None
        for mid in member_ids:
            c = classified_by_id[mid]
            if c.decision in ("keep", "optional") and c.category != "duplicate":
                kept_category = c.category
                break

        target_decision = "keep" if has_keep else "optional"
        if winner_cls.decision != target_decision or winner_cls.category == "duplicate":
            winner_cls.decision = target_decision
            if winner_cls.category == "duplicate":
                winner_cls.category = kept_category or "lecture_slides"
            if (
                not winner_cls.reason
                or "дубл" in winner_cls.reason.lower()
                or "dup" in winner_cls.reason.lower()
            ):
                winner_cls.reason = _fallback_reason(
                    detected_language, "kept_preferred", winner_res.file_hint.upper()
                )
        winner_cls.duplicate_of = None

        shared_group = next(
            (
                classified_by_id[mid].duplicate_group
                for mid in member_ids
                if classified_by_id[mid].duplicate_group
            ),
            f"dup-{order_index[winner_id] + 1}",
        )
        winner_cls.duplicate_group = shared_group

        for loser_id in sorted_ids[1:]:
            loser_cls = classified_by_id[loser_id]
            loser_cls.decision = "skip"
            loser_cls.category = "duplicate"
            loser_cls.duplicate_group = shared_group
            loser_cls.duplicate_of = winner_id
            if (
                not loser_cls.reason
                or "основн" in loser_cls.reason.lower()
                or "preferred" in loser_cls.reason.lower()
            ):
                loser_cls.reason = _fallback_reason(
                    detected_language, "duplicate", winner_res.file_hint.upper()
                )

    # 4. Collect lecture topic sections.
    valid_sec_set = (
        set(valid_section_indices) if valid_section_indices is not None else None
    )
    lecture_topic_sections: set[int] = set()
    for sec_idx in raw_result.lecture_topic_sections:
        if valid_sec_set is None or sec_idx in valid_sec_set:
            lecture_topic_sections.add(int(sec_idx))

    review_items: list[ExportCandidateItem] = []
    for cand in candidates:
        cls = classified_by_id[cand.item_id]
        if cls.section_is_lecture_topic:
            if valid_sec_set is None or cand.section_index in valid_sec_set:
                lecture_topic_sections.add(cand.section_index)

        dup_title = (
            cand_by_id[cls.duplicate_of].title
            if cls.duplicate_of in cand_by_id
            else None
        )
        review_items.append(
            ExportCandidateItem(
                resource=cand,
                classification=cls,
                selected=(cls.decision == "keep"),
                already_uploaded=False,
                duplicate_of_title=dup_title,
            )
        )

    return review_items, lecture_topic_sections


class GeminiCourseClassifier:
    """Classifies scraped Moodle course candidates into keep/optional/skip with deduplication."""

    def __init__(
        self,
        model: str = MODEL_NAME,
        api_key: str | None = None,
        enable_reasoning: bool = DEFAULT_ENABLE_REASONING,
    ) -> None:
        resolved_key = (
            (api_key or "").strip()
            or (os.getenv("GEMINI_API_KEY") or "").strip()
            or (os.getenv("GOOGLE_API_KEY") or "").strip()
        )
        if not resolved_key:
            raise EnvironmentError(
                "Missing API key. Set GEMINI_API_KEY in your .env file or environment."
            )
        self.model = model
        self.enable_reasoning = bool(enable_reasoning)
        self._thinking_config = build_thinking_config(self.model, self.enable_reasoning)
        self.client = genai.Client(api_key=resolved_key)

    async def _classify_chunk(
        self,
        outline: CourseOutline,
        chunk_candidates: list[CourseResource],
        *,
        max_attempts: int = 4,
    ) -> CourseClassificationResult:
        """Send one structured JSON classification request with retry/backoff."""
        payload = {
            "course_title": outline.course_title,
            "course_language": outline.detected_language,
            "sections": [
                {
                    "section_index": s.section_index,
                    "section_title": s.section_title,
                    "summary_snippet": (
                        s.section_summary_text[:SUMMARY_SNIPPET_MAX_CHARS]
                        + (
                            "..."
                            if len(s.section_summary_text) > SUMMARY_SNIPPET_MAX_CHARS
                            else ""
                        )
                    ),
                }
                for s in outline.sections
            ],
            "candidates": [
                {
                    "item_id": c.item_id,
                    "section_index": c.section_index,
                    "parent_folder": c.parent_folder,
                    "title": c.title,
                    "file_hint": c.file_hint,
                    "details": c.details,
                }
                for c in chunk_candidates
            ],
        }
        user_prompt = (
            "Classify and deduplicate every candidate item in this Moodle course outline.\n"
            "Return strict JSON matching the schema.\n\n"
            f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
        )

        config_kwargs: dict[str, object] = {
            "system_instruction": COURSE_CLASSIFIER_INSTRUCTION,
            "temperature": 0.0,
            "response_mime_type": "application/json",
            "response_schema": CourseClassificationResult,
        }
        if self._thinking_config is not None:
            config_kwargs["thinking_config"] = self._thinking_config

        last_exc: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            check_cancelled()
            try:
                response = await self.client.aio.models.generate_content(
                    model=self.model,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                if isinstance(response.parsed, CourseClassificationResult):
                    return response.parsed
                if not response.text:
                    raise ValueError(
                        "Gemini returned an empty classification response."
                    )
                return CourseClassificationResult.model_validate_json(response.text)
            except Exception as exc:
                last_exc = exc
                if is_non_retryable_api_error(exc) or attempt >= max_attempts:
                    raise
                rate_limited = is_rate_limit_or_overload_error(exc)
                delay = compute_backoff_delay(attempt, is_rate_limit=rate_limited)
                emit_log(
                    f"[BACKOFF] Gemini classifier attempt {attempt}/{max_attempts} failed "
                    f"({exc}); retrying in {delay:.1f}s..."
                )
                await cancellable_sleep(delay)

        assert last_exc is not None
        raise last_exc

    async def classify_course(
        self,
        outline: CourseOutline,
    ) -> tuple[list[ExportCandidateItem], set[int]]:
        """Classify all candidates in ``outline`` (chunking only if > 120 items)."""
        candidates = outline.candidates
        if not candidates:
            emit_log("[CLASSIFY] No candidate resources to classify.")
            return [], set()

        emit_log(
            f"[CLASSIFY] Sending {len(candidates)} candidate(s) to Gemini ({self.model})..."
        )

        if len(candidates) <= MAX_SINGLE_REQUEST_CANDIDATES:
            raw_result = await self._classify_chunk(outline, candidates)
        else:
            merged_items: list[ClassifiedResource] = []
            merged_sections: set[int] = set()
            total_chunks = (
                len(candidates) + CHUNK_SIZE_CANDIDATES - 1
            ) // CHUNK_SIZE_CANDIDATES
            for chunk_idx in range(total_chunks):
                start = chunk_idx * CHUNK_SIZE_CANDIDATES
                chunk = candidates[start : start + CHUNK_SIZE_CANDIDATES]
                emit_log(
                    f"[CLASSIFY] Processing chunk {chunk_idx + 1}/{total_chunks} "
                    f"({len(chunk)} items)..."
                )
                part = await self._classify_chunk(outline, chunk)
                merged_items.extend(part.items)
                merged_sections.update(part.lecture_topic_sections)
            raw_result = CourseClassificationResult(
                items=merged_items,
                lecture_topic_sections=sorted(merged_sections),
            )

        review_items, topic_sections = reconcile_classification_result(
            candidates,
            raw_result,
            detected_language=outline.detected_language,
            valid_section_indices=[s.section_index for s in outline.sections],
        )

        keep_n = sum(
            1 for item in review_items if item.classification.decision == "keep"
        )
        opt_n = sum(
            1 for item in review_items if item.classification.decision == "optional"
        )
        dup_n = sum(
            1 for item in review_items if item.classification.category == "duplicate"
        )
        skip_n = sum(
            1 for item in review_items if item.classification.decision == "skip"
        )
        emit_log(
            f"[CLASSIFY] Done — Keep: {keep_n} | Optional: {opt_n} | "
            f"Skipped: {skip_n} (Duplicates: {dup_n}) | Topic outline sections: {len(topic_sections)}"
        )
        return review_items, topic_sections
