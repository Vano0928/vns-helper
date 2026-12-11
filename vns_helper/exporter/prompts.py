"""Starter study prompt presets for NotebookLM (Ukrainian and English)."""

from __future__ import annotations

from dataclasses import dataclass

from vns_helper.exporter.models import CourseLanguage


@dataclass(frozen=True)
class PromptPreset:
    """Metadata and bilingual templates for a NotebookLM starter prompt."""

    key: str
    label: str
    uk_template: str
    en_template: str


PROMPT_PRESETS: tuple[PromptPreset, ...] = (
    PromptPreset(
        key="roadmap",
        label="План підготовки до іспиту",
        uk_template=(
            "На основі всіх завантажених лекційних матеріалів побудуй структуровану "
            "мастер-карту всіх тем курсу.\n"
            "1. Згрупуй матеріал за логічними темами/розділами та коротко вкажи ключові поняття "
            "й джерела для кожної теми.\n"
            "2. Якщо серед джерел є файл `00_Topic_Questions_and_Outline.md`, звір кожне "
            "обов'язкове питання теми з текстом завантажених лекцій і явно виділи питання або "
            "підтеми, які **відсутні** або **розкриті лише частково** в презентаціях/конспектах.\n"
            "3. Наприкінці сформуй пріоритетний покроковий план підготовки до екзамену/сесії "
            "(від фундаментальних тем до складніших)."
        ),
        en_template=(
            "Using all uploaded lecture sources, build a structured master study map of the entire course.\n"
            "1. Organize the course into logical topics/modules with core concepts and cited source files for each.\n"
            "2. If `00_Topic_Questions_and_Outline.md` is included among the sources, cross-reference every "
            "required topic and key question against the uploaded slides/notes, and explicitly flag any "
            "required topics or questions that are **missing** or **only partially covered**.\n"
            "3. End with a prioritized, step-by-step study order tailored for exam preparation."
        ),
    ),
    PromptPreset(
        key="cheatsheet",
        label="Конспект-шпаргалка",
        uk_template=(
            "Створи стислий, структурований екзаменаційний конспект-шпаргалку по всіх темах курсу, "
            "суворо спираючись на завантажені джерела.\n"
            "Для кожної теми чітко виділи:\n"
            "- головні визначення та терміни;\n"
            "- ключові механізми, алгоритми, теореми й формули;\n"
            "- типові помилки, тонкощі та підводні камені, на яких найчастіше помиляються на іспиті.\n"
            "Використовуй компактні списки й таблиці порівнянь там, де це доречно."
        ),
        en_template=(
            "Create a concise, high-yield exam cheat sheet organized topic by topic, strictly grounded "
            "in the uploaded course materials.\n"
            "For each topic, clearly highlight:\n"
            "- core definitions and terminology;\n"
            "- key mechanisms, algorithms, theorems, and formulas;\n"
            "- common pitfalls, edge cases, and frequent exam misconceptions.\n"
            "Use compact bullet lists and comparison tables wherever helpful."
        ),
    ),
    PromptPreset(
        key="selftest",
        label="Тест для самоперевірки",
        uk_template=(
            "Згенеруй діагностичний екзаменаційний тест для самоперевірки за всіма завантаженими "
            "матеріалами курсу, згрупований за темами.\n"
            "- Поєднай концептуальні (теоретичні) та прикладні/розрахункові питання.\n"
            "- Додай по 2–3 питання на кожну ключову тему.\n"
            "- **ВАЖЛИВО:** НЕ показуй правильні відповіді одразу — дочекайся моїх відповідей, "
            "після чого перевір їх, поясни помилки та вкажи, які теми варто повторити."
        ),
        en_template=(
            "Generate a diagnostic exam-style self-test covering all uploaded course materials, "
            "grouped by topic.\n"
            "- Include a balanced mix of conceptual/theoretical and applied/problem-solving questions.\n"
            "- Provide 2–3 questions per major topic.\n"
            "- **IMPORTANT:** Do NOT reveal the answers yet — wait until I reply with my answers, "
            "then grade them, explain any mistakes, and recommend which topics to review."
        ),
    ),
    PromptPreset(
        key="custom",
        label="Власний промпт",
        uk_template="",
        en_template="",
    ),
    PromptPreset(
        key="none",
        label="Без промпту (лише завантаження)",
        uk_template="",
        en_template="",
    ),
)

PRESET_BY_KEY: dict[str, PromptPreset] = {p.key: p for p in PROMPT_PRESETS}
PRESET_KEY_BY_LABEL: dict[str, str] = {p.label: p.key for p in PROMPT_PRESETS}
PRESET_LABELS: tuple[str, ...] = tuple(p.label for p in PROMPT_PRESETS)


def get_preset_label(key: str) -> str:
    """Return UI display label for a prompt preset key."""
    preset = PRESET_BY_KEY.get((key or "").strip().lower(), PRESET_BY_KEY["roadmap"])
    return preset.label


def get_preset_key_from_label(label: str) -> str:
    """Return preset key from a UI display label (or validate a raw key)."""
    if label in PRESET_KEY_BY_LABEL:
        return PRESET_KEY_BY_LABEL[label]
    lower = (label or "").strip().lower()
    if lower in PRESET_BY_KEY:
        return lower
    return "roadmap"


def resolve_starter_prompt(
    preset_key: str,
    *,
    language: CourseLanguage = "uk",
    custom_text: str = "",
) -> str | None:
    """Resolve the final NotebookLM starter prompt text, or ``None`` if disabled."""
    key = (preset_key or "none").strip().lower()
    if key == "none":
        return None
    if key == "custom":
        cleaned = (custom_text or "").strip()
        return cleaned if cleaned else None
    preset = PRESET_BY_KEY.get(key)
    if preset is None:
        return None
    template = preset.uk_template if language == "uk" else preset.en_template
    return template.strip() or None
