from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_long_form_plan_requires_auth(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    assert client.post("/api/video-hub/plan", json={"duration_minutes": 30}).status_code == 401


def test_long_form_plan_returns_six_segments_without_generation(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    response = client.post(
        "/api/video-hub/plan",
        auth=("admin", "test-password-123"),
        json={"duration_minutes": 30},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["scene_count"] == 180
    assert payload["segment_count"] == 6
    assert payload["execution_enabled"] is False


def test_long_form_plan_rejects_duration_over_thirty_minutes(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    response = client.post(
        "/api/video-hub/plan",
        auth=("admin", "test-password-123"),
        json={"duration_minutes": 31},
    )
    assert response.status_code == 422


def test_long_form_plan_rejects_boolean_duration(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    response = client.post(
        "/api/video-hub/plan",
        auth=("admin", "test-password-123"),
        json={"duration_minutes": True},
    )
    assert response.status_code == 422
