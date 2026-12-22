from datetime import datetime, timedelta, timezone

from app.video_hub import (
    MAX_QUOTA_AGE,
    QuotaEvidence,
    evaluate_execution,
    get_provider,
    list_providers,
    may_retry_submission,
)


def _quota(**overrides):
    values = {
        "verified": True,
        "source": "trusted-account-quota-endpoint",
        "checked_at": datetime.now(timezone.utc),
        "remaining_units": 2,
        "cost_per_unit_usd": 0.0,
        "entitlement": "kaggle_gpu_quota",
    }
    values.update(overrides)
    return QuotaEvidence(**values)


def test_catalog_is_descriptive_and_does_not_claim_generators_are_ready():
    catalog = {item["provider_id"]: item for item in list_providers()}
    assert "wan-22" in catalog
    assert catalog["wan-22"]["status"] == "unknown_blocked"
    assert catalog["wan-22"]["executable"] is False
    assert catalog["ffmpeg"]["status"] == "ready_free"
    assert catalog["cartoon-tv-engine"]["status"] == "ready_free"
    assert catalog["cartoon-tv-engine"]["executable"] is False


def test_existing_ltx_is_blocked_without_live_account_quota():
    decision = evaluate_execution(
        "kaggle-ltx-095", "image_to_video", quota=None, license_approved=False
    )
    assert not decision.allowed
    assert any("מכסה" in reason for reason in decision.reasons)


def test_unknown_provider_is_denied():
    decision = evaluate_execution("not-a-provider", "text_to_video", quota=None, license_approved=False)
    assert not decision.allowed


def test_manual_provider_cannot_be_called_automatically():
    decision = evaluate_execution("google-flow", "text_to_video", quota=_quota(), license_approved=True)
    assert not decision.allowed


def test_wrong_task_is_denied():
    decision = evaluate_execution("kaggle-ltx-095", "text_to_video", quota=_quota(), license_approved=True)
    assert not decision.allowed


def test_unknown_blocked_status_cannot_be_overridden_by_fabricated_quota():
    decision = evaluate_execution("wan-22", "image_to_video", quota=_quota(), license_approved=True)
    assert not decision.allowed
    assert any("unknown_blocked" in reason for reason in decision.reasons)


def test_stale_quota_is_denied():
    provider = get_provider("kaggle-ltx-095")
    stale = _quota(checked_at=datetime.now(timezone.utc) - MAX_QUOTA_AGE - timedelta(seconds=1))
    decision = evaluate_execution(provider.provider_id, "image_to_video", quota=stale, license_approved=True)
    assert not decision.allowed
    assert any("עדכנית" in reason for reason in decision.reasons)


def test_nonzero_cost_is_denied():
    evidence = _quota(cost_per_unit_usd=0.001)
    decision = evaluate_execution("kaggle-ltx-095", "image_to_video", quota=evidence, license_approved=True)
    assert not decision.allowed
    assert any("עלות" in reason for reason in decision.reasons)


def test_empty_quota_is_denied():
    decision = evaluate_execution(
        "kaggle-ltx-095", "image_to_video",
        quota=_quota(remaining_units=0), license_approved=True,
    )
    assert not decision.allowed


def test_license_gate_is_mandatory():
    decision = evaluate_execution(
        "kaggle-ltx-095", "image_to_video", quota=_quota(), license_approved=False
    )
    assert not decision.allowed
    assert any("רישיון" in reason for reason in decision.reasons)


def test_future_quota_timestamp_is_denied():
    decision = evaluate_execution(
        "kaggle-ltx-095", "image_to_video",
        quota=_quota(checked_at=datetime.now(timezone.utc) + timedelta(minutes=5)),
        license_approved=True,
    )
    assert not decision.allowed


def test_ambiguous_submission_is_never_retried():
    assert may_retry_submission("not_submitted")
    assert not may_retry_submission("unknown")
    assert not may_retry_submission("accepted")
    assert not may_retry_submission("rejected")


def test_local_compute_keyframe_provider_does_not_need_external_quota():
    decision = evaluate_execution(
        "procedural-environment",
        "environment_keyframe",
        quota=None,
        license_approved=True,
    )
    assert decision.allowed


def test_local_compute_provider_still_requires_license_approval():
    decision = evaluate_execution(
        "master-reference-reuse",
        "character_keyframe",
        quota=None,
        license_approved=False,
    )
    assert not decision.allowed
    assert any("רישיון" in reason for reason in decision.reasons)
