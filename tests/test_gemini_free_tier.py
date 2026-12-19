"""
Automated Test Suite — Unrestricted AI API Policy, Multi-Model Fallback Rotation,
Error Classification, and Truthful Monitoring.
"""
import asyncio
from pathlib import Path

from services.gemini_free_tier_policy import (
    DEFAULT_FREE_TIER_WHITELIST,
    GeminiFreeTierQuotaTracker,
    classify_gemini_http_error,
    enforce_free_tier_provider_and_model,
    is_verified_free_tier_model,
    sanitize_free_tier_whitelist,
)
from services.ai_vocabulary_generator import AIVocabularyGenerator


def test_unrestricted_text_models_allowed_and_non_text_filtered() -> None:
    # All text-generation models (Flash, Lite, Pro, Preview, Exp, 1.5, 2.x, 3.x, OpenAI, Claude, DeepSeek) MUST pass
    for good in (
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "models/gemini-2.5-flash",
        "gemini-3-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-pro",
        "gemini-2.5-flash-preview-05-20",
        "gemini-2.0-flash-exp",
        "gemini-1.5-flash",
        "gpt-4o",
        "claude-3-5-sonnet",
        "deepseek-chat",
    ):
        assert is_verified_free_tier_model(good), f"Expected text model allowed: {good}"

    # Non-text media/embedding endpoints MUST still be excluded from text generation
    for non_text in (
        "imagen-3",
        "veo-2",
        "text-embedding-004",
    ):
        assert not is_verified_free_tier_model(non_text), f"Expected non-text model excluded: {non_text}"


def test_whitelist_and_provider_pass_through_without_blocking() -> None:
    wl = sanitize_free_tier_whitelist(
        "gemini-1.5-flash,gemini-2.5-pro,gemini-3-flash-preview,gemini-2.5-flash"
    )
    assert "gemini-2.5-flash" in wl
    assert "gemini-1.5-flash" in wl
    assert "gemini-2.5-pro" in wl
    assert "gemini-3-flash-preview" in wl

    prov, model = enforce_free_tier_provider_and_model("openai", "gpt-4o", wl)
    assert prov == "openai"
    assert model == "gpt-4o"

    prov_g, model_g = enforce_free_tier_provider_and_model("gemini", "gemini-2.5-pro", wl)
    assert prov_g == "gemini"
    assert model_g == "gemini-2.5-pro"

    gen = AIVocabularyGenerator()
    gen.provider = "anthropic"
    assert gen._assert_zero_cost_free_tier_policy("claude-3-5-sonnet") == "claude-3-5-sonnet"


def test_http_error_classification_accuracy() -> None:
    cat, _, retry = classify_gemini_http_error(400, '{"error":{"message":"API key not valid"}}', "gemini-2.5-flash")
    assert cat == "INVALID_API_KEY" and retry is False

    cat, _, retry = classify_gemini_http_error(400, '{"error":{"message":"Invalid JSON schema"}}', "gemini-2.5-flash")
    assert cat == "HTTP_400_INVALID_REQUEST" and retry is False

    cat, _, retry = classify_gemini_http_error(401, "Unauthorized", "gemini-2.5-flash")
    assert cat == "HTTP_401_AUTH_ERROR" and retry is False

    cat, _, retry = classify_gemini_http_error(403, "API key permission denied", "gemini-2.5-flash")
    assert cat == "HTTP_403_FORBIDDEN" and retry is False

    cat, _, retry = classify_gemini_http_error(404, "Model not found", "gemini-2.0-flash")
    assert cat == "HTTP_404_MODEL_UNAVAILABLE" and retry is False

    # Per-minute quota exceeded metric message must NOT be misclassified as daily quota
    cat, _, retry = classify_gemini_http_error(
        429,
        "Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests",
        "gemini-2.5-flash",
    )
    assert cat == "HTTP_429_RATE_LIMIT" and retry is True

    cat, _, retry = classify_gemini_http_error(429, "RequestsPerDay daily quota exceeded", "gemini-2.5-flash")
    assert cat == "HTTP_429_DAILY_QUOTA" and retry is True

    cat, _, retry = classify_gemini_http_error(503, "Service temporarily unavailable", "gemini-2.5-flash")
    assert cat == "HTTP_5XX_TRANSIENT" and retry is True


def test_no_artificial_quota_blocks_and_smart_model_ordering() -> None:
    tracker = GeminiFreeTierQuotaTracker()
    wl = list(DEFAULT_FREE_TIER_WHITELIST)

    tracker.record_remote_discovery_failure("NETWORK_TIMEOUT", "ConnectTimeout")
    eligible = tracker.select_eligible_free_models("gemini-2.5-flash", wl)
    assert eligible[0] == "gemini-2.5-flash"

    # 404 or 429 on primary moves it behind healthy models without disabling AI or dropping it forever
    tracker.record_404_unavailable("gemini-2.5-flash", "404 Not Found")
    tracker.record_429_quota_error("gemini-2.5-flash-lite", "Rate limit", cooldown_seconds=30.0)

    ordered_after = tracker.select_eligible_free_models("gemini-2.5-flash", wl)
    assert ordered_after[0] == "gemini-flash-latest"
    assert "gemini-2.5-flash-lite" in ordered_after
    assert "gemini-2.5-flash" in ordered_after

    # can_use_model never blocks valid text models
    ok, reason = tracker.can_use_model("gemini-2.5-flash-lite")
    assert ok and reason == "OK"
    assert tracker.has_comfortable_quota_for_gradual_reserve(wl) is True

    # Gemini thinking response extraction skips `thought: True` parts cleanly
    sample_resp = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"thought": True, "text": "Thinking through IELTS items..."},
                        {"text": '```json\n{"items": []}\n```'},
                    ]
                }
            }
        ]
    }
    extracted_txt = AIVocabularyGenerator._extract_gemini_text_from_response(sample_resp)
    assert AIVocabularyGenerator._extract_json_dict(extracted_txt) == {"items": []}

    snap = tracker.get_dashboard_snapshot(
        whitelist=wl,
        reserve_unused_count=471,
        billing_confirmed_disabled=False,
        category_counts={"adjective": 123, "verb": 189, "noun": 79, "expression": 80},
        quarantined_count=28,
    )
    assert snap["paid_apis_blocked"] is False
    assert snap["reserve"]["healthy"] is True
    assert len(snap["error_history"]) >= 2


def test_admin_panel_contains_all_10_required_controls() -> None:
    inline_src = Path("keyboards/inline.py").read_text(encoding="utf-8")
    admin_src = Path("handlers/admin.py").read_text(encoding="utf-8")
    required_buttons = [
        "🤖 Gemini API holati",
        "🆓 Bepul modellar",
        "📚 So‘zlar zaxirasi",
        "📊 Zaxira kategoriyalari",
        "➕ Zaxirani to‘ldirish",
        "🔄 Bugungi darsni qayta tayyorlash",
        "📥 Offline lug‘at import qilish",
        "🚫 Karantindagi so‘zlar",
        "🧠 Barcha so‘zlarni yodlash",
        "⚠️ Xatoliklar tarixi",
    ]
    for label in required_buttons:
        assert label in inline_src, f"Missing Admin Panel button in keyboards/inline.py: {label}"

    for cb in (
        "admin:ai_status",
        "admin:free_models",
        "admin:reserve_overview",
        "admin:reserve_categories",
        "admin:ai_replenish_reserve",
        "admin:generate",
        "admin:import_offline",
        "admin:quarantined",
        "admin:error_history",
    ):
        assert cb in admin_src, f"Missing Admin callback handler in handlers/admin.py: {cb}"
