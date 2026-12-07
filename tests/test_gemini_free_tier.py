"""
Automated Test Suite — Strict Gemini Free Tier Policy, Error Classification,
Zero-Cost Enforcement, and Truthful Monitoring (Section 17).
"""
import asyncio
from datetime import date
from pathlib import Path
import sys
import types

from services.gemini_free_tier_policy import (
    DEFAULT_FREE_TIER_WHITELIST,
    GeminiFreeTierQuotaTracker,
    PaidApiForbiddenError,
    classify_gemini_http_error,
    enforce_free_tier_provider_and_model,
    is_verified_free_tier_model,
    sanitize_free_tier_whitelist,
)
from services.ai_vocabulary_generator import AIVocabularyGenerator


def test_strict_free_tier_blocks_deprecated_preview_pro_and_paid_models() -> None:
    # Verified Free Tier models MUST pass
    for good in (
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "models/gemini-2.5-flash",
        "gemini-3-flash",
    ):
        assert is_verified_free_tier_model(good), f"Expected Free Tier model allowed: {good}"

    # Deprecated 1.0/1.5, preview/exp, Pro/Ultra, media, and paid providers MUST be blocked
    for bad in (
        "gemini-1.5-flash",
        "gemini-1.5-flash-8b",
        "gemini-1.0-pro",
        "gemini-2.5-pro",
        "gemini-2.5-flash-preview-05-20",
        "gemini-2.0-flash-exp",
        "gemini-ultra",
        "imagen-3",
        "veo-2",
        "text-embedding-004",
        "gpt-4o",
        "claude-3-5-sonnet",
        "deepseek-chat",
    ):
        assert not is_verified_free_tier_model(bad), f"Expected model blocked: {bad}"


def test_whitelist_sanitization_and_provider_enforcement() -> None:
    wl = sanitize_free_tier_whitelist(
        "gemini-1.5-flash,gemini-2.5-pro,gpt-4o,gemini-2.5-flash-preview,gemini-2.5-flash"
    )
    assert "gemini-2.5-flash" in wl
    assert "gemini-1.5-flash" not in wl
    assert "gemini-2.5-pro" not in wl
    assert "gpt-4o" not in wl

    prov, model = enforce_free_tier_provider_and_model("openai", "gpt-4o", wl)
    assert prov == "gemini"
    assert is_verified_free_tier_model(model)

    gen = AIVocabularyGenerator()
    gen.provider = "anthropic"
    try:
        gen._assert_zero_cost_free_tier_policy("gemini-2.5-flash")
        assert False, "Should have raised PaidApiForbiddenError for non-gemini provider"
    except PaidApiForbiddenError:
        pass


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

    cat, _, retry = classify_gemini_http_error(429, "Rate limit per minute exceeded", "gemini-2.5-flash")
    assert cat == "HTTP_429_RATE_LIMIT" and retry is False

    cat, _, retry = classify_gemini_http_error(429, "RequestsPerDay daily quota exceeded", "gemini-2.5-flash")
    assert cat == "HTTP_429_DAILY_QUOTA" and retry is False

    cat, _, retry = classify_gemini_http_error(503, "Service temporarily unavailable", "gemini-2.5-flash")
    assert cat == "HTTP_5XX_TRANSIENT" and retry is True


def test_missing_quota_not_treated_as_exhausted_and_truthful_dashboard() -> None:
    tracker = GeminiFreeTierQuotaTracker()
    wl = list(DEFAULT_FREE_TIER_WHITELIST)

    # Even if remote discovery hasn't run or failed with timeout, local verified models remain eligible
    tracker.record_remote_discovery_failure("NETWORK_TIMEOUT", "ConnectTimeout")
    eligible = tracker.select_eligible_free_models("gemini-2.5-flash", wl)
    assert "gemini-2.5-flash" in eligible

    # 404 on primary switches cleanly to next verified Free Tier model
    tracker.record_404_unavailable("gemini-2.5-flash", "404 Not Found")
    eligible_after_404 = tracker.select_eligible_free_models("gemini-2.5-flash", wl)
    assert "gemini-2.5-flash" not in eligible_after_404
    assert "gemini-2.5-flash-lite" in eligible_after_404

    # 429 puts only that model on cooldown and logs structured error history
    tracker.record_429_quota_error("gemini-2.5-flash-lite", "Rate limit", cooldown_seconds=120.0)
    ok_lite, reason_lite = tracker.can_use_model("gemini-2.5-flash-lite")
    assert not ok_lite and reason_lite == "COOLDOWN_429_QUOTA"

    # Truthful dashboard: never fabricates remote remaining quota; never claims billing verified unless confirmed
    snap = tracker.get_dashboard_snapshot(
        whitelist=wl,
        reserve_unused_count=471,
        billing_confirmed_disabled=False,
        category_counts={"adjective": 123, "verb": 189, "noun": 79, "expression": 80},
        quarantined_count=28,
    )
    assert "Unknown" in snap["remote_quota_remaining"]
    assert "unverified" in snap["billing_policy"].lower()
    assert snap["reserve"]["healthy"] is True
    assert snap["reserve"]["quarantined_count"] == 28
    assert len(snap["error_history"]) >= 2

    # When a category is empty, reserve MUST be flagged CRITICAL even if total >= 300
    snap_shortage = tracker.get_dashboard_snapshot(
        whitelist=wl,
        reserve_unused_count=350,
        category_counts={"adjective": 150, "verb": 150, "noun": 50, "expression": 0},
    )
    assert snap_shortage["reserve"]["status"] == "CRITICAL"
    assert "expression" in snap_shortage["reserve"]["missing_categories"]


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
