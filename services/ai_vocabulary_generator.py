import asyncio
import json
import logging
import random
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

try:
    import httpx
except ImportError:
    httpx = None  # type: ignore[assignment]

try:
    import jsonschema
except ImportError:
    jsonschema = None  # type: ignore[assignment]

from config import settings
from services.gemini_free_tier_policy import (
    FreeTierQuotaExhaustedError,
    GeminiConfigurationError,
    GeminiTransientError,
    NoVerifiedFreeModelAvailableError,
    PaidApiForbiddenError,
    classify_gemini_http_error,
    enforce_free_tier_provider_and_model,
    gemini_quota_tracker,
    is_verified_free_tier_model,
    normalize_gemini_model_name,
    sanitize_free_tier_whitelist,
)
from services.normalizer import is_duplicate_or_near_duplicate, normalize_expression

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
OFFLINE_DATASET_PATH = ROOT_DIR / "data" / "advanced_vocabulary.json"
LEGACY_RESERVE_FILE_PATH = ROOT_DIR / "data" / "reserve_vocabulary.json"
# Backward-compatible alias referenced by older tests/importers
RESERVE_FILE_PATH = OFFLINE_DATASET_PATH

# ==============================================================================
# MANDATORY NEW DAILY VOCABULARY DISTRIBUTION (3 / 3 / 2 / 2 — 0% PHRASAL VERBS)
# - 3 Advanced Adjectives
# - 3 Advanced Verbs (single-word / non-phrasal)
# - 2 Advanced Nouns
# - 2 Advanced Academic / Natural Expressions
# - 0 Standalone Phrasal Verbs
# ==============================================================================

DAILY_CATEGORY_QUOTAS: dict[str, int] = {
    "adjective": 3,
    "verb": 3,
    "noun": 2,
    "expression": 2,
}

RESERVE_TARGET_BY_CATEGORY: dict[str, int] = {
    "adjective": 300,
    "verb": 300,
    "noun": 200,
    "expression": 200,
}

ALLOWED_CEFR_LEVELS = {"B2", "B2–C1", "C1", "C1–C2", "C2"}
MODERN_CATEGORIES = {"adjective", "verb", "noun", "expression"}
ALLOWED_CATEGORIES = MODERN_CATEGORIES | {
    "everyday_upgrade",
    "academic_upgrade",
    "collocation",
    "phrasal_verb",
    "idiom",
    "advanced_word",
}

DEFAULT_IELTS_USAGE_BY_CATEGORY: dict[str, str] = {
    "adjective": "IELTS Writing Task 2 & Speaking Part 3",
    "verb": "IELTS Writing Task 2 & Speaking Part 3",
    "noun": "IELTS Writing Task 2 & Academic Essays",
    "expression": "IELTS Writing Task 2 & Speaking Part 3",
    "everyday_upgrade": "Writing Task 2 & Speaking Part 3",
    "academic_upgrade": "Writing Task 2 (Formal Essays)",
    "collocation": "Writing Task 2 & Speaking Part 3",
    "phrasal_verb": "Speaking Part 1–3",
    "idiom": "Speaking Part 2–3",
    "advanced_word": "Writing Task 2",
}

TRUSTED_SOURCES = {
    "Cambridge Dictionary": "https://dictionary.cambridge.org/dictionary/english/",
    "Oxford Learner's Dictionaries": "https://www.oxfordlearnersdictionaries.com/definition/english/",
    "Merriam-Webster": "https://www.merriam-webster.com/dictionary/",
    "Collins Dictionary": "https://www.collinsdictionary.com/dictionary/english/",
}

# Known phrasal verb particles and verbs used to strictly detect & quarantine
# standalone phrasal verbs from all new daily lessons and reserves.
_PHRASAL_PARTICLES: set[str] = {
    "up",
    "down",
    "out",
    "off",
    "in",
    "on",
    "away",
    "back",
    "over",
    "through",
    "into",
    "around",
    "about",
    "along",
    "by",
    "across",
    "apart",
    "for",
    "with",
    "from",
    "to",
}
_PHRASAL_VERB_HEADS: set[str] = {
    "abide",
    "account",
    "back",
    "blow",
    "break",
    "bring",
    "buckle",
    "call",
    "carry",
    "catch",
    "check",
    "clear",
    "close",
    "come",
    "cope",
    "count",
    "crack",
    "cut",
    "deal",
    "die",
    "do",
    "draw",
    "drop",
    "ease",
    "embark",
    "end",
    "fall",
    "figure",
    "fill",
    "find",
    "follow",
    "get",
    "give",
    "go",
    "grow",
    "hand",
    "hang",
    "hold",
    "iron",
    "keep",
    "kick",
    "lay",
    "lead",
    "leave",
    "let",
    "live",
    "look",
    "make",
    "move",
    "narrow",
    "open",
    "pass",
    "pay",
    "phase",
    "pick",
    "play",
    "point",
    "pull",
    "push",
    "put",
    "ramp",
    "rely",
    "resort",
    "roll",
    "root",
    "rule",
    "run",
    "scale",
    "set",
    "settle",
    "shake",
    "show",
    "shut",
    "sign",
    "slip",
    "slow",
    "sort",
    "spark",
    "speak",
    "speed",
    "spell",
    "split",
    "stand",
    "step",
    "stem",
    "stick",
    "stir",
    "sum",
    "take",
    "talk",
    "tear",
    "think",
    "throw",
    "tie",
    "tone",
    "track",
    "turn",
    "use",
    "ward",
    "wash",
    "watch",
    "wear",
    "weed",
    "whittle",
    "wind",
    "wipe",
    "work",
    "wrap",
    "write",
}

VOCABULARY_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "simple_word",
        "advanced_word",
        "translation_uz",
        "translation_ru",
        "definition_en",
        "basic_example_en",
        "speaking_example_en",
        "writing_example_en",
        "example_en",
        "example_uz",
        "example_ru",
        "cefr_level",
        "category",
        "part_of_speech",
        "usage_explanation",
        "contextual_restrictions",
        "ielts_usage",
        "source_name",
        "options",
        "correct_option",
    ],
    "properties": {
        "simple_word": {"type": "string", "minLength": 2, "maxLength": 150},
        "advanced_word": {"type": "string", "minLength": 2, "maxLength": 150},
        "translation_uz": {"type": "string", "minLength": 2, "maxLength": 300},
        "translation_ru": {"type": "string", "minLength": 2, "maxLength": 300},
        "definition_en": {"type": "string", "minLength": 5, "maxLength": 400},
        "basic_example_en": {"type": "string", "minLength": 5, "maxLength": 400},
        "speaking_example_en": {"type": "string", "minLength": 5, "maxLength": 400},
        "writing_example_en": {"type": "string", "minLength": 5, "maxLength": 400},
        "example_en": {"type": "string", "minLength": 8, "maxLength": 400},
        "example_uz": {"type": "string", "minLength": 5, "maxLength": 400},
        "example_ru": {"type": "string", "minLength": 5, "maxLength": 400},
        "cefr_level": {
            "type": "string",
            "enum": ["B2", "B2–C1", "C1", "C1–C2", "C2"],
        },
        "category": {
            "type": "string",
            "enum": sorted(ALLOWED_CATEGORIES),
        },
        "part_of_speech": {"type": "string", "minLength": 2, "maxLength": 40},
        "usage_explanation": {"type": "string", "minLength": 3, "maxLength": 300},
        "contextual_restrictions": {"type": "string", "minLength": 3, "maxLength": 300},
        "ielts_usage": {"type": "string", "minLength": 2, "maxLength": 120},
        "source_name": {"type": "string", "minLength": 2, "maxLength": 120},
        "source_url": {"type": ["string", "null"]},
        "quiz_question_uz": {"type": ["string", "null"]},
        "quiz_question_ru": {"type": ["string", "null"]},
        "quiz_question_en": {"type": ["string", "null"]},
        "options": {
            "type": "array",
            "minItems": 4,
            "maxItems": 4,
            "items": {"type": "string", "minLength": 1, "maxLength": 100},
        },
        "correct_option": {"type": "integer", "minimum": 0, "maximum": 3},
    },
}

VOCABULARY_BATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "minItems": 1,
            "items": VOCABULARY_ITEM_SCHEMA,
        }
    },
}

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ENGLISH_EXPRESSION_RE = re.compile(r"^[A-Za-z][A-Za-z0-9\s\-'’/(),.]{1,120}$")
_VERY_ADJECTIVE_RE = re.compile(r"^very\s+[a-z]+(?:\s+[a-z]+)?$", re.IGNORECASE)


def _validate_dict_schema(instance: dict[str, Any], is_batch: bool = False) -> None:
    if jsonschema is not None:
        jsonschema.validate(
            instance=instance,
            schema=VOCABULARY_BATCH_SCHEMA if is_batch else VOCABULARY_ITEM_SCHEMA,
        )
        return
    if is_batch:
        if (
            not isinstance(instance, dict)
            or not isinstance(instance.get("items"), list)
            or not instance["items"]
        ):
            raise ValueError("Batch payload must contain a non-empty 'items' list.")
        return
    for req_key in VOCABULARY_ITEM_SCHEMA["required"]:
        if req_key not in instance:
            raise ValueError(f"Missing required field '{req_key}'")


def sanitize_untrusted_text(value: Any, max_len: int = 350) -> str:
    if not isinstance(value, str):
        value = str(value or "")
    cleaned = _CONTROL_CHARS_RE.sub("", value)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len]


def is_very_adjective_pattern(simple_word: str) -> bool:
    """Detect 'very + adjective' basic expressions so we reject them from new daily lessons."""
    return bool(_VERY_ADJECTIVE_RE.match((simple_word or "").strip()))


def is_standalone_phrasal_verb(advanced_word: str, raw_category: str = "") -> bool:
    """
    Strictly detect standalone phrasal verbs (e.g., 'put off', 'come across', 'roll out',
    'cut back on', 'do away with', 'phase out', 'stem from', 'account for', 'live up to').
    New daily lessons MUST contain 0% standalone phrasal verbs.
    """
    cat_low = (raw_category or "").strip().lower().replace("-", "_").replace(" ", "_")
    if "phrasal" in cat_low:
        return True

    tokens = re.findall(r"[a-z]+", (advanced_word or "").lower())
    if len(tokens) < 2 or len(tokens) > 4:
        return False

    head = tokens[0]
    # 2-word phrasal verb: verb + particle (e.g., 'put off', 'roll out', 'stem from')
    if len(tokens) == 2 and head in _PHRASAL_VERB_HEADS and tokens[1] in _PHRASAL_PARTICLES:
        return True
    # 3-word phrasal verb: verb + particle + particle (e.g., 'cut back on', 'do away with', 'come up with', 'put up with', 'fall back on', 'follow through on')
    if (
        len(tokens) == 3
        and head in _PHRASAL_VERB_HEADS
        and tokens[1] in _PHRASAL_PARTICLES
        and tokens[2] in _PHRASAL_PARTICLES
    ):
        return True
    # Common 3-word verb + noun + particle phrasal idioms like 'keep pace with', 'live up to expectations'
    joined = " ".join(tokens)
    if joined.startswith(
        (
            "live up to",
            "keep pace with",
            "get to grips with",
            "make up for",
            "put up with",
            "do away with",
            "come up with",
            "cut back on",
            "fall back on",
            "follow through on",
            "run out of",
            "spark off",
            "spell out",
            "wipe out",
            "whittle away",
            "buckle down",
        )
    ):
        return True
    return False


def normalize_cefr_level(raw_level: str) -> str:
    cleaned = sanitize_untrusted_text(raw_level, 20).upper()
    cleaned = cleaned.replace("-", "–").replace(" ", "")
    if "B2" in cleaned and "C1" in cleaned:
        return "B2–C1"
    if "C1" in cleaned and "C2" in cleaned:
        return "C1–C2"
    if cleaned in ALLOWED_CEFR_LEVELS:
        return cleaned
    return "B2–C1"


def infer_modern_category(raw_item: dict[str, Any]) -> str:
    """
    Classify any vocabulary item cleanly into the 4 modern categories:
    'adjective' | 'verb' | 'noun' | 'expression'
    (or 'phrasal_verb' if it is a standalone phrasal verb, so quarantine & rejection catch it).
    """
    adv = str(raw_item.get("advanced_word", "") or "").strip()
    raw_cat = str(raw_item.get("category", "") or "").strip().lower().replace("-", "_").replace(" ", "_")
    raw_pos = str(raw_item.get("part_of_speech", "") or "").strip().lower().replace("-", "_").replace(" ", "_")

    if is_standalone_phrasal_verb(adv, raw_cat):
        return "phrasal_verb"

    for candidate in (raw_cat, raw_pos):
        if candidate in MODERN_CATEGORIES:
            return candidate
        if "adj" in candidate:
            return "adjective"
        if "verb" in candidate and "phrasal" not in candidate:
            return "verb"
        if "noun" in candidate:
            return "noun"
        if candidate in {"expression", "collocation", "phrase", "idiom"}:
            return "expression"

    # Multi-word non-phrasal phrases -> expression
    tokens = re.findall(r"[a-z]+", adv.lower())
    if len(tokens) >= 2:
        return "expression"

    # Single-word heuristic by English morphology & definition
    w = tokens[0] if tokens else ""
    defn = str(raw_item.get("definition_en", "") or "").lower()
    if defn.startswith(("to ", "make ", "cause ", "reduce ", "increase ", "give ", "stop ", "keep ", "show ")):
        return "verb"
    if w.endswith(("ous", "ive", "able", "ible", "al", "ic", "ent", "ant", "ful", "less", "ary", "ory")):
        if defn.startswith(("a ", "an ", "the state", "the quality", "the act")):
            return "noun"
        return "adjective"
    if w.endswith(("tion", "sion", "ment", "ness", "ity", "ship", "ance", "ence", "ism", "acy")):
        return "noun"
    if w.endswith(("ize", "ise", "ate", "ify")):
        return "verb"
    if defn.startswith(("a ", "an ", "the ")):
        return "noun"
    return "verb"


def normalize_category(raw_cat: str, for_daily_distribution: bool = False, raw_item: dict[str, Any] | None = None) -> str:
    cleaned = (
        sanitize_untrusted_text(raw_cat, 64)
        .lower()
        .replace("-", "_")
        .replace(" ", "_")
    )
    if for_daily_distribution:
        if raw_item is not None:
            return infer_modern_category(raw_item)
        if cleaned in MODERN_CATEGORIES:
            return cleaned
        if "phrasal" in cleaned:
            return "phrasal_verb"
        if "adj" in cleaned:
            return "adjective"
        if "verb" in cleaned:
            return "verb"
        if "noun" in cleaned:
            return "noun"
        return "expression"

    if cleaned in ALLOWED_CATEGORIES:
        return cleaned
    if "adj" in cleaned:
        return "adjective"
    if "phrasal" in cleaned:
        return "phrasal_verb"
    if "verb" in cleaned:
        return "verb"
    if "noun" in cleaned:
        return "noun"
    return "expression"


@dataclass
class GenerationResult:
    success: bool
    status: str  # "SUCCESS", "FALLBACK_RESERVE", "FALLBACK_OFFLINE", "ALREADY_EXISTS", "PARTIAL_SAVED", "FAILED"
    lesson_date: date
    generated_count: int = 0
    rejected_duplicates: int = 0
    rejected_phrasal_verbs: int = 0
    retry_count: int = 0
    preserved_from_draft: int = 0
    error_message: str | None = None
    lesson: Any = None
    items: list[dict[str, Any]] = field(default_factory=list)
    category_breakdown: dict[str, int] = field(default_factory=dict)


class AIVocabularyGenerator:
    """
    3/3/2/2 Advanced Vocabulary Generator without artificial API restrictions.
    - Supports Gemini (all Flash, Flash-Lite, Pro, Preview, 1.5/2.x/3.x models) as well as
      OpenAI-compatible providers (OpenAI, Groq, DeepSeek, OpenRouter, Together) and Anthropic.
    - Automatically rotates across all available models on 404 / 429 / 400 / 403 / 5xx errors
      instead of prematurely aborting into FALLBACK_RESERVE.
    - Enforces 3 adjectives + 3 verbs + 2 nouns + 2 expressions (0% standalone phrasal verbs).
    - Persists partial lessons (e.g. 9/10) in `daily_lesson_drafts` so valid items are NEVER lost.
    - Uses PostgreSQL reserve and `data/advanced_vocabulary.json` strictly as a final safety net.
    """

    _OPENAI_COMPAT_BASE_URLS: dict[str, str] = {
        "openai": "https://api.openai.com/v1",
        "groq": "https://api.groq.com/openai/v1",
        "deepseek": "https://api.deepseek.com/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "together": "https://api.together.xyz/v1",
    }

    def __init__(self) -> None:
        self.whitelist: list[str] = sanitize_free_tier_whitelist(
            list(getattr(settings, "GEMINI_FREE_TIER_MODELS", ()))
        )
        self.provider, self.model = enforce_free_tier_provider_and_model(
            settings.AI_PROVIDER,
            settings.AI_MODEL,
            self.whitelist,
        )
        self.api_key = settings.AI_API_KEY
        self.base_url = getattr(settings, "AI_BASE_URL", "")

    def _has_valid_api_key(self) -> bool:
        if not self.api_key:
            return False
        placeholder_tokens = {
            "YOUR_AI_API_KEY",
            "YOUR_GOOGLE_AI_STUDIO_FREE_TIER_KEY",
            "YOUR_API_KEY",
            "NONE",
            "NULL",
            "",
        }
        return self.api_key.upper() not in placeholder_tokens

    def _assert_zero_cost_free_tier_policy(self, model_name: str) -> str:
        """Normalize model name without blocking paid/preview/pro models or external providers."""
        return normalize_gemini_model_name(model_name) or model_name.strip()

    async def verify_remote_free_models_if_needed(self, force: bool = False) -> list[str]:
        """
        Discover available text-generation models through `/v1beta/models` when using Gemini,
        without filtering out preview, Pro, 1.5, 2.x, or 3.x models.
        """
        if self.provider != "gemini" or not self._has_valid_api_key() or httpx is None:
            return gemini_quota_tracker.select_eligible_free_models(
                self.model, self.whitelist
            )
        if not force and not gemini_quota_tracker.needs_remote_model_verification():
            return gemini_quota_tracker.select_eligible_free_models(
                self.model, self.whitelist
            )

        url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100"
        headers = {"x-goog-api-key": self.api_key}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    payload = resp.json()
                    all_models = payload.get("models", []) or []
                    remote_models: set[str] = set()
                    for m_obj in all_models:
                        raw_name = str(m_obj.get("name", ""))
                        methods = m_obj.get("supportedGenerationMethods", []) or []
                        norm = normalize_gemini_model_name(raw_name)
                        if (
                            "generateContent" in methods
                            and is_verified_free_tier_model(norm, allow_dynamic_verified=True)
                        ):
                            remote_models.add(norm)
                            if norm not in self.whitelist:
                                self.whitelist.append(norm)
                    gemini_quota_tracker.set_remote_verified_models(
                        remote_models, total_remote_models=len(all_models)
                    )
                    logger.info(
                        "Gemini ListModels discovered %d text-generation models out of %d total: %s",
                        len(remote_models),
                        len(all_models),
                        sorted(remote_models),
                    )
                else:
                    cat, summary, _ = classify_gemini_http_error(
                        resp.status_code, resp.text, "listModels"
                    )
                    gemini_quota_tracker.record_remote_discovery_failure(
                        cat, summary, http_status=resp.status_code
                    )
                    logger.warning("Gemini ListModels failed (%s): %s", cat, summary)
        except Exception as exc:
            gemini_quota_tracker.record_remote_discovery_failure(
                "NETWORK_TIMEOUT", str(exc)
            )
            logger.warning("Gemini ListModels network error (keeping local model list): %s", exc)

        return gemini_quota_tracker.select_eligible_free_models(
            self.model, self.whitelist
        )

    def _build_system_prompt(self) -> str:
        return (
            "You are a senior Cambridge IELTS Examiner and lexicographer designing daily "
            "BASIC ENGLISH -> ADVANCED ENGLISH upgrades for Uzbek, Russian, and English learners.\n"
            "CRITICAL PEDAGOGICAL RULES:\n"
            "1. Every item MUST be a genuine BASIC ENGLISH -> ADVANCED ENGLISH upgrade.\n"
            "2. ZERO standalone phrasal verbs! NEVER generate phrasal verbs like 'put off', 'roll out', 'cut back on', 'come across'.\n"
            "3. ZERO 'very + adjective' basic expressions (e.g., never use 'very big', 'very good', 'very tired').\n"
            "4. ZERO idiom-only sets.\n"
            "5. Strictly follow the requested category distribution: adjectives, single-word verbs, nouns, and natural academic expressions.\n"
            "6. Provide BOTH an IELTS Speaking example AND an IELTS Writing example, plus clear usage explanation and contextual restrictions.\n"
            "7. Assign realistic CEFR levels ('B2', 'B2–C1', 'C1', 'C1–C2', or 'C2').\n"
            "Return ONLY valid JSON matching the requested schema."
        )

    def _build_user_prompt(
        self,
        needed_by_category: dict[str, int],
        excluded_expressions: list[str],
    ) -> str:
        total_count = sum(needed_by_category.values())
        excl_sample = excluded_expressions[-400:] if excluded_expressions else []
        excl_text = ", ".join(excl_sample) if excl_sample else "None yet"

        quota_lines: list[str] = []
        if needed_by_category.get("adjective", 0) > 0:
            quota_lines.append(
                f"- {needed_by_category['adjective']} items with `category: \"adjective\"` and `part_of_speech: \"adjective\"` "
                "(e.g., important -> paramount; common -> prevalent; harmful -> deleterious)"
            )
        if needed_by_category.get("verb", 0) > 0:
            quota_lines.append(
                f"- {needed_by_category['verb']} items with `category: \"verb\"` and `part_of_speech: \"verb\"` "
                "(SINGLE-WORD advanced verbs ONLY — NO phrasal verbs! e.g., improve -> enhance; reduce -> diminish; fix -> rectify)"
            )
        if needed_by_category.get("noun", 0) > 0:
            quota_lines.append(
                f"- {needed_by_category['noun']} items with `category: \"noun\"` and `part_of_speech: \"noun\"` "
                "(e.g., shortage -> scarcity; difficulty -> predicament; bad result -> repercussion)"
            )
        if needed_by_category.get("expression", 0) > 0:
            quota_lines.append(
                f"- {needed_by_category['expression']} items with `category: \"expression\"` and `part_of_speech: \"expression\"` "
                "(Natural academic / high-band expressions — NO standalone phrasal verbs! e.g., because of this -> as a direct consequence; worth thinking about -> merits serious consideration)"
            )
        quota_str = "\n".join(quota_lines)

        return (
            f"Generate exactly {total_count} NEW Basic English -> Advanced IELTS English upgrades "
            f"following this exact category distribution:\n{quota_str}\n\n"
            "STRICT RULES:\n"
            "- ZERO standalone phrasal verbs!\n"
            "- ZERO 'very + adjective' patterns for `simple_word`!\n"
            "- NEVER reuse any of these previously used `advanced_word` expressions (or close variants):\n"
            f"[{excl_text}]\n\n"
            "Return JSON `{\"items\": [...]}` where each object has these exact fields:\n"
            "- `simple_word`: Everyday / Basic English word or phrase\n"
            "- `advanced_word`: Precise Advanced IELTS upgrade\n"
            "- `translation_uz`: Accurate Uzbek translation\n"
            "- `translation_ru`: Accurate Russian translation\n"
            "- `definition_en`: Clear English definition and register explanation\n"
            "- `part_of_speech`: One of \"adjective\", \"verb\", \"noun\", \"expression\"\n"
            "- `category`: One of \"adjective\", \"verb\", \"noun\", \"expression\"\n"
            "- `cefr_level`: Realistic CEFR level: \"B2\", \"B2–C1\", \"C1\", \"C1–C2\", or \"C2\"\n"
            "- `basic_example_en`: Everyday English example sentence\n"
            "- `speaking_example_en`: Natural IELTS Speaking example sentence using `advanced_word`\n"
            "- `writing_example_en`: Formal IELTS Writing Task 2 example sentence using `advanced_word`\n"
            "- `example_en`: Same as `writing_example_en`\n"
            "- `example_uz`: Accurate Uzbek translation of `example_en`\n"
            "- `example_ru`: Accurate Russian translation of `example_en`\n"
            "- `usage_explanation`: Practical IELTS usage advice\n"
            "- `contextual_restrictions`: Clear note on when NOT to use this word\n"
            "- `ielts_usage`: e.g., \"IELTS Writing Task 2 & Speaking Part 3\"\n"
            "- `source_name`: \"Cambridge Dictionary\", \"Oxford Learner's Dictionaries\", or \"Merriam-Webster\"\n"
            "- `options`: 4 distinct same-category choices [A, B, C, D], one matching `advanced_word`\n"
            "- `correct_option`: Integer 0–3 matching `advanced_word`."
        )

    async def _call_openai_compatible_api(
        self,
        system_prompt: str,
        user_prompt: str,
        est_tokens: int,
    ) -> dict[str, Any]:
        """Call any OpenAI-compatible or Anthropic endpoint without provider restrictions."""
        if httpx is None:
            raise RuntimeError("httpx client is not available in this environment.")

        prov = (self.provider or "openai").strip().lower()
        model_id = (self.model or "gpt-4o-mini").strip()

        if prov == "anthropic":
            url = (self.base_url.rstrip("/") if self.base_url else "https://api.anthropic.com/v1") + "/messages"
            headers = {
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
            payload = {
                "model": model_id,
                "max_tokens": 4096,
                "temperature": 0.7,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            gemini_quota_tracker.record_request_start(model_id, estimated_tokens=est_tokens)
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                gemini_quota_tracker.record_request_success(model_id, actual_tokens=est_tokens)
                blocks = data.get("content", []) or []
                text_parts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("text")]
                return self._extract_json_dict("\n".join(text_parts) or "{}")

        base = (
            self.base_url.rstrip("/")
            if self.base_url
            else self._OPENAI_COMPAT_BASE_URLS.get(prov, "https://api.openai.com/v1")
        )
        url = f"{base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.7,
        }
        gemini_quota_tracker.record_request_start(model_id, estimated_tokens=est_tokens)
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code == 400 and "response_format" in resp.text:
                payload.pop("response_format", None)
                resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            usage = data.get("usage", {}) or {}
            actual_tokens = int(usage.get("total_tokens") or est_tokens)
            gemini_quota_tracker.record_request_success(model_id, actual_tokens=actual_tokens)
            raw_content = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "{}")
            )
            return self._extract_json_dict(raw_content or "{}")

    @staticmethod
    def _extract_gemini_text_from_response(data: dict[str, Any]) -> str:
        """
        Safely extract JSON text from Gemini responses, skipping internal `thought` parts
        emitted by Gemini 2.5 / Gemini 3 thinking models.
        """
        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            return "{}"
        parts = (candidates[0].get("content") or {}).get("parts") or []
        non_thought_texts = [
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and not p.get("thought") and p.get("text")
        ]
        if non_thought_texts:
            return "\n".join(non_thought_texts)
        all_texts = [
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and p.get("text")
        ]
        return "\n".join(all_texts) if all_texts else "{}"

    async def _call_ai_api(
        self,
        needed_by_category: dict[str, int],
        excluded_expressions: list[str],
    ) -> dict[str, Any]:
        """
        Call configured AI API without artificial provider/model/quota barriers.
        - Supports Gemini as well as OpenAI, Groq, DeepSeek, OpenRouter, Together, and Anthropic.
        - For Gemini: automatically rotates through ALL candidate models on 404, 429, 400,
          403, 5xx, timeout, or malformed JSON instead of aborting on the first model error.
        """
        if httpx is None:
            raise RuntimeError("httpx client is not available in this environment.")

        system_prompt = self._build_system_prompt()
        user_prompt = self._build_user_prompt(needed_by_category, excluded_expressions)
        est_tokens = max(800, (len(system_prompt) + len(user_prompt)) // 4 + 1200)

        if (self.provider or "gemini").strip().lower() != "gemini":
            return await self._call_openai_compatible_api(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                est_tokens=est_tokens,
            )

        await self.verify_remote_free_models_if_needed()
        candidate_models = gemini_quota_tracker.select_eligible_free_models(
            preferred_model=self.model,
            whitelist=self.whitelist,
            estimated_tokens=est_tokens,
        )
        if not candidate_models:
            candidate_models = [normalize_gemini_model_name(self.model) or "gemini-2.5-flash"]

        base_gemini_url = (
            self.base_url.rstrip("/")
            if self.base_url
            else "https://generativelanguage.googleapis.com/v1beta"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.7,
                "responseMimeType": "application/json",
            },
        }
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        last_err_summary: str = "No Gemini models succeeded."
        saw_quota_429 = False

        async with httpx.AsyncClient(timeout=60.0) as http_client:
            for model_name in candidate_models:
                verified_model = self._assert_zero_cost_free_tier_policy(model_name)
                url = f"{base_gemini_url}/models/{verified_model}:generateContent"

                for transient_attempt in range(2):
                    gemini_quota_tracker.record_request_start(
                        verified_model, estimated_tokens=est_tokens
                    )
                    try:
                        resp = await http_client.post(url, headers=headers, json=payload)
                    except Exception as net_exc:
                        last_err_summary = f"Network/timeout error on {verified_model}: {net_exc}"
                        gemini_quota_tracker.record_transient_or_network_error(
                            verified_model, "NETWORK_TIMEOUT", str(net_exc)
                        )
                        if transient_attempt < 1:
                            await asyncio.sleep(0.6 + random.uniform(0.05, 0.25))
                            continue
                        logger.warning("%s — trying next model.", last_err_summary)
                        break

                    if resp.status_code == 200:
                        data = resp.json()
                        usage_meta = data.get("usageMetadata", {}) or {}
                        actual_tokens = int(usage_meta.get("totalTokenCount") or est_tokens)
                        text_out = self._extract_gemini_text_from_response(data)
                        try:
                            parsed_json = self._extract_json_dict(text_out)
                        except Exception as parse_exc:
                            last_err_summary = f"Malformed JSON from {verified_model}: {parse_exc}"
                            gemini_quota_tracker.record_other_error(
                                verified_model, last_err_summary, is_validation=True
                            )
                            if transient_attempt < 1:
                                continue
                            break
                        gemini_quota_tracker.record_request_success(
                            verified_model, actual_tokens=actual_tokens
                        )
                        self.model = verified_model
                        return parsed_json

                    cat, summary, is_retryable = classify_gemini_http_error(
                        resp.status_code, resp.text, verified_model
                    )
                    last_err_summary = summary

                    if resp.status_code == 404:
                        gemini_quota_tracker.record_404_unavailable(verified_model, summary)
                        logger.warning(
                            "Gemini model '%s' returned 404. Trying next model.",
                            verified_model,
                        )
                        break

                    if resp.status_code == 429:
                        saw_quota_429 = True
                        is_daily = cat == "HTTP_429_DAILY_QUOTA"
                        gemini_quota_tracker.record_429_quota_error(
                            verified_model, summary, is_daily_quota=is_daily
                        )
                        logger.warning(
                            "Gemini model '%s' returned %s. Rotating to next available model.",
                            verified_model,
                            cat,
                        )
                        break

                    if resp.status_code in (400, 401, 403):
                        gemini_quota_tracker.record_auth_or_config_error(
                            verified_model, cat, summary, http_status=resp.status_code
                        )
                        if cat in {"INVALID_API_KEY", "HTTP_401_AUTH_ERROR"}:
                            logger.error("Invalid Gemini API key (%s): %s", cat, summary)
                            raise GeminiConfigurationError(
                                summary, error_code=cat, http_status=resp.status_code
                            )
                        logger.warning(
                            "Gemini model '%s' returned %s. Trying next candidate model.",
                            verified_model,
                            cat,
                        )
                        break

                    if is_retryable:
                        gemini_quota_tracker.record_transient_or_network_error(
                            verified_model, cat, summary, http_status=resp.status_code
                        )
                        if transient_attempt < 1:
                            await asyncio.sleep(0.6 + random.uniform(0.05, 0.25))
                            continue
                        break

                    gemini_quota_tracker.record_other_error(verified_model, summary, category=cat)
                    break

        if saw_quota_429:
            raise FreeTierQuotaExhaustedError(last_err_summary, is_daily_quota=False)
        raise GeminiTransientError(last_err_summary, error_code="ALL_MODELS_FAILED")

    @staticmethod
    def _extract_json_dict(raw_text: str) -> dict[str, Any]:
        cleaned = (raw_text or "").strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            # Fallback: locate outermost JSON object or array if model added prose
            obj_match = re.search(r"\{[\s\S]*\}", cleaned)
            arr_match = re.search(r"\[[\s\S]*\]", cleaned)
            candidate_str = (
                obj_match.group(0)
                if obj_match
                else (arr_match.group(0) if arr_match else "")
            )
            if not candidate_str:
                raise
            parsed = json.loads(candidate_str)
        if isinstance(parsed, list):
            return {"items": parsed}
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("AI response is neither a JSON object nor a JSON array.")

    def validate_and_sanitize_item(
        self,
        raw_item: dict[str, Any],
        for_daily_distribution: bool = False,
        reject_phrasal_verbs: bool = True,
        reject_very_adjective: bool = True,
    ) -> dict[str, Any]:
        """
        Sanitize untrusted fields, reject standalone phrasal verbs and 'very + adjective'
        for new daily lessons, derive complete IELTS fields, and validate schema.
        """
        adv = sanitize_untrusted_text(raw_item.get("advanced_word", ""), 120)
        simple = sanitize_untrusted_text(raw_item.get("simple_word", ""), 120)
        if not _ENGLISH_EXPRESSION_RE.match(adv):
            raise ValueError(f"Expression '{adv}' does not look like natural English.")
        if len(adv.split()) > 12:
            raise ValueError("Advanced expression is too long (max 12 words).")

        raw_cat = str(raw_item.get("category", "") or "")
        if reject_phrasal_verbs and is_standalone_phrasal_verb(adv, raw_cat):
            raise ValueError(
                f"Standalone phrasal verb '{adv}' is rejected under 0% phrasal-verb policy."
            )
        if reject_very_adjective and is_very_adjective_pattern(simple):
            raise ValueError(
                f"Basic pattern '{simple}' uses 'very + adjective' and is rejected."
            )

        cefr = normalize_cefr_level(raw_item.get("cefr_level", "B2–C1"))
        category = normalize_category(
            raw_cat or "adjective",
            for_daily_distribution=for_daily_distribution,
            raw_item=raw_item,
        )
        if for_daily_distribution and category not in MODERN_CATEGORIES:
            raise ValueError(
                f"Category '{category}' is not allowed in 3/3/2/2 daily distribution."
            )

        part_of_speech = sanitize_untrusted_text(
            raw_item.get("part_of_speech") or category, 32
        ).lower()
        if part_of_speech not in MODERN_CATEGORIES:
            part_of_speech = category if category in MODERN_CATEGORIES else "expression"

        ielts_usage = sanitize_untrusted_text(
            raw_item.get("ielts_usage")
            or DEFAULT_IELTS_USAGE_BY_CATEGORY.get(
                category, "IELTS Writing Task 2 & Speaking Part 3"
            ),
            120,
        )

        source_name = sanitize_untrusted_text(
            raw_item.get("source_name", "Cambridge Dictionary"), 120
        )
        if source_name not in TRUSTED_SOURCES:
            source_name = "Cambridge Dictionary"

        slug = re.sub(r"[^a-z0-9]+", "-", adv.lower()).strip("-")
        default_url = f"{TRUSTED_SOURCES[source_name]}{slug}"
        source_url = sanitize_untrusted_text(
            raw_item.get("source_url") or default_url, 300
        )
        if not source_url.startswith(("https://", "http://")):
            source_url = default_url

        raw_options = raw_item.get("options") or []
        options = [sanitize_untrusted_text(opt, 95) for opt in raw_options if opt]
        correct_idx = raw_item.get("correct_option", 0)
        if not isinstance(correct_idx, int) or not (0 <= correct_idx < 4):
            correct_idx = 0

        if len(options) != 4:
            raise ValueError("Quiz options must contain exactly 4 choices.")

        norm_adv = normalize_expression(adv)
        matched_idx = None
        for idx, opt in enumerate(options):
            if normalize_expression(opt) == norm_adv:
                matched_idx = idx
                break
        if matched_idx is not None:
            correct_idx = matched_idx
            options[correct_idx] = adv
        else:
            options[correct_idx] = adv

        if len({normalize_expression(o) for o in options}) != 4:
            raise ValueError("Quiz options contain duplicate choices.")

        translation_uz = sanitize_untrusted_text(raw_item.get("translation_uz", ""), 280)
        translation_ru = sanitize_untrusted_text(raw_item.get("translation_ru", ""), 280)
        definition_en = sanitize_untrusted_text(raw_item.get("definition_en", ""), 350)
        writing_example_en = sanitize_untrusted_text(
            raw_item.get("writing_example_en") or raw_item.get("example_en", ""), 350
        )
        example_en = sanitize_untrusted_text(
            raw_item.get("example_en") or writing_example_en, 350
        )
        speaking_example_en = sanitize_untrusted_text(
            raw_item.get("speaking_example_en")
            or f'In IELTS Speaking, you can naturally use "{adv}" when discussing "{simple}".',
            350,
        )
        example_uz = sanitize_untrusted_text(raw_item.get("example_uz", ""), 350)
        example_ru = sanitize_untrusted_text(raw_item.get("example_ru", ""), 350)

        raw_basic_ex = raw_item.get("basic_example_en")
        if raw_basic_ex and str(raw_basic_ex).strip():
            basic_example_en = sanitize_untrusted_text(raw_basic_ex, 350)
        else:
            basic_example_en = sanitize_untrusted_text(
                f'In everyday English: "{simple}".', 350
            )

        usage_explanation = sanitize_untrusted_text(
            raw_item.get("usage_explanation")
            or f"Use '{adv}' in {ielts_usage} to upgrade everyday '{simple}'.",
            280,
        )
        contextual_restrictions = sanitize_untrusted_text(
            raw_item.get("contextual_restrictions")
            or "Match the formality of your sentence; avoid forcing it in overly casual chat.",
            280,
        )

        q_uz = sanitize_untrusted_text(
            raw_item.get("quiz_question_uz")
            or f"«{simple}» ({translation_uz}) ifodasining tabiiy va yuqori darajadagi IELTS muqobilini toping:",
            250,
        )
        q_ru = sanitize_untrusted_text(
            raw_item.get("quiz_question_ru")
            or f"Выберите продвинутый вариант IELTS для повседневного выражения «{simple}» ({translation_ru}):",
            250,
        )
        q_en = sanitize_untrusted_text(
            raw_item.get("quiz_question_en")
            or f'Which advanced IELTS {part_of_speech} best upgrades "{simple}"?',
            250,
        )

        sanitized_dict: dict[str, Any] = {
            "simple_word": simple,
            "advanced_word": adv,
            "translation_uz": translation_uz,
            "translation_ru": translation_ru,
            "definition_en": definition_en,
            "part_of_speech": part_of_speech,
            "basic_example_en": basic_example_en,
            "speaking_example_en": speaking_example_en,
            "writing_example_en": writing_example_en,
            "example_en": example_en,
            "example_uz": example_uz,
            "example_ru": example_ru,
            "usage_explanation": usage_explanation,
            "contextual_restrictions": contextual_restrictions,
            "cefr_level": cefr,
            "category": category,
            "ielts_usage": ielts_usage,
            "source_name": source_name,
            "source_url": source_url,
            "source_type": sanitize_untrusted_text(
                raw_item.get("source_type", "gemini_free"), 32
            ),
            "quiz_question_uz": q_uz,
            "quiz_question_ru": q_ru,
            "quiz_question_en": q_en,
            "options": options,
            "correct_option": correct_idx,
        }

        _validate_dict_schema(sanitized_dict, is_batch=False)
        if not norm_adv:
            raise ValueError("Normalized expression cannot be empty.")

        sanitized_dict["normalized_expression"] = norm_adv
        return sanitized_dict

    @staticmethod
    def _compute_target_quotas(required_count: int) -> dict[str, int]:
        """Exact 3/3/2/2 distribution for 10 items (0% phrasal verbs)."""
        if required_count == 10:
            return dict(DAILY_CATEGORY_QUOTAS)
        quotas = {
            "adjective": max(0, round(required_count * 0.3)),
            "verb": max(0, round(required_count * 0.3)),
            "noun": max(0, round(required_count * 0.2)),
            "expression": 0,
        }
        quotas["expression"] = max(0, required_count - sum(quotas.values()))
        return quotas

    def load_offline_dataset_items(self) -> list[dict[str, Any]]:
        """
        Load and strictly validate all entries from the permanent local offline dataset
        `data/advanced_vocabulary.json` (0% phrasal verbs, 0% 'very + adjective').
        """
        if not OFFLINE_DATASET_PATH.exists():
            return []
        try:
            raw_list = json.loads(OFFLINE_DATASET_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.error("Failed to read offline dataset %s: %s", OFFLINE_DATASET_PATH, exc)
            return []

        validated: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_item in raw_list:
            try:
                raw_copy = dict(raw_item)
                raw_copy.setdefault("source_type", "offline")
                v = self.validate_and_sanitize_item(
                    raw_copy,
                    for_daily_distribution=True,
                    reject_phrasal_verbs=True,
                    reject_very_adjective=True,
                )
                norm = v["normalized_expression"]
                if norm not in seen:
                    seen.add(norm)
                    validated.append(v)
            except Exception:
                continue
        return validated

    def load_all_validated_seed_reserve_items(self) -> list[dict[str, Any]]:
        """Backward-compatible helper returning all validated offline dataset items."""
        return self.load_offline_dataset_items()

    async def quarantine_unsuitable_reserve_items(self, session: Any) -> dict[str, int]:
        """
        Inspect ALL existing unused rows in PostgreSQL `vocabulary_reserve`:
        - Quarantine standalone phrasal verbs (e.g. 'put off', 'roll out', 'cut back on')
        - Quarantine 'very + adjective' entries
        - Quarantine items already present in historical `vocabulary` / `vocabulary_archive`
        - Reclassify valid non-phrasal legacy items (`everyday_upgrade`, `academic_upgrade`,
          `collocation`) into modern `adjective` | `verb` | `noun` | `expression`.
        NEVER deletes any historical vocabulary or published lessons!
        """
        from database import crud

        historical_norms = await crud.get_all_normalized_expressions(session)
        unused_rows = await crud.fetch_unused_from_postgres_reserve(
            session, include_quarantined=False
        )

        quarantined_phrasal = 0
        quarantined_other = 0
        reclassified = 0
        marked_used = 0

        for row in unused_rows:
            norm = row.normalized_expression or normalize_expression(row.advanced_word)
            if norm in historical_norms:
                row.is_used = True
                marked_used += 1
                continue

            if is_standalone_phrasal_verb(row.advanced_word, row.category):
                row.is_quarantined = True
                row.quarantine_reason = "Standalone phrasal verb excluded under 3/3/2/2 (0% phrasal verbs) policy"
                quarantined_phrasal += 1
                continue

            if is_very_adjective_pattern(row.simple_word):
                row.is_quarantined = True
                row.quarantine_reason = "Uses 'very + adjective' basic pattern"
                quarantined_other += 1
                continue

            # Validate basic completeness (translations & non-empty fields)
            if not (row.translation_uz and row.translation_ru and row.example_en):
                row.is_quarantined = True
                row.quarantine_reason = "Incomplete translation or example fields"
                quarantined_other += 1
                continue

            if row.category not in MODERN_CATEGORIES:
                new_cat = infer_modern_category(
                    {
                        "advanced_word": row.advanced_word,
                        "category": row.category,
                        "part_of_speech": getattr(row, "part_of_speech", None),
                        "definition_en": row.definition_en,
                    }
                )
                if new_cat == "phrasal_verb":
                    row.is_quarantined = True
                    row.quarantine_reason = "Inferred standalone phrasal verb"
                    quarantined_phrasal += 1
                else:
                    row.category = new_cat
                    row.part_of_speech = new_cat
                    reclassified += 1

        if quarantined_phrasal or quarantined_other or reclassified or marked_used:
            await session.commit()

        logger.info(
            "Reserve quarantine audit complete: phrasal_quarantined=%d, other_quarantined=%d, reclassified=%d, synced_used=%d",
            quarantined_phrasal,
            quarantined_other,
            reclassified,
            marked_used,
        )
        return {
            "quarantined_phrasal": quarantined_phrasal,
            "quarantined_other": quarantined_other,
            "reclassified": reclassified,
            "marked_used": marked_used,
        }

    async def import_offline_dataset_to_postgres(self, session: Any) -> dict[str, int]:
        """
        Idempotently import `data/advanced_vocabulary.json` into PostgreSQL `vocabulary_reserve`,
        checking against all historical `vocabulary` + `vocabulary_archive` records, and run
        the quarantine classifier on any legacy unused reserve rows.
        """
        from database import crud

        before_stats = await crud.get_reserve_detailed_stats(session)
        offline_items = self.load_offline_dataset_items()
        await crud.ensure_vocabulary_reserve_seeded(session, offline_items)
        q_report = await self.quarantine_unsuitable_reserve_items(session)
        after_stats = await crud.get_reserve_detailed_stats(session)

        return {
            "offline_total": len(offline_items),
            "eligible_before": before_stats["eligible_unused"],
            "eligible_after": after_stats["eligible_unused"],
            "newly_eligible": max(
                0, after_stats["eligible_unused"] - before_stats["eligible_unused"]
            ),
            "quarantined_phrasal": q_report["quarantined_phrasal"],
            "quarantined_other": q_report["quarantined_other"],
            "reclassified": q_report["reclassified"],
        }

    async def ensure_postgres_reserve_seeded(self, session: Any) -> int:
        """
        Idempotently seed PostgreSQL `vocabulary_reserve` from `data/advanced_vocabulary.json`
        and quarantine any unsuitable legacy rows. Returns current eligible unused count.
        """
        report = await self.import_offline_dataset_to_postgres(session)
        return report["eligible_after"]

    def _select_from_candidate_list_by_quotas(
        self,
        raw_candidates: list[dict[str, Any]],
        needed_by_category: dict[str, int],
        known_normalized: set[str],
        strict_category_match: bool = True,
    ) -> tuple[list[dict[str, Any]], int, int]:
        """
        Select items strictly obeying `needed_by_category` (3/3/2/2) with 0% phrasal verbs
        and 0% historical duplicates.
        Returns `(selected, rejected_duplicates, rejected_phrasal_verbs)`.
        """
        remaining = {k: max(0, int(v)) for k, v in needed_by_category.items()}
        total_needed = sum(remaining.values())
        selected: list[dict[str, Any]] = []
        rejected_dups = 0
        rejected_phrasal = 0
        overflow_valid: list[dict[str, Any]] = []

        for raw_item in raw_candidates:
            if len(selected) >= total_needed:
                break
            adv = str(raw_item.get("advanced_word", "") or "")
            raw_cat = str(raw_item.get("category", "") or "")
            if is_standalone_phrasal_verb(adv, raw_cat):
                rejected_phrasal += 1
                continue
            try:
                validated = self.validate_and_sanitize_item(
                    raw_item,
                    for_daily_distribution=True,
                    reject_phrasal_verbs=True,
                    reject_very_adjective=True,
                )
            except Exception:
                continue

            is_dup, norm_expr = is_duplicate_or_near_duplicate(
                validated["advanced_word"], known_normalized
            )
            if is_dup:
                rejected_dups += 1
                continue

            cat = validated["category"]
            if remaining.get(cat, 0) > 0:
                validated["normalized_expression"] = norm_expr
                known_normalized.add(norm_expr)
                remaining[cat] -= 1
                selected.append(validated)
            elif not strict_category_match:
                overflow_valid.append(validated)

        if not strict_category_match and len(selected) < total_needed:
            for cand in overflow_valid:
                if len(selected) >= total_needed:
                    break
                is_dup, norm_expr = is_duplicate_or_near_duplicate(
                    cand["advanced_word"], known_normalized
                )
                if is_dup:
                    continue
                cand["normalized_expression"] = norm_expr
                known_normalized.add(norm_expr)
                selected.append(cand)

        return selected, rejected_dups, rejected_phrasal

    def _load_unused_from_offline_dataset_by_quotas(
        self,
        needed_by_category: dict[str, int],
        known_normalized: set[str],
    ) -> tuple[list[dict[str, Any]], int, int]:
        items = self.load_offline_dataset_items()
        if not items:
            return [], 0, 0
        selected, dups, phrasal = self._select_from_candidate_list_by_quotas(
            raw_candidates=items,
            needed_by_category=needed_by_category,
            known_normalized=known_normalized,
            strict_category_match=True,
        )
        if selected:
            gemini_quota_tracker.record_offline_fallback()
        return selected, dups, phrasal

    def _load_unused_from_reserve(
        self,
        needed_count: int,
        known_normalized: set[str],
    ) -> tuple[list[dict[str, Any]], int]:
        """Backward-compatible helper for unit tests."""
        quotas = self._compute_target_quotas(needed_count)
        selected, dups, _ = self._load_unused_from_offline_dataset_by_quotas(
            needed_by_category=quotas,
            known_normalized=known_normalized,
        )
        return selected, dups

    async def _load_unused_from_postgres_reserve_by_quotas(
        self,
        session: Any,
        needed_by_category: dict[str, int],
        known_normalized: set[str],
    ) -> tuple[list[dict[str, Any]], int, int]:
        from database import crud

        pg_rows = await crud.fetch_unused_from_postgres_reserve(
            session, include_quarantined=False
        )
        pg_dicts = [
            {
                "simple_word": r.simple_word,
                "advanced_word": r.advanced_word,
                "translation_uz": r.translation_uz,
                "translation_ru": r.translation_ru,
                "definition_en": r.definition_en,
                "part_of_speech": getattr(r, "part_of_speech", None) or r.category,
                "basic_example_en": r.basic_example_en,
                "speaking_example_en": getattr(r, "speaking_example_en", None),
                "writing_example_en": getattr(r, "writing_example_en", None) or r.example_en,
                "example_en": r.example_en,
                "example_uz": r.example_uz,
                "example_ru": r.example_ru,
                "usage_explanation": getattr(r, "usage_explanation", None) or r.ielts_usage,
                "contextual_restrictions": getattr(r, "contextual_restrictions", None),
                "cefr_level": r.cefr_level,
                "category": r.category,
                "ielts_usage": r.ielts_usage,
                "source_name": r.source_name,
                "source_url": r.source_url,
                "source_type": getattr(r, "source_type", "reserve"),
                "quiz_question_uz": r.quiz_question_uz,
                "quiz_question_ru": r.quiz_question_ru,
                "quiz_question_en": r.quiz_question_en,
                "options": r.get_options(),
                "correct_option": r.correct_option,
            }
            for r in pg_rows
        ]
        selected, dups, phrasal = self._select_from_candidate_list_by_quotas(
            raw_candidates=pg_dicts,
            needed_by_category=needed_by_category,
            known_normalized=known_normalized,
            strict_category_match=True,
        )
        if selected:
            gemini_quota_tracker.record_reserve_fallback()
        return selected, dups, phrasal

    async def gradually_replenish_vocabulary_reserve(
        self,
        session: Any,
        batch_size: int = 10,
    ) -> dict[str, Any]:
        """
        Gradually replenish PostgreSQL `vocabulary_reserve` toward 1,000 eligible items
        (300 adj / 300 verb / 200 noun / 200 expr, 0 phrasal verbs) strictly within
        Gemini Free Tier limits. Prioritizes whichever category is furthest below target.
        """
        from database import crud

        await self.import_offline_dataset_to_postgres(session)
        stats = await crud.get_reserve_detailed_stats(session)
        eligible = stats["eligible_unused"]
        target = stats["target_words"]

        if eligible >= target:
            return {
                "replenished": 0,
                "unused_count": eligible,
                "status": "RESERVE_AT_TARGET",
                "category_counts": stats["category_counts"],
            }

        if not self._has_valid_api_key():
            return {
                "replenished": 0,
                "unused_count": eligible,
                "status": "NO_API_KEY_OFFLINE_DATASET_ACTIVE",
                "category_counts": stats["category_counts"],
            }

        if not gemini_quota_tracker.has_comfortable_quota_for_gradual_reserve(
            self.whitelist
        ):
            return {
                "replenished": 0,
                "unused_count": eligible,
                "status": "SKIPPED_TO_CONSERVE_FREE_QUOTA",
                "category_counts": stats["category_counts"],
            }

        # Calculate deficits per category so replenishment balances toward 300/300/200/200
        deficits = {
            cat: max(0, RESERVE_TARGET_BY_CATEGORY[cat] - stats["category_counts"].get(cat, 0))
            for cat in ("adjective", "verb", "noun", "expression")
        }
        quotas = self._compute_target_quotas(batch_size)
        for cat in list(quotas.keys()):
            if deficits[cat] == 0:
                quotas[cat] = 0
        if sum(quotas.values()) == 0:
            return {
                "replenished": 0,
                "unused_count": eligible,
                "status": "RESERVE_CATEGORIES_FULL",
                "category_counts": stats["category_counts"],
            }

        all_known = await crud.get_all_known_and_reserve_normalized_expressions(session)
        try:
            raw_payload = await self._call_ai_api(
                needed_by_category=quotas,
                excluded_expressions=sorted(all_known),
            )
            _validate_dict_schema(raw_payload, is_batch=True)
            valid_new: list[dict[str, Any]] = []
            for raw_item in raw_payload.get("items", []):
                try:
                    raw_copy = dict(raw_item)
                    raw_copy["source_type"] = "gemini_free"
                    v = self.validate_and_sanitize_item(
                        raw_copy,
                        for_daily_distribution=True,
                        reject_phrasal_verbs=True,
                        reject_very_adjective=True,
                    )
                    is_dup, norm_expr = is_duplicate_or_near_duplicate(
                        v["advanced_word"], all_known
                    )
                    if not is_dup:
                        v["normalized_expression"] = norm_expr
                        all_known.add(norm_expr)
                        valid_new.append(v)
                except Exception:
                    continue

            added = await crud.save_items_to_postgres_reserve(
                session, valid_new, source_type="gemini_free"
            )
            new_stats = await crud.get_reserve_detailed_stats(session)
            return {
                "replenished": added,
                "unused_count": new_stats["eligible_unused"],
                "status": "REPLENISHED",
                "category_counts": new_stats["category_counts"],
            }
        except Exception as exc:
            logger.info("Gradual reserve replenishment paused: %s", exc)
            return {
                "replenished": 0,
                "unused_count": eligible,
                "status": f"PAUSED: {exc}",
                "category_counts": stats["category_counts"],
            }

    async def generate_daily_lesson(
        self,
        session: Any,
        target_date: date | None = None,
        word_count: int | None = None,
        max_retries: int = 4,
        bot: Any = None,
    ) -> GenerationResult:
        """
        Generate or recover a complete 10/10 daily lesson following the exact 3/3/2/2
        strategy (3 adjectives, 3 verbs, 2 nouns, 2 expressions — 0% phrasal verbs):
        1. Idempotent: if published lesson already exists for `target_date`, return immediately.
        2. Ensure `data/advanced_vocabulary.json` is imported & legacy reserve is quarantined.
        3. Load any existing `DailyLessonDraft` for `target_date` (e.g., 9/10 partial items):
           - Preserve every valid, unique, non-phrasal-verb item in the draft!
           - Discard/replace any invalid item violating 3/3/2/2 or 0% phrasal verbs.
        4. Compute exact missing category slots.
        5. Fill ONLY missing slots in priority order:
           (a) Gemini Free Tier (when configured & eligible) — missing-items-only call
           (b) Eligible unquarantined PostgreSQL `vocabulary_reserve`
           (c) Local validated offline dataset `data/advanced_vocabulary.json`
        6. If still < 10: persist partial draft in `daily_lesson_drafts` (NEVER discard 9/10
           items and NEVER publish an incomplete < 10 lesson or repeat old words!).
        7. When 10/10 unique valid items exist: atomically commit to PostgreSQL, sync to
           `vocabulary_archive`, mark reserve items used, and mark draft published!
        """
        from database import crud

        try:
            from sqlalchemy.exc import IntegrityError
        except ImportError:

            class IntegrityError(Exception):  # type: ignore[no-redef]
                pass

        lesson_date = target_date or settings.today()
        required_count = word_count or settings.DAILY_WORD_COUNT

        # 1. Idempotency check
        existing_lesson = await crud.get_daily_lesson_by_date(session, lesson_date)
        if existing_lesson is not None:
            return GenerationResult(
                success=True,
                status="ALREADY_EXISTS",
                lesson_date=lesson_date,
                generated_count=len(existing_lesson.vocabulary_ids or []),
                lesson=existing_lesson,
            )

        # 2. Ensure offline dataset is imported and legacy phrasal verbs quarantined
        await self.import_offline_dataset_to_postgres(session)

        # 3. Load ALL historical normalized expressions from vocabulary + vocabulary_archive
        known_normalized = await crud.get_all_normalized_expressions(session)
        target_quotas = self._compute_target_quotas(required_count)
        remaining_quotas = dict(target_quotas)

        accepted_items: list[dict[str, Any]] = []
        rejected_duplicates = 0
        rejected_phrasal_verbs = 0
        retry_count = 0
        preserved_from_draft = 0
        last_error: str | None = None
        used_reserve = False
        used_offline = False

        # 4. Recover valid items from any saved partial draft (fixes 9/10 discard bug!)
        existing_draft = await crud.get_daily_lesson_draft(session, lesson_date)
        if existing_draft and isinstance(existing_draft.items_json, list):
            for raw_draft_item in existing_draft.items_json:
                if sum(remaining_quotas.values()) <= 0:
                    break
                try:
                    v = self.validate_and_sanitize_item(
                        raw_draft_item,
                        for_daily_distribution=True,
                        reject_phrasal_verbs=True,
                        reject_very_adjective=True,
                    )
                except Exception:
                    if is_standalone_phrasal_verb(
                        str(raw_draft_item.get("advanced_word", "")),
                        str(raw_draft_item.get("category", "")),
                    ):
                        rejected_phrasal_verbs += 1
                    continue

                cat = v["category"]
                if remaining_quotas.get(cat, 0) <= 0:
                    continue
                is_dup, norm_expr = is_duplicate_or_near_duplicate(
                    v["advanced_word"], known_normalized
                )
                if is_dup:
                    rejected_duplicates += 1
                    continue
                v["normalized_expression"] = norm_expr
                known_normalized.add(norm_expr)
                remaining_quotas[cat] -= 1
                accepted_items.append(v)
                preserved_from_draft += 1

        # 5. Try AI API for all missing slots across multiple retries without premature policy aborts
        if sum(remaining_quotas.values()) > 0 and self._has_valid_api_key():
            for attempt in range(1, max_retries + 1):
                if sum(remaining_quotas.values()) <= 0:
                    break
                if attempt > 1:
                    retry_count += 1
                try:
                    raw_payload = await self._call_ai_api(
                        needed_by_category=remaining_quotas,
                        excluded_expressions=sorted(known_normalized),
                    )
                    _validate_dict_schema(raw_payload, is_batch=True)
                    for raw_item in raw_payload.get("items", []):
                        if sum(remaining_quotas.values()) <= 0:
                            break
                        if is_standalone_phrasal_verb(
                            str(raw_item.get("advanced_word", "")),
                            str(raw_item.get("category", "")),
                        ):
                            rejected_phrasal_verbs += 1
                            continue
                        try:
                            raw_copy = dict(raw_item)
                            raw_copy["source_type"] = "ai_generated"
                            validated = self.validate_and_sanitize_item(
                                raw_copy,
                                for_daily_distribution=True,
                                reject_phrasal_verbs=True,
                                reject_very_adjective=True,
                            )
                        except Exception as val_err:
                            gemini_quota_tracker.record_other_error(
                                self.model, str(val_err), is_validation=True
                            )
                            continue

                        cat = validated["category"]
                        if remaining_quotas.get(cat, 0) <= 0:
                            continue

                        is_dup, norm_expr = is_duplicate_or_near_duplicate(
                            validated["advanced_word"], known_normalized
                        )
                        if is_dup:
                            rejected_duplicates += 1
                            continue

                        validated["normalized_expression"] = norm_expr
                        known_normalized.add(norm_expr)
                        remaining_quotas[cat] -= 1
                        accepted_items.append(validated)

                except GeminiConfigurationError as auth_err:
                    last_error = str(auth_err)
                    if auth_err.error_code in {"INVALID_API_KEY", "HTTP_401_AUTH_ERROR"}:
                        logger.error("Stopping AI attempts due to invalid API key: %s", last_error)
                        break
                    logger.warning("AI config error (attempt %d): %s", attempt, last_error)
                except Exception as api_err:
                    last_error = f"AI generation error (attempt {attempt}): {api_err}"
                    logger.warning(last_error)
                    if attempt < max_retries:
                        await asyncio.sleep(1.0 + 0.5 * attempt)
        elif sum(remaining_quotas.values()) > 0:
            last_error = "AI_API_KEY / GEMINI_API_KEY not configured; assembling daily lesson from PostgreSQL reserve / offline dataset."

        # 6. Fill missing slots from eligible unquarantined PostgreSQL reserve
        if sum(remaining_quotas.values()) > 0:
            res_items, res_dups, res_phrasal = (
                await self._load_unused_from_postgres_reserve_by_quotas(
                    session=session,
                    needed_by_category=remaining_quotas,
                    known_normalized=known_normalized,
                )
            )
            rejected_duplicates += res_dups
            rejected_phrasal_verbs += res_phrasal
            for it in res_items:
                cat = it["category"]
                if remaining_quotas.get(cat, 0) > 0:
                    remaining_quotas[cat] -= 1
                    accepted_items.append(it)
                    used_reserve = True

        # 7. Fill any remaining missing slots directly from `data/advanced_vocabulary.json`
        if sum(remaining_quotas.values()) > 0:
            off_items, off_dups, off_phrasal = (
                self._load_unused_from_offline_dataset_by_quotas(
                    needed_by_category=remaining_quotas,
                    known_normalized=known_normalized,
                )
            )
            rejected_duplicates += off_dups
            rejected_phrasal_verbs += off_phrasal
            for it in off_items:
                cat = it["category"]
                if remaining_quotas.get(cat, 0) > 0:
                    remaining_quotas[cat] -= 1
                    accepted_items.append(it)
                    used_offline = True

        # 8. If STILL < 10: save partial draft (NEVER discard 9 valid items & NEVER publish < 10!)
        if len(accepted_items) < required_count:
            err_msg = (
                f"Could only obtain {len(accepted_items)}/{required_count} unique 3/3/2/2 IELTS upgrades "
                f"(missing={remaining_quotas}). Partial draft saved safely; refusing to publish incomplete "
                f"lesson or repeat historical vocabulary. Last error: {last_error}"
            )
            logger.error(err_msg)
            await crud.upsert_daily_lesson_draft(
                session=session,
                target_date=lesson_date,
                items=accepted_items,
                missing_categories=remaining_quotas,
                status="partial",
                last_error=err_msg,
            )
            await crud.create_generation_log(
                session=session,
                lesson_date=lesson_date,
                generation_status="FAILED",
                generated_count=len(accepted_items),
                rejected_duplicates=rejected_duplicates,
                retry_count=retry_count,
                error_message=err_msg,
            )
            return GenerationResult(
                success=False,
                status="PARTIAL_SAVED" if accepted_items else "FAILED",
                lesson_date=lesson_date,
                generated_count=len(accepted_items),
                rejected_duplicates=rejected_duplicates,
                rejected_phrasal_verbs=rejected_phrasal_verbs,
                retry_count=retry_count,
                preserved_from_draft=preserved_from_draft,
                error_message=err_msg,
                items=accepted_items,
            )

        # 9. Atomically publish the 10/10 3/3/2/2 lesson!
        category_order = {"adjective": 0, "verb": 1, "noun": 2, "expression": 3}
        final_items = sorted(
            accepted_items[:required_count],
            key=lambda x: category_order.get(x["category"], 99),
        )
        breakdown: dict[str, int] = {"adjective": 0, "verb": 0, "noun": 0, "expression": 0}
        for fi in final_items:
            breakdown[fi["category"]] = breakdown.get(fi["category"], 0) + 1

        if used_offline and not used_reserve:
            status_label = "FALLBACK_OFFLINE"
        elif used_reserve or used_offline:
            status_label = "FALLBACK_RESERVE"
        else:
            status_label = "SUCCESS"

        try:
            daily_lesson = await crud.save_generated_daily_lesson(
                session=session,
                target_date=lesson_date,
                candidates=final_items,
            )
            await crud.mark_daily_lesson_draft_published(session, lesson_date)
            await crud.create_generation_log(
                session=session,
                lesson_date=lesson_date,
                generation_status=status_label,
                generated_count=len(final_items),
                rejected_duplicates=rejected_duplicates,
                retry_count=retry_count,
                error_message=last_error if status_label != "SUCCESS" else None,
            )
            return GenerationResult(
                success=True,
                status=status_label,
                lesson_date=lesson_date,
                generated_count=len(final_items),
                rejected_duplicates=rejected_duplicates,
                rejected_phrasal_verbs=rejected_phrasal_verbs,
                retry_count=retry_count,
                preserved_from_draft=preserved_from_draft,
                error_message=last_error if status_label != "SUCCESS" else None,
                lesson=daily_lesson,
                items=final_items,
                category_breakdown=breakdown,
            )
        except IntegrityError as db_err:
            await session.rollback()
            err_msg = f"Database UNIQUE constraint prevented duplicate insert: {db_err}"
            logger.error(err_msg)
            await crud.create_generation_log(
                session=session,
                lesson_date=lesson_date,
                generation_status="FAILED",
                generated_count=0,
                rejected_duplicates=rejected_duplicates + 1,
                retry_count=retry_count,
                error_message=err_msg,
            )
            return GenerationResult(
                success=False,
                status="FAILED",
                lesson_date=lesson_date,
                generated_count=0,
                rejected_duplicates=rejected_duplicates + 1,
                rejected_phrasal_verbs=rejected_phrasal_verbs,
                retry_count=retry_count,
                error_message=err_msg,
            )


ai_generator = AIVocabularyGenerator()
