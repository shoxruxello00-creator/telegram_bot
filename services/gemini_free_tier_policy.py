import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
QUOTA_STATE_PATH = ROOT_DIR / "data" / ".gemini_free_tier_quota.json"

# ==============================================================================
# OFFICIAL GOOGLE AI STUDIO GEMINI FREE TIER MODELS (ZERO COST POLICY)
# - Strictly ONLY verified Google AI Studio Free Tier Flash / Flash-Lite models.
# - Deprecated 1.0 / 1.5 models, preview/experimental checkpoints, Pro/Ultra,
#   media/embedding models, and all non-Google/paid API providers are strictly blocked.
# - NOTE: Google AI Studio does NOT expose live remaining RPM/TPM/RPD quota via API.
#   Values below are conservative local safety guardrails, NEVER authoritative remote
#   remaining quota meters. Missing quota metadata is NEVER treated as quota exhaustion.
# ==============================================================================

OFFICIAL_GEMINI_FREE_TIER_SPECS: dict[str, dict[str, Any]] = {
    "gemini-2.5-flash": {
        "rpm": 10,
        "tpm": 250_000,
        "rpd": 250,
        "tier": "FREE_TIER",
        "description": "Gemini 2.5 Flash (Official Google AI Studio Free Tier)",
    },
    "gemini-2.5-flash-lite": {
        "rpm": 15,
        "tpm": 250_000,
        "rpd": 1000,
        "tier": "FREE_TIER",
        "description": "Gemini 2.5 Flash-Lite (Official Google AI Studio Free Tier)",
    },
    "gemini-flash-latest": {
        "rpm": 10,
        "tpm": 250_000,
        "rpd": 250,
        "tier": "FREE_TIER",
        "description": "Gemini Flash Latest Stable Alias (Official Free Tier)",
    },
    "gemini-flash-lite-latest": {
        "rpm": 15,
        "tpm": 250_000,
        "rpd": 1000,
        "tier": "FREE_TIER",
        "description": "Gemini Flash-Lite Latest Stable Alias (Official Free Tier)",
    },
    "gemini-2.0-flash": {
        "rpm": 15,
        "tpm": 1_000_000,
        "rpd": 1500,
        "tier": "FREE_TIER",
        "description": "Gemini 2.0 Flash (Official Free Tier Fallback)",
    },
    "gemini-2.0-flash-lite": {
        "rpm": 30,
        "tpm": 1_000_000,
        "rpd": 1500,
        "tier": "FREE_TIER",
        "description": "Gemini 2.0 Flash-Lite (Official Free Tier Lightweight)",
    },
    "gemini-3-flash": {
        "rpm": 10,
        "tpm": 250_000,
        "rpd": 250,
        "tier": "FREE_TIER",
        "description": "Gemini 3 Flash (Official Free Tier when live)",
    },
    "gemini-3-flash-lite": {
        "rpm": 15,
        "tpm": 250_000,
        "rpd": 1000,
        "tier": "FREE_TIER",
        "description": "Gemini 3 Flash-Lite (Official Free Tier when live)",
    },
}

DEFAULT_FREE_TIER_WHITELIST: tuple[str, ...] = (
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
)

# Strictly allow dynamic discovery ONLY for verified stable Free Tier Flash / Flash-Lite patterns
_DYNAMIC_FREE_FLASH_RE = re.compile(
    r"^gemini-(?:2\.0|2\.5|3(?:\.\d+)?)-flash(?:-lite)?(?:-\d{3})?$"
)

FORBIDDEN_MODEL_SUBSTRINGS: tuple[str, ...] = (
    "preview",
    "-exp",
    "experimental",
    "gemini-1.0",
    "gemini-1.5",
    "gemini-pro",
    "-pro",
    "ultra",
    "gpt-",
    "o1-",
    "o3-",
    "claude",
    "deepseek",
    "openai",
    "anthropic",
    "llama",
    "mixtral",
    "imagen",
    "veo",
    "tts",
    "audio",
    "embedding",
    "aqa",
    "bison",
    "gecko",
    "robotics",
    "computer-use",
    "deep-research",
    "live",
    "thinking",
    "learnlm",
    "tuning",
)

FORBIDDEN_PAID_PROVIDERS: set[str] = {
    "openai",
    "anthropic",
    "groq",
    "deepseek",
    "openrouter",
    "together",
    "cohere",
    "mistral",
    "azure",
    "bedrock",
    "vertex_paid",
    "vertex",
}


class PaidApiForbiddenError(RuntimeError):
    """Raised if any code attempts to invoke a paid model or paid API provider."""


class FreeTierQuotaExhaustedError(RuntimeError):
    """Raised when HTTP 429 or local RPM/TPM/RPD Free Tier quota is reached."""

    def __init__(self, message: str, is_daily_quota: bool = False) -> None:
        super().__init__(message)
        self.is_daily_quota = is_daily_quota


class GeminiConfigurationError(RuntimeError):
    """Raised on HTTP 400 / 401 / 403 / invalid API key (permanent config error; do NOT retry)."""

    def __init__(self, message: str, error_code: str = "CONFIG_ERROR", http_status: int | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status


class GeminiTransientError(RuntimeError):
    """Raised on HTTP 500/502/503/504 or network timeouts (eligible for bounded backoff)."""

    def __init__(self, message: str, error_code: str = "TRANSIENT_ERROR", http_status: int | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status


class NoVerifiedFreeModelAvailableError(RuntimeError):
    """Raised when no verified Free Tier model is currently usable."""


def normalize_gemini_model_name(raw_model: str) -> str:
    cleaned = (raw_model or "").strip().lower()
    if cleaned.startswith("models/"):
        cleaned = cleaned.split("models/", 1)[1].strip()
    return cleaned


def is_verified_free_tier_model(model_name: str, allow_dynamic_verified: bool = True) -> bool:
    """
    Strictly verify that `model_name`:
    1. Does NOT contain any deprecated (1.0/1.5), preview, experimental, pro/ultra,
       media, embedding, or paid-provider substring.
    2. Is either in `OFFICIAL_GEMINI_FREE_TIER_SPECS` or matches a strict verified
       stable Flash / Flash-Lite Free Tier pattern discovered from `/v1beta/models`.
    """
    norm = normalize_gemini_model_name(model_name)
    if not norm:
        return False
    for forbidden in FORBIDDEN_MODEL_SUBSTRINGS:
        if forbidden in norm:
            return False
    if norm in OFFICIAL_GEMINI_FREE_TIER_SPECS:
        return True
    if allow_dynamic_verified and _DYNAMIC_FREE_FLASH_RE.match(norm):
        return True
    return False


def get_free_tier_spec(model_name: str) -> dict[str, Any]:
    norm = normalize_gemini_model_name(model_name)
    if norm in OFFICIAL_GEMINI_FREE_TIER_SPECS:
        return OFFICIAL_GEMINI_FREE_TIER_SPECS[norm]
    is_lite = "lite" in norm
    return {
        "rpm": 15 if is_lite else 10,
        "tpm": 250_000,
        "rpd": 1000 if is_lite else 250,
        "tier": "FREE_TIER",
        "description": f"{norm} (Dynamically Verified Free Tier Flash)",
    }


def classify_gemini_http_error(
    status_code: int,
    response_text: str = "",
    model_name: str = "",
) -> tuple[str, str, bool]:
    """
    Accurately classify Gemini API HTTP error codes without confusing
    invalid keys, 403 permissions, 404 model IDs, 429 rate limits, or 5xx outages.
    Returns `(error_category, human_summary, is_retryable)`.
    """
    body_low = (response_text or "").lower()
    snippet = (response_text or "").strip().replace("\n", " ")[:180]

    if status_code == 400:
        if "api key not valid" in body_low or "api_key_invalid" in body_low:
            return (
                "INVALID_API_KEY",
                f"HTTP 400 Invalid Gemini API key: {snippet}",
                False,
            )
        return (
            "HTTP_400_INVALID_REQUEST",
            f"HTTP 400 Bad Request on {model_name}: {snippet}",
            False,
        )

    if status_code == 401:
        return (
            "HTTP_401_AUTH_ERROR",
            f"HTTP 401 Unauthorized / Invalid API Key: {snippet}",
            False,
        )

    if status_code == 403:
        if "api key" in body_low or "permission" in body_low or "disabled" in body_low:
            return (
                "HTTP_403_FORBIDDEN",
                f"HTTP 403 Forbidden (API key permissions or region/project restriction): {snippet}",
                False,
            )
        return (
            "HTTP_403_FORBIDDEN",
            f"HTTP 403 Forbidden on {model_name}: {snippet}",
            False,
        )

    if status_code == 404:
        return (
            "HTTP_404_MODEL_UNAVAILABLE",
            f"HTTP 404 Model '{model_name}' not found or unsupported for generateContent",
            False,
        )

    if status_code == 429:
        is_daily = any(
            tok in body_low
            for tok in ("per day", "daily", "rpd", "requestsperday", "quota exceeded for metric")
        )
        cat = "HTTP_429_DAILY_QUOTA" if is_daily else "HTTP_429_RATE_LIMIT"
        return (
            cat,
            f"HTTP 429 {'Daily Quota' if is_daily else 'Rate Limit'} on {model_name}: {snippet}",
            False,
        )

    if 500 <= status_code <= 599:
        return (
            "HTTP_5XX_TRANSIENT",
            f"HTTP {status_code} Google API temporary outage on {model_name}: {snippet}",
            True,
        )

    return (
        f"HTTP_{status_code}_ERROR",
        f"HTTP {status_code} on {model_name}: {snippet}",
        False,
    )


def sanitize_free_tier_whitelist(raw_csv_or_list: str | list[str] | None) -> list[str]:
    """
    Parse a configurable model whitelist from environment/config and keep ONLY
    currently verified Free Tier models. Strips deprecated 1.5, preview, and paid models.
    """
    if isinstance(raw_csv_or_list, str):
        candidates = [x.strip() for x in raw_csv_or_list.split(",") if x.strip()]
    elif isinstance(raw_csv_or_list, (list, tuple)):
        candidates = [str(x).strip() for x in raw_csv_or_list if str(x).strip()]
    else:
        candidates = list(DEFAULT_FREE_TIER_WHITELIST)

    verified: list[str] = []
    for cand in candidates:
        norm = normalize_gemini_model_name(cand)
        if is_verified_free_tier_model(norm) and norm not in verified:
            verified.append(norm)

    # Always ensure current verified Free Tier fallbacks exist if user's env had legacy IDs
    for default_m in DEFAULT_FREE_TIER_WHITELIST:
        if default_m not in verified:
            verified.append(default_m)
    return verified


def enforce_free_tier_provider_and_model(
    raw_provider: str,
    raw_model: str,
    whitelist: list[str] | None = None,
) -> tuple[str, str]:
    """
    Ensure provider is ALWAYS 'gemini' and model is ALWAYS a verified Free Tier model.
    Never switches to paid providers or unverified/deprecated models.
    """
    allowed_list = whitelist or list(DEFAULT_FREE_TIER_WHITELIST)
    prov = (raw_provider or "gemini").strip().lower()
    if prov != "gemini":
        logger.warning(
            "STRICT FREE TIER POLICY: Blocked non-Gemini provider '%s'. Enforcing 'gemini' Free Tier.",
            prov,
        )
        prov = "gemini"

    norm_model = normalize_gemini_model_name(raw_model)
    if norm_model in allowed_list and is_verified_free_tier_model(norm_model):
        return prov, norm_model

    fallback_free = allowed_list[0] if allowed_list else "gemini-2.5-flash"
    if norm_model:
        logger.warning(
            "STRICT FREE TIER POLICY: Model '%s' is deprecated, preview, or not in Free Tier whitelist. "
            "Selecting verified Free Tier model '%s'.",
            raw_model,
            fallback_free,
        )
    return prov, fallback_free


@dataclass
class ModelWindowEvent:
    timestamp: float
    tokens: int


class GeminiFreeTierQuotaTracker:
    """
    Tracks local observed Gemini Free Tier usage, 404 model unavailability,
    429 cooldowns, remote `/v1beta/models` discovery results, and structured error history.

    IMPORTANT DESIGN GUARANTEE:
    - Missing or unavailable remote quota metadata is NEVER treated as quota exhausted.
    - Remote `/v1beta/models` discovery failure NEVER wipes the verified Free Tier whitelist.
    - Never fabricates remote remaining quota numbers.
    """

    MAX_ERROR_LOG_ENTRIES = 50

    def __init__(self) -> None:
        self._window_events: dict[str, list[ModelWindowEvent]] = {}
        self._unavailable_404_models: set[str] = set()
        self._cooldown_429_until: dict[str, float] = {}
        self._remote_verified_models: set[str] | None = None
        self._remote_discovered_all_count: int = 0
        self._remote_verified_at: float = 0.0
        self._remote_discovery_status: str = "NOT_CHECKED"
        self._remote_discovery_error: str | None = None
        self._ai_temporarily_disabled: bool = False
        self._ai_disabled_reason: str | None = None
        self._api_key_invalid: bool = False
        self._active_model: str = DEFAULT_FREE_TIER_WHITELIST[0]
        self._state = self._load_daily_state()

    def _today_key(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _new_daily_state(self, today: str, preserve_logs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "date": today,
            "total_requests": 0,
            "successful_requests": 0,
            "total_tokens": 0,
            "errors_400_401_403": 0,
            "errors_404": 0,
            "errors_429": 0,
            "errors_5xx_network": 0,
            "errors_validation": 0,
            "errors_other": 0,
            "reserve_fallbacks": 0,
            "offline_fallbacks": 0,
            "last_error": None,
            "last_error_category": None,
            "last_error_at": None,
            "error_history": (preserve_logs or [])[-self.MAX_ERROR_LOG_ENTRIES :],
            "models": {},
        }

    def _load_daily_state(self) -> dict[str, Any]:
        today = self._today_key()
        if QUOTA_STATE_PATH.exists():
            try:
                loaded = json.loads(QUOTA_STATE_PATH.read_text(encoding="utf-8"))
                if loaded.get("date") == today:
                    base = self._new_daily_state(today)
                    base.update(loaded)
                    if not isinstance(base.get("error_history"), list):
                        base["error_history"] = []
                    return base
                prev_logs = loaded.get("error_history", [])
                self._cooldown_429_until.clear()
                self._unavailable_404_models.clear()
                self._ai_temporarily_disabled = False
                self._ai_disabled_reason = None
                return self._new_daily_state(
                    today, preserve_logs=prev_logs if isinstance(prev_logs, list) else []
                )
            except Exception:
                pass
        return self._new_daily_state(today)

    def _ensure_today(self) -> None:
        today = self._today_key()
        if self._state.get("date") != today:
            prev_logs = self._state.get("error_history", [])
            self._state = self._new_daily_state(
                today, preserve_logs=prev_logs if isinstance(prev_logs, list) else []
            )
            self._cooldown_429_until.clear()
            self._unavailable_404_models.clear()
            self._ai_temporarily_disabled = False
            self._ai_disabled_reason = None
            self._save_daily_state()

    def _save_daily_state(self) -> None:
        try:
            QUOTA_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            QUOTA_STATE_PATH.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.debug("Could not persist quota state: %s", exc)

    def _append_error_history(
        self,
        category: str,
        message: str,
        model_name: str = "",
        http_status: int | None = None,
    ) -> None:
        self._ensure_today()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        entry = {
            "timestamp": now_iso,
            "category": category,
            "model": model_name or self._active_model,
            "http_status": http_status,
            "message": str(message)[:240],
        }
        hist = self._state.setdefault("error_history", [])
        hist.append(entry)
        if len(hist) > self.MAX_ERROR_LOG_ENTRIES:
            self._state["error_history"] = hist[-self.MAX_ERROR_LOG_ENTRIES :]
        self._state["last_error"] = str(message)[:240]
        self._state["last_error_category"] = category
        self._state["last_error_at"] = now_iso

    def get_error_history(self, limit: int = 15) -> list[dict[str, Any]]:
        self._ensure_today()
        hist = list(self._state.get("error_history", []))
        return list(reversed(hist[-limit:]))

    def _get_model_daily_dict(self, model_name: str) -> dict[str, Any]:
        self._ensure_today()
        models_map = self._state.setdefault("models", {})
        return models_map.setdefault(
            model_name,
            {
                "requests_today": 0,
                "successful_today": 0,
                "tokens_today": 0,
                "errors_404": 0,
                "errors_429": 0,
                "errors_other": 0,
            },
        )

    def _prune_minute_window(
        self, model_name: str, now: float | None = None
    ) -> list[ModelWindowEvent]:
        ts = now if now is not None else time.time()
        cutoff = ts - 60.0
        events = [
            e for e in self._window_events.get(model_name, []) if e.timestamp > cutoff
        ]
        self._window_events[model_name] = events
        return events

    def get_model_window_usage(
        self, model_name: str, now: float | None = None
    ) -> tuple[int, int]:
        """Return (local_rpm_observed, local_tpm_observed) in the trailing 60s window."""
        events = self._prune_minute_window(model_name, now)
        rpm_used = len(events)
        tpm_used = sum(e.tokens for e in events)
        return rpm_used, tpm_used

    def can_use_model(
        self,
        model_name: str,
        estimated_tokens: int = 2500,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """
        Check whether `model_name` can be invoked under Strict Gemini Free Tier policy:
        1. Must be a verified Free Tier model (never paid/deprecated/preview).
        2. Must not have returned 404 in this cycle.
        3. Must not be in an active 429 cooldown window.
        4. If remote discovery succeeded AND found verified Free Tier models, prefer
           models confirmed present on `/v1beta/models`. (If discovery failed or returned
           empty due to transient error, NEVER block verified local whitelist!)
        5. Local safety guardrails for RPM/TPM/RPD.
        """
        norm = normalize_gemini_model_name(model_name)
        if not is_verified_free_tier_model(norm):
            return False, "NOT_IN_FREE_TIER_WHITELIST"

        if self._api_key_invalid:
            return False, "INVALID_API_KEY"

        if norm in self._unavailable_404_models:
            return False, "MODEL_404_UNAVAILABLE"

        if (
            self._remote_verified_models is not None
            and len(self._remote_verified_models) > 0
            and norm not in self._remote_verified_models
        ):
            return False, "NOT_AVAILABLE_IN_REMOTE_LIST"

        ts = now if now is not None else time.time()
        cooldown_until = self._cooldown_429_until.get(norm, 0.0)
        if cooldown_until > ts:
            return False, "COOLDOWN_429_QUOTA"

        specs = get_free_tier_spec(norm)
        m_daily = self._get_model_daily_dict(norm)
        if int(m_daily["requests_today"]) >= int(specs["rpd"]):
            return False, "LOCAL_RPD_GUARD_REACHED"

        rpm_used, tpm_used = self.get_model_window_usage(norm, ts)
        if rpm_used >= int(specs["rpm"]):
            return False, "LOCAL_RPM_GUARD_REACHED"
        if tpm_used + estimated_tokens > int(specs["tpm"]):
            return False, "LOCAL_TPM_GUARD_REACHED"

        return True, "OK"

    def select_eligible_free_models(
        self,
        preferred_model: str,
        whitelist: list[str],
        estimated_tokens: int = 2500,
    ) -> list[str]:
        """
        Return ordered list of verified Free Tier models eligible for a request.
        Merges configured whitelist with any dynamically verified Free Tier models
        discovered via `/v1beta/models`.
        """
        ordered: list[str] = []
        pref = normalize_gemini_model_name(preferred_model)
        if pref and is_verified_free_tier_model(pref):
            ordered.append(pref)
        for m in whitelist:
            norm = normalize_gemini_model_name(m)
            if is_verified_free_tier_model(norm) and norm not in ordered:
                ordered.append(norm)
        if self._remote_verified_models:
            for rm in sorted(self._remote_verified_models):
                if is_verified_free_tier_model(rm) and rm not in ordered:
                    ordered.append(rm)

        eligible: list[str] = []
        for m in ordered:
            ok, _ = self.can_use_model(m, estimated_tokens=estimated_tokens)
            if ok:
                eligible.append(m)

        if eligible:
            self._active_model = eligible[0]
            self._ai_temporarily_disabled = False
            self._ai_disabled_reason = None
        return eligible

    def diagnose_unavailability(self, whitelist: list[str]) -> str:
        """
        Return a precise, truthful diagnostic reason explaining WHY no model is eligible
        (never blindly blaming RPM/TPM/RPD quota when the real cause is 404 or invalid key).
        """
        if self._api_key_invalid:
            return "Gemini API key is invalid or unauthorized (HTTP 400/401/403). Check GEMINI_API_KEY."
        reasons: list[str] = []
        for m in whitelist:
            ok, why = self.can_use_model(m)
            if not ok:
                reasons.append(f"{m}: {why}")
        if self._remote_discovery_error:
            reasons.append(f"Discovery: {self._remote_discovery_error}")
        if not reasons:
            return "No verified Free Tier models configured in whitelist."
        return "; ".join(reasons[:6])

    def record_request_start(self, model_name: str, estimated_tokens: int = 1200) -> None:
        norm = normalize_gemini_model_name(model_name)
        self._ensure_today()
        self._active_model = norm
        self._state["total_requests"] = int(self._state.get("total_requests", 0)) + 1
        m_daily = self._get_model_daily_dict(norm)
        m_daily["requests_today"] = int(m_daily.get("requests_today", 0)) + 1
        self._window_events.setdefault(norm, []).append(
            ModelWindowEvent(timestamp=time.time(), tokens=estimated_tokens)
        )
        self._save_daily_state()

    def record_request_success(self, model_name: str, actual_tokens: int = 2000) -> None:
        norm = normalize_gemini_model_name(model_name)
        self._ensure_today()
        self._active_model = norm
        self._api_key_invalid = False
        self._ai_temporarily_disabled = False
        self._ai_disabled_reason = None
        self._state["successful_requests"] = (
            int(self._state.get("successful_requests", 0)) + 1
        )
        self._state["total_tokens"] = (
            int(self._state.get("total_tokens", 0)) + actual_tokens
        )
        m_daily = self._get_model_daily_dict(norm)
        m_daily["successful_today"] = int(m_daily.get("successful_today", 0)) + 1
        m_daily["tokens_today"] = int(m_daily.get("tokens_today", 0)) + actual_tokens
        events = self._window_events.get(norm, [])
        if events:
            events[-1].tokens = actual_tokens
        self._save_daily_state()

    def record_404_unavailable(self, model_name: str, err_msg: str = "") -> None:
        norm = normalize_gemini_model_name(model_name)
        self._ensure_today()
        self._unavailable_404_models.add(norm)
        self._state["errors_404"] = int(self._state.get("errors_404", 0)) + 1
        m_daily = self._get_model_daily_dict(norm)
        m_daily["errors_404"] = int(m_daily.get("errors_404", 0)) + 1
        self._append_error_history(
            category="HTTP_404_MODEL_UNAVAILABLE",
            message=err_msg or f"HTTP 404 Model Not Found ({norm})",
            model_name=norm,
            http_status=404,
        )
        self._save_daily_state()

    def record_429_quota_error(
        self,
        model_name: str,
        err_msg: str = "",
        cooldown_seconds: float | None = None,
        is_daily_quota: bool = False,
    ) -> None:
        norm = normalize_gemini_model_name(model_name)
        self._ensure_today()
        # Shorter cooldown for per-minute rate limits (120s), longer for daily quota (3600s)
        cd = cooldown_seconds if cooldown_seconds is not None else (3600.0 if is_daily_quota else 120.0)
        self._cooldown_429_until[norm] = time.time() + cd
        self._state["errors_429"] = int(self._state.get("errors_429", 0)) + 1
        m_daily = self._get_model_daily_dict(norm)
        m_daily["errors_429"] = int(m_daily.get("errors_429", 0)) + 1
        self._append_error_history(
            category="HTTP_429_DAILY_QUOTA" if is_daily_quota else "HTTP_429_RATE_LIMIT",
            message=err_msg or f"HTTP 429 Quota Reached ({norm})",
            model_name=norm,
            http_status=429,
        )
        self._save_daily_state()

    def record_auth_or_config_error(
        self,
        model_name: str,
        category: str,
        err_msg: str,
        http_status: int | None = None,
    ) -> None:
        norm = normalize_gemini_model_name(model_name)
        self._ensure_today()
        if category in {"INVALID_API_KEY", "HTTP_401_AUTH_ERROR"}:
            self._api_key_invalid = True
        self._state["errors_400_401_403"] = (
            int(self._state.get("errors_400_401_403", 0)) + 1
        )
        m_daily = self._get_model_daily_dict(norm)
        m_daily["errors_other"] = int(m_daily.get("errors_other", 0)) + 1
        self._append_error_history(
            category=category,
            message=err_msg,
            model_name=norm,
            http_status=http_status,
        )
        self._save_daily_state()

    def record_transient_or_network_error(
        self,
        model_name: str,
        category: str,
        err_msg: str,
        http_status: int | None = None,
    ) -> None:
        norm = normalize_gemini_model_name(model_name)
        self._ensure_today()
        self._state["errors_5xx_network"] = (
            int(self._state.get("errors_5xx_network", 0)) + 1
        )
        m_daily = self._get_model_daily_dict(norm)
        m_daily["errors_other"] = int(m_daily.get("errors_other", 0)) + 1
        self._append_error_history(
            category=category,
            message=err_msg,
            model_name=norm,
            http_status=http_status,
        )
        self._save_daily_state()

    def record_other_error(
        self,
        model_name: str,
        err_msg: str,
        is_validation: bool = False,
        category: str | None = None,
    ) -> None:
        norm = normalize_gemini_model_name(model_name)
        self._ensure_today()
        if is_validation:
            self._state["errors_validation"] = (
                int(self._state.get("errors_validation", 0)) + 1
            )
            cat = category or "VALIDATION_ERROR"
        else:
            self._state["errors_other"] = int(self._state.get("errors_other", 0)) + 1
            m_daily = self._get_model_daily_dict(norm)
            m_daily["errors_other"] = int(m_daily.get("errors_other", 0)) + 1
            cat = category or "OTHER_ERROR"
        self._append_error_history(category=cat, message=err_msg, model_name=norm)
        self._save_daily_state()

    def record_reserve_fallback(self) -> None:
        self._ensure_today()
        self._state["reserve_fallbacks"] = (
            int(self._state.get("reserve_fallbacks", 0)) + 1
        )
        self._save_daily_state()

    def record_offline_fallback(self) -> None:
        self._ensure_today()
        self._state["offline_fallbacks"] = (
            int(self._state.get("offline_fallbacks", 0)) + 1
        )
        self._save_daily_state()

    def mark_ai_temporarily_disabled(self, reason: str, category: str = "AI_DISABLED") -> None:
        self._ai_temporarily_disabled = True
        self._ai_disabled_reason = reason
        self._append_error_history(category=category, message=reason, model_name=self._active_model)
        self._save_daily_state()

    def reset_transient_blocks_for_retry(self) -> None:
        """Allow manual admin re-discovery without wiping daily counters."""
        self._unavailable_404_models.clear()
        self._remote_verified_at = 0.0
        self._api_key_invalid = False
        self._ai_temporarily_disabled = False
        self._ai_disabled_reason = None

    def set_remote_verified_models(
        self,
        available_free_models: set[str],
        total_remote_models: int = 0,
    ) -> None:
        self._remote_verified_models = set(available_free_models)
        self._remote_discovered_all_count = total_remote_models
        self._remote_verified_at = time.time()
        self._remote_discovery_status = (
            "VERIFIED" if available_free_models else "NO_FREE_MODELS_IN_REMOTE_LIST"
        )
        self._remote_discovery_error = None
        if available_free_models:
            self._api_key_invalid = False

    def record_remote_discovery_failure(self, category: str, err_msg: str, http_status: int | None = None) -> None:
        self._remote_verified_at = time.time()
        self._remote_discovery_status = category
        self._remote_discovery_error = err_msg[:200]
        if category in {"INVALID_API_KEY", "HTTP_401_AUTH_ERROR"}:
            self._api_key_invalid = True
        self._append_error_history(
            category=category,
            message=f"ListModels check failed: {err_msg}",
            model_name="listModels",
            http_status=http_status,
        )
        self._save_daily_state()

    def needs_remote_model_verification(self) -> bool:
        return (
            self._remote_verified_models is None
            or (time.time() - self._remote_verified_at) > 21600
        )

    def has_comfortable_quota_for_gradual_reserve(self, whitelist: list[str]) -> bool:
        """
        Replenish reserve gradually within Free Tier limits only when an eligible
        Free Tier model has no active 429 cooldown and has not exceeded 40% of its
        local daily safety guardrail.
        """
        self._ensure_today()
        if self._api_key_invalid:
            return False
        now = time.time()
        for m in whitelist:
            ok, _ = self.can_use_model(m, estimated_tokens=3000, now=now)
            if not ok:
                continue
            specs = get_free_tier_spec(m)
            m_daily = self._get_model_daily_dict(m)
            if int(m_daily["requests_today"]) < int(specs["rpd"] * 0.4):
                return True
        return False

    def get_dashboard_snapshot(
        self,
        whitelist: list[str],
        reserve_unused_count: int = 0,
        reserve_target_min: int = 300,
        reserve_target_max: int = 1000,
        billing_confirmed_disabled: bool = False,
        category_counts: dict[str, int] | None = None,
        quarantined_count: int = 0,
    ) -> dict[str, Any]:
        """
        Return truthful live status for the Admin Panel.
        - NEVER fabricates remote remaining quota numbers: marks remote quota as 'Unknown'.
        - NEVER claims billing is disabled unless explicitly confirmed.
        """
        self._ensure_today()
        now = time.time()
        all_candidates = list(whitelist)
        if self._remote_verified_models:
            for rm in sorted(self._remote_verified_models):
                if rm not in all_candidates and is_verified_free_tier_model(rm):
                    all_candidates.append(rm)

        models_report: list[dict[str, Any]] = []
        eligible_models: list[str] = []

        for m in all_candidates:
            norm = normalize_gemini_model_name(m)
            if not is_verified_free_tier_model(norm):
                continue
            specs = get_free_tier_spec(norm)
            m_daily = self._get_model_daily_dict(norm)
            rpm_used, tpm_used = self.get_model_window_usage(norm, now)
            ok, reason = self.can_use_model(norm, now=now)
            if ok:
                eligible_models.append(norm)

            rpd_used = int(m_daily["requests_today"])
            status = "AVAILABLE"
            if norm in self._unavailable_404_models:
                status = "UNAVAILABLE_404"
            elif self._cooldown_429_until.get(norm, 0.0) > now:
                status = "COOLDOWN_429"
            elif not ok:
                status = reason

            models_report.append(
                {
                    "model": norm,
                    "description": specs["description"],
                    "status": status,
                    "remote_verified": bool(
                        self._remote_verified_models and norm in self._remote_verified_models
                    ),
                    "local_requests_today": rpd_used,
                    "rpd_used": rpd_used,
                    "rpd_limit": int(specs["rpd"]),
                    "rpd_remaining": "Unknown (Google API does not expose live quota)",
                    "rpm_used": rpm_used,
                    "rpm_limit": int(specs["rpm"]),
                    "tpm_used": tpm_used,
                    "tpm_limit": int(specs["tpm"]),
                    "errors_404": int(m_daily["errors_404"]),
                    "errors_429": int(m_daily["errors_429"]),
                }
            )

        active_model = eligible_models[0] if eligible_models else self._active_model
        active_info = next(
            (x for x in models_report if x["model"] == active_model),
            models_report[0] if models_report else None,
        )

        cat_counts = category_counts or {}
        missing_categories = [
            c for c in ("adjective", "verb", "noun", "expression") if cat_counts.get(c, 0) <= 0
        ]
        reserve_status = "HEALTHY"
        if reserve_unused_count < 100 or missing_categories:
            reserve_status = "CRITICAL"
        elif reserve_unused_count < reserve_target_min:
            reserve_status = "LOW"

        billing_label = (
            "Free Tier Only (Billing disabled confirmed by operator)"
            if billing_confirmed_disabled
            else "Free Tier Only in code (Billing status unverified remotely — confirm disabled in Google AI Studio)"
        )

        return {
            "date": self._state["date"],
            "provider": "Google Gemini API (Free Tier Only)",
            "billing_policy": billing_label,
            "billing_confirmed_disabled": billing_confirmed_disabled,
            "paid_apis_blocked": True,
            "api_key_invalid": self._api_key_invalid,
            "active_model": active_model,
            "eligible_models": eligible_models,
            "remote_discovery_status": self._remote_discovery_status,
            "remote_discovery_error": self._remote_discovery_error,
            "remote_verified_models": sorted(self._remote_verified_models or set()),
            "ai_temporarily_disabled": self._ai_temporarily_disabled or not bool(eligible_models),
            "ai_disabled_reason": self._ai_disabled_reason
            or (None if eligible_models else self.diagnose_unavailability(whitelist)),
            "total_requests_today": int(self._state.get("total_requests", 0)),
            "successful_requests_today": int(self._state.get("successful_requests", 0)),
            "total_tokens_today": int(self._state.get("total_tokens", 0)),
            "remote_quota_remaining": "Unknown (not exposed by Google AI Studio API)",
            "errors": {
                "errors_400_401_403": int(self._state.get("errors_400_401_403", 0)),
                "errors_404": int(self._state.get("errors_404", 0)),
                "errors_429": int(self._state.get("errors_429", 0)),
                "errors_5xx_network": int(self._state.get("errors_5xx_network", 0)),
                "errors_validation": int(self._state.get("errors_validation", 0)),
                "errors_other": int(self._state.get("errors_other", 0)),
                "last_error": self._state.get("last_error"),
                "last_error_category": self._state.get("last_error_category"),
                "last_error_at": self._state.get("last_error_at"),
            },
            "error_history": self.get_error_history(limit=15),
            "reserve": {
                "unused_count": reserve_unused_count,
                "target_min": reserve_target_min,
                "target_max": reserve_target_max,
                "critical_threshold": 100,
                "status": reserve_status,
                "healthy": reserve_status == "HEALTHY",
                "category_counts": cat_counts,
                "missing_categories": missing_categories,
                "quarantined_count": quarantined_count,
                "fallbacks_today": int(self._state.get("reserve_fallbacks", 0)),
                "offline_fallbacks_today": int(self._state.get("offline_fallbacks", 0)),
            },
            "active_model_quota": {
                "local_requests_today": active_info["local_requests_today"] if active_info else 0,
                "rpd_used": active_info["rpd_used"] if active_info else 0,
                "rpd_limit": active_info["rpd_limit"] if active_info else 0,
                "rpd_remaining": "Unknown (local guard only)",
                "rpm_used": active_info["rpm_used"] if active_info else 0,
                "rpm_limit": active_info["rpm_limit"] if active_info else 0,
                "tpm_used": active_info["tpm_used"] if active_info else 0,
                "tpm_limit": active_info["tpm_limit"] if active_info else 0,
            },
            "models": models_report,
        }


gemini_quota_tracker = GeminiFreeTierQuotaTracker()
