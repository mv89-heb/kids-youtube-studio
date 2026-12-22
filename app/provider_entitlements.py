"""Account-attested, fail-closed free-quota checks for media generation.

The operator must verify the exact model's current account quota and cost in the
provider's official console, then set the corresponding environment variables.
Missing, stale or incomplete evidence blocks generation. This is an attestation,
not an automatic provider quota API.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

MAX_EVIDENCE_AGE = timedelta(minutes=30)


class ProviderExecutionBlocked(RuntimeError):
    """Raised before a media provider request when $0 eligibility is not proven."""


def _env(prefix: str, suffix: str) -> str:
    return os.getenv(f"{prefix}_{suffix}", "").strip()


def free_quota_status(prefix: str, model: str, *, now: datetime | None = None) -> dict:
    """Return a safe diagnostic snapshot without exposing values or secrets."""
    reasons: list[str] = []
    verified = _env(prefix, "FREE_QUOTA_VERIFIED").lower() == "true"
    if not verified:
        reasons.append("לא סומנה מכסה חינמית מאומתת בחשבון.")
    try:
        remaining = float(_env(prefix, "FREE_QUOTA_REMAINING"))
        if remaining <= 0:
            reasons.append("המכסה הזמינה הסתיימה.")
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
    if parsed.scheme != "https" or not parsed.netloc:
        reasons.append("חסר קישור HTTPS למקור הרשמי שבו אומתה המכסה.")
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
        "source_configured": parsed.scheme == "https" and bool(parsed.netloc),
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
