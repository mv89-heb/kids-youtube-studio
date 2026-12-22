import os

from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_provider_catalog_requires_studio_auth(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    assert client.get("/api/video-hub/providers").status_code == 401


def test_provider_catalog_is_authenticated_and_fails_closed(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    response = client.get("/api/video-hub/providers", auth=("admin", "test-password-123"))

    assert response.status_code == 200
    payload = response.json()
    assert payload["monetary_ceiling_usd"] == 0.0
    assert payload["generation_enabled"] is False
    providers = {item["provider_id"]: item for item in payload["providers"]}
    assert providers["wan-22"]["status"] == "unknown_blocked"
    assert providers["wan-22"]["executable"] is False
    assert providers["ffmpeg"]["status"] == "ready_free"


def test_preflight_does_not_accept_client_quota_or_license_claims(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    response = client.post(
        "/api/video-hub/preflight",
        auth=("admin", "test-password-123"),
        json={
            "provider_id": "kaggle-ltx-095",
            "task": "image_to_video",
            "quota_verified": True,
            "remaining_units": 999999,
            "cost_per_unit_usd": 0,
            "license_approved": True,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is False
    assert any("מכסה" in reason for reason in payload["reasons"])
    assert any("רישיון" in reason for reason in payload["reasons"])


def test_preflight_rejects_unknown_provider(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    response = client.post(
        "/api/video-hub/preflight",
        auth=("admin", "test-password-123"),
        json={"provider_id": "unknown", "task": "text_to_video"},
    )
    assert response.status_code == 200
    assert response.json()["allowed"] is False


def test_preflight_validates_required_fields(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    response = client.post(
        "/api/video-hub/preflight",
        auth=("admin", "test-password-123"),
        json={"provider_id": "", "task": "text_to_video"},
    )
    assert response.status_code == 422
