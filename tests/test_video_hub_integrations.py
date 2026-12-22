from datetime import datetime, timezone

import pytest

from app.video_hub_integrations import list_integrations, route_scene_preview


def _evidence(**overrides):
    value = {
        "integration_ready": True,
        "verified": True,
        "license_approved": True,
        "free_credits_remaining": 3,
        "cost_usd": 0,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    value.update(overrides)
    return value


def test_inventory_includes_user_named_mcp_and_editor_integrations():
    ids = {item["id"] for item in list_integrations()}
    assert {"treza", "creative-claw", "chatcut", "kling-mcp", "runway-api", "higgsfield", "eddie", "davinci-resolve"} <= ids
    assert all(item["automatic_execution"] is False for item in list_integrations())


def test_public_preview_never_selects_unverified_or_paid_provider():
    result = route_scene_preview("image_to_video", "character_action")
    assert result["selected_provider_id"] is None
    assert result["execution_started"] is False
    assert all(not item["eligible"] for item in result["candidates"])


def test_provider_requires_every_zero_cost_gate():
    result = route_scene_preview(
        "image_to_video",
        trusted_evidence={"ltx-2-5": _evidence()},
    )
    # A catalog entry remains blocked until its status is explicitly changed by a reviewed release.
    assert result["selected_provider_id"] is None


def test_zero_cost_verified_candidate_can_be_selected_after_release_gate():
    # This test documents the selection contract independently of current catalog status.
    from app.video_hub_integrations import _evidence_is_eligible

    item = {
        "status": "ready_free",
    }
    allowed, reasons = _evidence_is_eligible(item, _evidence(), datetime.now(timezone.utc))
    assert allowed
    assert reasons == []


def test_paid_or_exhausted_credit_provider_is_blocked():
    from app.video_hub_integrations import _evidence_is_eligible

    item = {"status": "ready_free"}
    for evidence in (
        _evidence(cost_usd=0.01),
        _evidence(free_credits_remaining=0),
        _evidence(license_approved=False),
        _evidence(integration_ready=False),
    ):
        allowed, _ = _evidence_is_eligible(item, evidence, datetime.now(timezone.utc))
        assert not allowed


def test_unknown_task_is_rejected():
    with pytest.raises(ValueError):
        route_scene_preview("make_me_a_movie")
