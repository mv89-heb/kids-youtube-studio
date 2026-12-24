import os

from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def _auth():
    return ("admin", os.environ["STUDIO_ACCESS_PASSWORD"])


def test_health_is_public_and_does_not_disclose_secret_readiness(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-secret")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_ID", "test-client-id")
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
    assert "עולם הקטנטנים" in page.text
    assert "אוטומציה יומית של הערוץ" in page.text
    assert episodes.status_code == 200
    assert len(episodes.json()["episodes"]) >= 10


def test_generation_is_blocked_without_fresh_zero_cost_quota(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.delenv("MEDIA_FREE_QUOTA_EVIDENCE_JSON", raising=False)

    response = client.post(
        "/api/generate",
        auth=("admin", "test-password-123"),
        json={"topic": "בדיקת חסימת מכסה", "auto_upload": False},
    )

    assert response.status_code == 503
    assert "מכסה חינמית" in response.text
    with main._JOBS_LOCK:
        assert not any(job.get("topic") == "בדיקת חסימת מכסה" for job in main._JOBS.values())


def test_generation_fails_closed_when_youtube_credentials_are_missing(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    for key in ("YOUTUBE_UPLOAD_CLIENT_ID", "YOUTUBE_UPLOAD_CLIENT_SECRET", "YOUTUBE_UPLOAD_REFRESH_TOKEN", "YOUTUBE_UPLOAD_PROJECT_ID"):
        monkeypatch.delenv(key, raising=False)

    response = client.post(
        "/api/generate",
        auth=("admin", "test-password-123"),
        json={"topic": "החבר הקטן לומד לשתף", "auto_upload": True},
    )

    assert response.status_code == 503
    assert "יוטיוב" in response.text or "mfk110" in response.text



def test_only_one_generation_can_run_at_a_time(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("YOUTUBE_UPLOAD_REFRESH_TOKEN", "test-refresh-token")
    monkeypatch.setenv("YOUTUBE_UPLOAD_PROJECT_ID", "mfk110-test-project")
    monkeypatch.setattr(main, "publication_rights_readiness", lambda: {"ready": True, "reasons": []})

    with main._JOBS_LOCK:
        main._JOBS["already-running"] = {"status": "running"}

    try:
        response = client.post(
            "/api/generate",
            auth=("admin", "test-password-123"),
            json={"topic": "החבר הקטן לומד לשתף"},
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


def test_publication_readiness_fails_closed_without_rights_manifest(monkeypatch, tmp_path):
    from app.rights import publication_rights_readiness
    monkeypatch.setenv("CONTENT_RIGHTS_MANIFEST_PATH", str(tmp_path / "missing.json"))
    result = publication_rights_readiness()
    assert result["ready"] is False
    assert result["reasons"]


def test_publication_readiness_requires_commercial_evidence(monkeypatch, tmp_path):
    import json
    from app.rights import publication_rights_readiness
    manifest = tmp_path / "rights.json"
    manifest.write_text(json.dumps({
        "approved_for_publication": True,
        "approved_by": "owner",
        "reviewed_at": "2026-12-13",
        "assets": [
            {"type": "image_generation", "provider": "Gemini", "license": "Terms reviewed",
             "evidence_url": "https://example.com/terms", "commercial_use_confirmed": True},
            {"type": "voice", "provider": "Edge TTS", "license": "Terms reviewed",
             "evidence_url": "https://example.com/voice-terms", "commercial_use_confirmed": True}
        ]
    }), encoding="utf-8")
    monkeypatch.setenv("CONTENT_RIGHTS_MANIFEST_PATH", str(manifest))
    assert publication_rights_readiness()["ready"] is True


def test_upload_project_id_must_have_mfk110_prefix(monkeypatch):
    import pytest
    from app.youtube_uploader import _build_youtube_client
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_ID", "client")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_SECRET", "secret")
    monkeypatch.setenv("YOUTUBE_UPLOAD_REFRESH_TOKEN", "refresh")
    monkeypatch.setenv("YOUTUBE_UPLOAD_PROJECT_ID", "ordinary-project")
    with pytest.raises(RuntimeError, match="mfk110"):
        _build_youtube_client()


def test_upload_is_blocked_until_rights_manifest_is_approved(monkeypatch, tmp_path):
    from app import main
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("YOUTUBE_UPLOAD_REFRESH_TOKEN", "test-refresh-token")
    monkeypatch.setenv("YOUTUBE_UPLOAD_PROJECT_ID", "mfk110-test-project")
    monkeypatch.setenv("CONTENT_RIGHTS_MANIFEST_PATH", str(tmp_path / "empty.json"))
    response = client.post(
        "/api/generate",
        auth=("admin", "test-password-123"),
        json={"topic": "סיפור מקורי לילדים", "auto_upload": True, "privacy_status": "private"},
    )
    assert response.status_code == 403
    assert "זכויות" in response.text


def test_public_upload_is_blocked_by_default(monkeypatch, tmp_path):
    from app import main
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("YOUTUBE_UPLOAD_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("YOUTUBE_UPLOAD_REFRESH_TOKEN", "test-refresh-token")
    monkeypatch.setenv("YOUTUBE_UPLOAD_PROJECT_ID", "mfk110-test-project")
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "false")
    monkeypatch.setattr(main, "publication_rights_readiness", lambda: {"ready": True, "reasons": []})
    response = client.post(
        "/api/generate",
        auth=("admin", "test-password-123"),
        json={"topic": "סיפור מקורי לילדים", "auto_upload": False, "privacy_status": "public"},
    )
    assert response.status_code == 403


def test_automation_tick_requires_bearer_token(monkeypatch):
    monkeypatch.setenv("AUTOMATION_WEBHOOK_TOKEN", "expected-token")
    monkeypatch.setenv("AUTOMATION_ENABLED", "true")
    response = client.post("/api/automation/tick", headers={"Authorization": "Bearer wrong-token"})
    assert response.status_code == 401


def test_automation_tick_stays_disabled_by_default(monkeypatch):
    monkeypatch.setenv("AUTOMATION_WEBHOOK_TOKEN", "expected-token")
    monkeypatch.setenv("AUTOMATION_ENABLED", "false")
    response = client.post("/api/automation/tick", headers={"Authorization": "Bearer expected-token"})
    assert response.status_code == 503
    assert "disabled" in response.text.lower()


def test_automation_tick_creates_one_idempotent_run(monkeypatch):
    from app import automation_store, main

    monkeypatch.setenv("AUTOMATION_WEBHOOK_TOKEN", "expected-token")
    monkeypatch.setenv("AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(automation_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(automation_store, "get_recent_titles", lambda limit=100: [])
    monkeypatch.setattr(automation_store, "record_scheduled_run", lambda **kwargs: True)
    attached = {}
    monkeypatch.setattr(
        automation_store,
        "attach_job",
        lambda run_date, job_id, auto_upload: attached.update({"job_id": job_id, "auto_upload": auto_upload}),
    )
    monkeypatch.setattr(
        main,
        "suggest_new_episodes",
        lambda count, existing_titles: ([{
            "title": "סיפור בדיקה מקורי",
            "topic": "חבר קטן לומד סבלנות",
            "target_age": "4-6",
            "duration_minutes": 4,
            "voice": "he-IL-HilaNeural",
        }], "curated"),
    )

    async def fake_start_generation(payload):
        assert payload.auto_upload is False
        return {"job_id": "job-test-123"}

    monkeypatch.setattr(main, "start_generation", fake_start_generation)
    response = client.post("/api/automation/tick", headers={"Authorization": "Bearer expected-token"})
    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert response.json()["job_id"] == "job-test-123"
    assert attached["job_id"] == "job-test-123"
    assert attached["auto_upload"] is False


def test_automation_tick_does_not_queue_duplicate_daily_run(monkeypatch):
    from app import automation_store, main

    monkeypatch.setenv("AUTOMATION_WEBHOOK_TOKEN", "expected-token")
    monkeypatch.setenv("AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(automation_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(automation_store, "get_recent_titles", lambda limit=100: [])
    monkeypatch.setattr(automation_store, "record_scheduled_run", lambda **kwargs: False)
    monkeypatch.setattr(
        main,
        "suggest_new_episodes",
        lambda count, existing_titles: ([{"title": "duplicate", "topic": "duplicate"}], "curated"),
    )

    async def should_not_start(payload):
        raise AssertionError("Duplicate scheduled run must not enqueue a second job.")

    monkeypatch.setattr(main, "start_generation", should_not_start)
    response = client.post("/api/automation/tick", headers={"Authorization": "Bearer expected-token"})
    assert response.status_code == 200
    assert response.json()["status"] == "already_scheduled"


def test_automation_status_reports_database_connectivity(monkeypatch):
    from app import automation_store

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATION_WEBHOOK_TOKEN", "expected-token")
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(automation_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(automation_store, "list_recent_runs", lambda limit=10: [])

    response = client.get("/api/automation/status", auth=("admin", "test-password-123"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["enabled"] is True
    assert payload["database_configured"] is True
    assert payload["database_connected"] is True
    assert payload["webhook_configured"] is True


def test_scheduled_automation_defers_without_dedicated_youtube_oauth(monkeypatch):
    from app import automation_store, main

    monkeypatch.setenv("AUTOMATION_WEBHOOK_TOKEN", "expected-token")
    monkeypatch.setenv("AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setenv("AUTO_UPLOAD_ENABLED", "true")
    monkeypatch.setenv("YOUTUBE_UPLOAD_PROJECT_ID", "")
    monkeypatch.setattr(automation_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(automation_store, "get_recent_titles", lambda limit=100: [])
    monkeypatch.setattr(automation_store, "record_scheduled_run", lambda **kwargs: True)
    updated = {}
    monkeypatch.setattr(
        automation_store, "update_by_date",
        lambda run_date, status, error=None: updated.update({"status": status, "error": error}),
    )
    monkeypatch.setattr(
        main, "suggest_new_episodes",
        lambda count, existing_titles: ([{"title": "פרק מקורי", "topic": "סיפור מקורי"}], "curated"),
    )
    monkeypatch.setattr(
        main, "_env_readiness",
        lambda: {"gemini_ready": True, "youtube_ready": False, "bg_music_ready": False},
    )
    monkeypatch.setattr(
        main, "start_generation",
        lambda payload: (_ for _ in ()).throw(AssertionError("Generation must not start before upload readiness.")),
    )

    response = client.post("/api/automation/tick", headers={"Authorization": "Bearer expected-token"})
    assert response.status_code == 202
    assert response.json()["status"] == "deferred"
    assert updated["status"] == "deferred"
    assert "OAuth" in updated["error"]


def test_login_form_renders_on_browser_401_and_authenticates_via_cookie(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    with TestClient(app) as browser_client:
        unauth_html = browser_client.get("/", headers={"Accept": "text/html"})
        assert unauth_html.status_code == 401
        assert unauth_html.headers.get("www-authenticate", "").startswith("Basic")
        assert "כניסה לסטודיו" in unauth_html.text

        bad_login = browser_client.post(
            "/login",
            data={"username": "admin", "password": "wrong-password"},
            follow_redirects=False,
        )
        assert bad_login.status_code == 401
        assert "studio_session" not in bad_login.cookies

        good_login = browser_client.post(
            "/login",
            data={"username": "admin", "password": "test-password-123"},
            follow_redirects=False,
        )
        assert good_login.status_code == 303
        assert good_login.headers["location"] == "/"
        assert "studio_session" in good_login.cookies

        page = browser_client.get("/")
        assert page.status_code == 200
        assert "עולם הקטנטנים" in page.text

        episodes = browser_client.get("/api/episodes")
        assert episodes.status_code == 200

        # Rotating the studio password immediately invalidates existing cookies
        monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "rotated-password-456")
        assert browser_client.get("/api/episodes").status_code == 401


def test_login_page_fails_closed_when_password_is_not_configured(monkeypatch):
    monkeypatch.delenv("STUDIO_ACCESS_PASSWORD", raising=False)
    assert client.get("/login").status_code == 503
    assert client.post("/login", data={"username": "admin", "password": "x"}).status_code == 503


def test_login_rate_limited_after_repeated_failures(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    with main._auth_failures_lock:
        main._auth_failures.clear()

    for _ in range(main._AUTH_FAILURE_LIMIT):
        response = client.post(
            "/login", data={"username": "admin", "password": "wrong-password"}
        )
        assert response.status_code == 401

    blocked = client.post(
        "/login", data={"username": "admin", "password": "wrong-password"}
    )
    assert blocked.status_code == 429
    assert blocked.headers.get("retry-after") == str(main._AUTH_FAILURE_WINDOW_SECONDS)

    # Even the correct password is refused while the window is active.
    blocked_correct = client.post(
        "/login", data={"username": "admin", "password": "test-password-123"}
    )
    assert blocked_correct.status_code == 429

    with main._auth_failures_lock:
        main._auth_failures.clear()


def test_api_basic_auth_rate_limited_after_repeated_failures(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    with main._auth_failures_lock:
        main._auth_failures.clear()

    for _ in range(main._AUTH_FAILURE_LIMIT):
        assert client.get("/api/episodes", auth=("admin", "wrong")).status_code == 401

    blocked = client.get("/api/episodes", auth=("admin", "wrong"))
    assert blocked.status_code == 429

    with main._auth_failures_lock:
        main._auth_failures.clear()


def test_health_details_requires_auth_and_reports_binaries(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    assert client.get("/health/details").status_code == 401
    response = client.get("/health/details", auth=_auth())
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] in {"ok", "degraded"}
    assert "ffmpeg" in payload["binaries"]
    assert "jobs_by_status" in payload
