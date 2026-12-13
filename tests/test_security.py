import os

from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def _auth():
    return ("admin", os.environ["STUDIO_ACCESS_PASSWORD"])


def test_health_is_public_and_does_not_disclose_secret_readiness(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-secret")
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "test-client-id")
    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "env" not in payload
    assert "gemini_ready" not in payload
    assert "youtube_ready" not in payload


def test_private_routes_fail_closed_when_password_is_not_configured(monkeypatch):
    monkeypatch.delenv("STUDIO_ACCESS_PASSWORD", raising=False)

    assert client.get("/").status_code == 503
    assert client.get("/api/episodes").status_code == 503
    assert client.post("/api/suggest-episodes", json={"count": 3}).status_code == 503


def test_private_routes_require_valid_basic_auth(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")

    missing = client.get("/")
    invalid = client.get("/", auth=("admin", "wrong-password"))

    assert missing.status_code == 401
    assert missing.headers.get("www-authenticate", "").startswith("Basic")
    assert invalid.status_code == 401


def test_valid_basic_auth_can_load_studio_and_episodes(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")

    page = client.get("/", auth=("admin", "test-password-123"))
    episodes = client.get("/api/episodes", auth=("admin", "test-password-123"))

    assert page.status_code == 200
    assert "נומי הדובון" in page.text
    assert episodes.status_code == 200
    assert len(episodes.json()["episodes"]) >= 10


def test_generation_fails_closed_when_youtube_credentials_are_missing(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    for key in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    response = client.post(
        "/api/generate",
        auth=("admin", "test-password-123"),
        json={"topic": "נומי לומד לשתף", "auto_upload": True},
    )

    assert response.status_code == 503
    assert "YouTube" in response.text



def test_only_one_generation_can_run_at_a_time(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("YOUTUBE_REFRESH_TOKEN", "test-refresh-token")

    with main._JOBS_LOCK:
        main._JOBS["already-running"] = {"status": "running"}

    try:
        response = client.post(
            "/api/generate",
            auth=("admin", "test-password-123"),
            json={"topic": "נומי לומד לשתף"},
        )
        assert response.status_code == 429
    finally:
        with main._JOBS_LOCK:
            main._JOBS.pop("already-running", None)


def test_generated_video_download_requires_auth_and_returns_mp4(monkeypatch, tmp_path):
    from app import main

    output = tmp_path / "sample.mp4"
    output.write_bytes(b"test-video-content")
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setattr(main, "_EXPORTS", {"job-123": output})

    assert client.get("/api/download/job-123").status_code == 401
    response = client.get("/api/download/job-123", auth=("admin", "test-password-123"))

    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.content == b"test-video-content"

def test_youtube_status_requires_auth(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    assert client.get("/api/youtube-status").status_code == 401


def test_youtube_status_reports_success_without_upload(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setattr(main, "check_youtube_oauth", lambda: None)

    response = client.get("/api/youtube-status", auth=("admin", "test-password-123"))

    assert response.status_code == 200
    assert response.json()["connected"] is True
    assert "OAuth" in response.json()["message"]


def test_youtube_status_sanitizes_invalid_refresh_token_error(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")

    def fail_oauth():
        raise RuntimeError("invalid_grant: refresh token is invalid")

    monkeypatch.setattr(main, "check_youtube_oauth", fail_oauth)
    response = client.get("/api/youtube-status", auth=("admin", "test-password-123"))

    assert response.status_code == 200
    assert response.json()["connected"] is False
    assert "חדש" in response.json()["message"]
    assert "invalid_grant" not in response.text
