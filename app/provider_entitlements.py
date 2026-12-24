"""Account-attested, fail-closed free-quota checks for media generation.

The operator must verify the exact model's current account quota and cost in the
provider's official console, then set the corresponding environment variables.
Missing, stale or incomplete evidence blocks generation. This is an attestation,
not an automatic provider quota API.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

MAX_EVIDENCE_AGE = timedelta(minutes=30)

# Paid-only media routes are permanently disabled in the $0 studio mode.
# Environment evidence, feature flags, and request payloads cannot override this.
PAID_ONLY_PROVIDER_PREFIXES = frozenset({"GEMINI_IMAGE", "GEMINI_LYRIA", "GEMINI_OMNI"})
PAID_ONLY_MODELS = frozenset({
    "gemini-3.1-flash-lite-image",
    "lyria-3.5",
    "gemini-omni-1.2-flash",
})
PAID_ONLY_MODEL_MARKERS = ("lyria", "gemini-omni", "flash-lite-image")


def is_paid_only_model(prefix: str, model: str) -> bool:
    """Return True for media models that must never run in $0 mode."""
    normalized_prefix = (prefix or "").strip().upper()
    normalized_model = (model or "").strip().lower()
    return (
        normalized_prefix in PAID_ONLY_PROVIDER_PREFIXES
        or normalized_model in PAID_ONLY_MODELS
        or any(marker in normalized_model for marker in PAID_ONLY_MODEL_MARKERS)
    )


class ProviderExecutionBlocked(RuntimeError):
    """Raised before a media provider request when $0 eligibility is not proven."""


def _env(prefix: str, suffix: str) -> str:
    """Read one evidence field from the single JSON secret or legacy per-prefix env vars."""
    raw_json = os.getenv("MEDIA_FREE_QUOTA_EVIDENCE_JSON", "").strip()
    if raw_json:
        try:
            payload = json.loads(raw_json)
            entry = payload.get(prefix, {}) if isinstance(payload, dict) else {}
            if not isinstance(entry, dict):
                return ""
            field_map = {
                "FREE_QUOTA_VERIFIED": "verified",
                "FREE_QUOTA_REMAINING": "remaining_units",
                "FREE_QUOTA_COST_USD": "cost_usd",
                "FREE_QUOTA_CHECKED_AT": "checked_at",
                "FREE_QUOTA_SOURCE": "source",
                "FREE_QUOTA_MODELS": "models",
            }
            value = entry.get(field_map.get(suffix, suffix), "")
            if isinstance(value, (list, tuple)):
                return ",".join(str(item) for item in value)
            return str(value).strip() if value is not None else ""
        except (TypeError, ValueError, json.JSONDecodeError):
            return ""
    return os.getenv(f"{prefix}_{suffix}", "").strip()


def _source_is_official(prefix: str, source: str) -> bool:
    parsed = urlparse(source)
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    allowed = {
        "GEMINI_TEXT": {"aistudio.google.com", "ai.google.dev", "console.cloud.google.com", "cloud.google.com"},
        "GEMINI_IMAGE": {"aistudio.google.com", "ai.google.dev", "console.cloud.google.com", "cloud.google.com"},
        "GEMINI_TTS": {"aistudio.google.com", "ai.google.dev", "console.cloud.google.com", "cloud.google.com"},
        "GEMINI_LYRIA": {"aistudio.google.com", "ai.google.dev", "console.cloud.google.com", "cloud.google.com"},
        "GEMINI_OMNI": {"aistudio.google.com", "ai.google.dev", "console.cloud.google.com", "cloud.google.com"},
        "POLLINATIONS_IMAGE": {"pollinations.ai", "www.pollinations.ai"},
        "KAGGLE_GPU": {"kaggle.com", "www.kaggle.com"},
        "GITHUB_ACTIONS": {"github.com", "docs.github.com"},
    }
    return host in allowed.get(prefix, set())


def free_quota_status(prefix: str, model: str, *, now: datetime | None = None) -> dict:
    """Return a safe diagnostic snapshot without exposing values or secrets."""
    if is_paid_only_model(prefix, model):
        return {
            "provider_prefix": prefix,
            "model": model,
            "verified": False,
            "remaining_positive": False,
            "zero_cost": False,
            "checked_at": None,
            "source_configured": False,
            "blocked_paid_model": True,
            "reasons": ["המודל בתשלום בלבד וחסום קבוע במסלול $0; לא ניתן לאשר אותו כחינמי."],
        }
    reasons: list[str] = []
    verified = _env(prefix, "FREE_QUOTA_VERIFIED").lower() == "true"
    if not verified:
        reasons.append("לא סומנה מכסה חינמית מאומתת בחשבון.")
    try:
        remaining = float(_env(prefix, "FREE_QUOTA_REMAINING"))
        if not math.isfinite(remaining) or remaining <= 0:
            reasons.append("המכסה הזמינה חסרה, הסתיימה או אינה מספר סופי.")
    except (TypeError, ValueError):
        remaining = 0.0
        reasons.append("חסרה יתרת מכסה מספרית.")
    try:
        cost = float(_env(prefix, "FREE_QUOTA_COST_USD"))
        if cost != 0.0:
            reasons.append("העלות אינה אפס.")
    except (TypeError, ValueError):
        cost = None
        reasons.append("חסרה הצהרת עלות מדויקת של $0.00.")
    checked_raw = _env(prefix, "FREE_QUOTA_CHECKED_AT")
    checked_at = None
    try:
        checked_at = datetime.fromisoformat(checked_raw.replace("Z", "+00:00"))
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        if current - checked_at > MAX_EVIDENCE_AGE or checked_at > current + timedelta(minutes=2):
            reasons.append("בדיקת המכסה ישנה מ-30 דקות או שהתאריך בעתיד.")
    except (TypeError, ValueError):
        reasons.append("חסר מועד בדיקת מכסה תקין.")
    source = _env(prefix, "FREE_QUOTA_SOURCE")
    parsed = urlparse(source)
    if not _source_is_official(prefix, source):
        reasons.append("חסר קישור HTTPS לדומיין הרשמי של ספק זה שבו אומתה המכסה.")
    allowed_models = {item.strip() for item in _env(prefix, "FREE_QUOTA_MODELS").split(",") if item.strip()}
    if not model or model not in allowed_models:
        reasons.append("המודל המדויק אינו מופיע ברשימת המודלים שאושרו.")
    return {
        "provider_prefix": prefix,
        "model": model,
        "verified": not reasons,
        "remaining_positive": remaining > 0,
        "zero_cost": cost == 0.0,
        "checked_at": checked_at.isoformat() if checked_at else None,
        "source_configured": _source_is_official(prefix, source),
        "blocked_paid_model": False,
        "reasons": reasons,
    }


def require_free_quota(prefix: str, model: str, *, now: datetime | None = None) -> None:
    """Raise unless all account-attested evidence proves this exact model is free now."""
    status = free_quota_status(prefix, model, now=now)
    if not status["verified"]:
        reason = " ".join(status["reasons"])
        raise ProviderExecutionBlocked(
            f"יצירת מדיה נחסמה כדי למנוע חיוב לא צפוי ({prefix}/{model}): {reason}"
        )
