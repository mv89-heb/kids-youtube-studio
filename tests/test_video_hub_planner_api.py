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


def test_long_form_plan_persists_scene_checkpoints_when_database_is_configured(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    captured = {}

    monkeypatch.setattr(main.video_hub_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(
        main.video_hub_store,
        "create_plan",
        lambda job_id, plan, topic=None: captured.update({"job_id": job_id, "plan": plan, "topic": topic}) or True,
    )
    response = client.post(
        "/api/video-hub/plan",
        auth=("admin", "test-password-123"),
        json={"duration_minutes": 10, "topic": "פרק בדיקה"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["persistence_status"] == "saved"
    assert payload["job_id"] == captured["job_id"]
    assert captured["topic"] == "פרק בדיקה"
    assert payload["execution_enabled"] is False


def test_long_form_plan_is_not_saved_without_database(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    response = client.post(
        "/api/video-hub/plan",
        auth=("admin", "test-password-123"),
        json={"duration_minutes": 5},
    )
    assert response.status_code == 200
    assert response.json()["persistence_status"] == "database_not_configured"
    assert "job_id" not in response.json()


def test_persisted_job_endpoint_returns_scenes(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    monkeypatch.setattr(main.video_hub_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(
        main.video_hub_store,
        "get_job",
        lambda job_id: {"job_id": job_id, "status": "planned", "duration_minutes": 5},
    )
    monkeypatch.setattr(
        main.video_hub_store,
        "list_scenes",
        lambda job_id: [{"scene_number": 1, "status": "queued"}],
    )
    response = client.get(
        "/api/video-hub/jobs/abcdef123456",
        auth=("admin", "test-password-123"),
    )
    assert response.status_code == 200
    assert response.json()["job"]["job_id"] == "abcdef123456"
    assert response.json()["scenes"][0]["status"] == "queued"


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
