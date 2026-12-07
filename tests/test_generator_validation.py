"""
Automated Test Suite — 3/3/2/2 Advanced Vocabulary Strategy, 0% Standalone Phrasal Verbs,
Offline Dataset Validation, Quarantine Classification & 9/10 Partial Draft Recovery (Section 17).
"""
import asyncio
import json
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from services.ai_vocabulary_generator import (
    DAILY_CATEGORY_QUOTAS,
    OFFLINE_DATASET_PATH,
    AIVocabularyGenerator,
    infer_modern_category,
    is_standalone_phrasal_verb,
    is_very_adjective_pattern,
)
from services.normalizer import normalize_expression


def test_daily_quotas_are_strictly_3322_with_zero_phrasal_verbs() -> None:
    assert DAILY_CATEGORY_QUOTAS == {
        "adjective": 3,
        "verb": 3,
        "noun": 2,
        "expression": 2,
    }
    assert sum(DAILY_CATEGORY_QUOTAS.values()) == 10
    assert "phrasal_verb" not in DAILY_CATEGORY_QUOTAS


def test_phrasal_verb_and_very_adjective_rejection() -> None:
    # Standalone phrasal verbs MUST be detected and rejected
    for pv in (
        "Put off",
        "Come across",
        "Roll out",
        "Rule out",
        "Phase out",
        "Cut back on",
        "Do away with",
        "Stem from",
        "Account for",
        "Follow through on",
        "Put up with",
    ):
        assert is_standalone_phrasal_verb(pv), f"Failed to detect phrasal verb: {pv}"

    # Authentic non-phrasal IELTS upgrades MUST NOT be flagged as phrasal verbs
    for ok_word in (
        "paramount",
        "enhance",
        "diminish",
        "predicament",
        "as a direct consequence",
        "to the detriment of",
        "in stark contrast to",
    ):
        assert not is_standalone_phrasal_verb(ok_word), f"False positive phrasal verb: {ok_word}"

    assert is_very_adjective_pattern("very big")
    assert is_very_adjective_pattern("Very tired")
    assert not is_very_adjective_pattern("important")
    assert not is_very_adjective_pattern("deal with a problem")

    gen = AIVocabularyGenerator()
    # Validator rejects standalone phrasal verb item
    bad_pv_item = {
        "simple_word": "delay",
        "advanced_word": "put off",
        "translation_uz": "kechiktirmoq",
        "translation_ru": "откладывать",
        "definition_en": "Postpone an action to a later time.",
        "basic_example_en": "Do not delay your exam prep.",
        "speaking_example_en": "I tend to put off hard essays.",
        "writing_example_en": "Governments should not put off climate action.",
        "example_en": "Governments should not put off climate action.",
        "example_uz": "Hukumatlar iqlim choralarini kechiktirmasligi kerak.",
        "example_ru": "Правительства не должны откладывать меры по климату.",
        "cefr_level": "B2–C1",
        "category": "verb",
        "part_of_speech": "verb",
        "usage_explanation": "Informal phrasal verb.",
        "contextual_restrictions": "Avoid in formal writing.",
        "ielts_usage": "Speaking",
        "source_name": "Cambridge Dictionary",
        "options": ["put off", "enhance", "diminish", "rectify"],
        "correct_option": 0,
    }
    try:
        gen.validate_and_sanitize_item(bad_pv_item, for_daily_distribution=True)
        assert False, "Validator should reject standalone phrasal verb!"
    except ValueError:
        pass


def test_offline_dataset_integrity_and_3322_selection() -> None:
    assert OFFLINE_DATASET_PATH.exists(), "data/advanced_vocabulary.json must exist!"
    raw = json.loads(OFFLINE_DATASET_PATH.read_text(encoding="utf-8"))
    assert len(raw) >= 400, f"Expected >= 400 validated offline items, got {len(raw)}"

    gen = AIVocabularyGenerator()
    validated = gen.load_offline_dataset_items()
    assert len(validated) == len(raw), "Every offline item must pass strict 3/3/2/2 validation!"

    norms = [x["normalized_expression"] for x in validated]
    assert len(norms) == len(set(norms)), "Offline dataset must contain zero duplicate expressions!"

    # Zero standalone phrasal verbs & zero 'very + adj'
    for item in validated:
        assert not is_standalone_phrasal_verb(item["advanced_word"], item["category"])
        assert not is_very_adjective_pattern(item["simple_word"])
        assert item["category"] in {"adjective", "verb", "noun", "expression"}
        assert item["translation_uz"] and item["translation_ru"]
        assert item["speaking_example_en"] and item["writing_example_en"]
        assert len(item["options"]) == 4
        assert item["options"][item["correct_option"]] == item["advanced_word"]

    # Selecting 10 items from offline dataset MUST yield exact 3/3/2/2 and 0 phrasal verbs
    selected, dups = gen._load_unused_from_reserve(10, set())
    assert len(selected) == 10
    assert dups == 0
    counts = Counter(x["category"] for x in selected)
    assert counts == {"adjective": 3, "verb": 3, "noun": 2, "expression": 2}

    # Simulating 30 consecutive days with zero Gemini API must produce 300 completely unique words
    known: set[str] = set()
    for day in range(30):
        day_words, _ = gen._load_unused_from_reserve(10, known)
        assert len(day_words) == 10, f"Day {day + 1} failed to assemble 10 unique words"
        day_counts = Counter(x["category"] for x in day_words)
        assert day_counts == {"adjective": 3, "verb": 3, "noun": 2, "expression": 2}
    assert len(known) == 300


def test_partial_9_of_10_draft_recovery_for_2026_12_07() -> None:
    """
    Simulate the exact 2026-12-07 failure scenario:
    - A partial draft has 9 valid items (3 adj, 3 verb, 2 noun, 1 expr) + 1 invalid phrasal verb.
    - Gemini API is completely unavailable (no API key / 429 / 404).
    - Recovery MUST preserve all 9 valid draft items, reject the phrasal verb, fill ONLY the
      1 missing 'expression' slot from reserve/offline, and publish an exact 10/10 3/3/2/2 lesson!
    """
    gen = AIVocabularyGenerator()
    gen.api_key = ""  # Force offline/reserve mode (zero Gemini calls)
    offline_items = gen.load_offline_dataset_items()

    adjs = [x for x in offline_items if x["category"] == "adjective"][:3]
    verbs = [x for x in offline_items if x["category"] == "verb"][:3]
    nouns = [x for x in offline_items if x["category"] == "noun"][:2]
    exprs = [x for x in offline_items if x["category"] == "expression"][:1]
    invalid_pv = dict(verbs[0], advanced_word="put off", category="phrasal_verb")

    # 9 valid + 1 invalid phrasal verb in saved draft
    draft_items = adjs + verbs + nouns + exprs + [invalid_pv]
    draft_norms = {x["normalized_expression"] for x in (adjs + verbs + nouns + exprs)}

    # Build lightweight in-memory mock session + database.crud module (works with or without sqlalchemy installed)
    import sys
    import types

    saved_lessons: dict[date, list[dict]] = {}
    draft_published = {"done": False}

    async def _fake_get_lesson(_s, d):
        return None

    async def _fake_known(_s):
        return set()

    async def _fake_draft(_s, _d):
        return SimpleNamespace(items_json=draft_items, status="partial")

    async def _fake_fetch_pg(_s, include_quarantined=False):
        return []

    async def _fake_save_lesson(session, target_date, candidates):
        saved_lessons[target_date] = candidates
        return SimpleNamespace(id=1, lesson_date=target_date, vocabulary_ids=list(range(1, 11)))

    async def _fake_mark_pub(_s, _d):
        draft_published["done"] = True

    async def _fake_log(**kwargs):
        return None

    async def _fake_seed(_s, _items):
        return 0

    async def _fake_stats(_s):
        return {
            "eligible_unused": 0,
            "category_counts": {"adjective": 0, "verb": 0, "noun": 0, "expression": 0},
            "quarantined_count": 0,
            "target_words": 1000,
            "low_threshold": 300,
            "critical_threshold": 100,
            "days_available_3322": 0,
            "missing_categories": [],
        }

    fake_crud = types.ModuleType("database.crud")
    fake_crud.get_daily_lesson_by_date = _fake_get_lesson  # type: ignore[attr-defined]
    fake_crud.get_all_normalized_expressions = _fake_known  # type: ignore[attr-defined]
    fake_crud.get_daily_lesson_draft = _fake_draft  # type: ignore[attr-defined]
    fake_crud.fetch_unused_from_postgres_reserve = _fake_fetch_pg  # type: ignore[attr-defined]
    fake_crud.save_generated_daily_lesson = _fake_save_lesson  # type: ignore[attr-defined]
    fake_crud.mark_daily_lesson_draft_published = _fake_mark_pub  # type: ignore[attr-defined]
    fake_crud.create_generation_log = _fake_log  # type: ignore[attr-defined]
    fake_crud.ensure_vocabulary_reserve_seeded = _fake_seed  # type: ignore[attr-defined]
    fake_crud.get_reserve_detailed_stats = _fake_stats  # type: ignore[attr-defined]

    prev_db = sys.modules.get("database")
    prev_crud = sys.modules.get("database.crud")
    fake_db_pkg = prev_db if prev_db is not None else types.ModuleType("database")
    prev_db_crud_attr = getattr(fake_db_pkg, "crud", None)
    try:
        sys.modules["database"] = fake_db_pkg
        sys.modules["database.crud"] = fake_crud
        setattr(fake_db_pkg, "crud", fake_crud)

        res = asyncio.run(
            gen.generate_daily_lesson(
                session=SimpleNamespace(commit=lambda: asyncio.sleep(0)),
                target_date=date(2026, 12, 7),
                word_count=10,
            )
        )
    finally:
        if prev_crud is None:
            sys.modules.pop("database.crud", None)
        else:
            sys.modules["database.crud"] = prev_crud
        if prev_db is None:
            sys.modules.pop("database", None)
        else:
            if prev_db_crud_attr is None:
                if hasattr(prev_db, "crud"):
                    delattr(prev_db, "crud")
            else:
                setattr(prev_db, "crud", prev_db_crud_attr)

    assert res.success is True
    assert res.generated_count == 10
    assert res.preserved_from_draft == 9
    assert res.rejected_phrasal_verbs >= 1
    assert draft_published["done"] is True
    assert res.category_breakdown == {"adjective": 3, "verb": 3, "noun": 2, "expression": 2}
    published_norms = {x["normalized_expression"] for x in saved_lessons[date(2026, 12, 7)]}
    # All 9 valid draft items preserved intact!
    assert draft_norms.issubset(published_norms)
    assert len(published_norms) == 10
    assert "put off" not in published_norms


def test_legacy_category_inference_quarantines_phrasal_verbs() -> None:
    assert infer_modern_category({"advanced_word": "Roll out", "category": "phrasal_verb"}) == "phrasal_verb"
    assert infer_modern_category({"advanced_word": "Cut back on", "category": "everyday_upgrade"}) == "phrasal_verb"
    assert infer_modern_category({"advanced_word": "ubiquitous", "category": "everyday_upgrade", "definition_en": "Present everywhere."}) == "adjective"
    assert infer_modern_category({"advanced_word": "alleviate", "category": "academic_upgrade", "definition_en": "To make pain less severe."}) == "verb"
    assert infer_modern_category({"advanced_word": "a pressing issue", "category": "collocation"}) == "expression"
