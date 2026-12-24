from datetime import datetime, timedelta, timezone

import pytest

from app.provider_entitlements import (
    ProviderExecutionBlocked,
    free_quota_status,
    require_free_quota,
)


def _set_valid(monkeypatch, prefix="GEMINI_TEXT", model="gemini-test"):
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_VERIFIED", "true")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_REMAINING", "12")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_COST_USD", "0")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_CHECKED_AT", datetime.now(timezone.utc).isoformat())
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_SOURCE", "https://aistudio.google.com/")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_MODELS", model)


def test_free_quota_requires_complete_account_attestation(monkeypatch):
    status = free_quota_status("GEMINI_TEXT", "gemini-test")
    assert status["verified"] is False
    assert status["remaining_positive"] is False


def test_exact_verified_zero_cost_model_is_allowed(monkeypatch):
    _set_valid(monkeypatch)
    require_free_quota("GEMINI_TEXT", "gemini-test")


def test_unverified_quota_is_blocked(monkeypatch):
    _set_valid(monkeypatch)
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_VERIFIED", "false")
    with pytest.raises(ProviderExecutionBlocked):
        require_free_quota("GEMINI_TEXT", "gemini-test")


def test_paid_cost_is_blocked(monkeypatch):
    _set_valid(monkeypatch)
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_COST_USD", "0.0001")
    with pytest.raises(ProviderExecutionBlocked):
        require_free_quota("GEMINI_TEXT", "gemini-test")


@pytest.mark.parametrize("remaining", ["nan", "inf", "-inf"])
def test_non_finite_quota_is_blocked(monkeypatch, remaining):
    _set_valid(monkeypatch)
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_REMAINING", remaining)
    with pytest.raises(ProviderExecutionBlocked):
        require_free_quota("GEMINI_TEXT", "gemini-test")


def test_zero_remaining_quota_is_blocked(monkeypatch):
    _set_valid(monkeypatch)
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_REMAINING", "0")
    with pytest.raises(ProviderExecutionBlocked):
        require_free_quota("GEMINI_TEXT", "gemini-test")


def test_stale_quota_is_blocked(monkeypatch):
    _set_valid(monkeypatch)
    old = datetime.now(timezone.utc) - timedelta(minutes=31)
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_CHECKED_AT", old.isoformat())
    with pytest.raises(ProviderExecutionBlocked):
        require_free_quota("GEMINI_TEXT", "gemini-test")


def test_model_not_on_allowlist_is_blocked(monkeypatch):
    _set_valid(monkeypatch)
    with pytest.raises(ProviderExecutionBlocked):
        require_free_quota("GEMINI_TEXT", "gemini-other")


def test_consolidated_json_evidence_secret_is_supported(monkeypatch):
    import json

    evidence = {
        "GEMINI_TEXT": {
            "verified": True,
            "remaining_units": 4,
            "cost_usd": 0,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "source": "https://aistudio.google.com/",
            "models": ["gemini-test"],
        }
    }
    monkeypatch.setenv("MEDIA_FREE_QUOTA_EVIDENCE_JSON", json.dumps(evidence))
    require_free_quota("GEMINI_TEXT", "gemini-test")


def test_non_https_evidence_source_is_blocked(monkeypatch):
    _set_valid(monkeypatch)
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_SOURCE", "http://example.com")
    with pytest.raises(ProviderExecutionBlocked):
        require_free_quota("GEMINI_TEXT", "gemini-test")


@pytest.mark.parametrize(
    ("prefix", "model"),
    [
        ("GEMINI_IMAGE", "gemini-3.1-flash-lite-image"),
        ("GEMINI_LYRIA", "lyria-3.5"),
        ("GEMINI_OMNI", "gemini-omni-1.2-flash"),
        # Model-name guard also blocks attempts to relabel a paid model.
        ("GEMINI_TEXT", "lyria-3.5"),
        ("GEMINI_TTS", "gemini-omni-1.2-flash"),
    ],
)
def test_paid_only_models_are_blocked_even_with_zero_cost_evidence(monkeypatch, prefix, model):
    _set_valid(monkeypatch, prefix=prefix, model=model)
    status = free_quota_status(prefix, model)
    assert status["verified"] is False
    assert status["blocked_paid_model"] is True
    with pytest.raises(ProviderExecutionBlocked, match="בתשלום בלבד"):
        require_free_quota(prefix, model)
