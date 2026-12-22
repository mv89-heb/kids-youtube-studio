from app import video_hub_store


class FakeCursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.row or []


class FakeConnection:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        row = self.rows.pop(0) if self.rows else None
        return FakeCursor(row)


def _plan():
    return {
        "duration_minutes": 1,
        "scene_count": 2,
        "segment_count": 1,
        "scenes": [
            {
                "scene_number": 1,
                "segment_number": 1,
                "start_seconds": 0,
                "duration_seconds": 10,
                "continuity_group": "segment-01",
            },
            {
                "scene_number": 2,
                "segment_number": 1,
                "start_seconds": 10,
                "duration_seconds": 10,
                "continuity_group": "segment-01",
            },
        ],
    }


def test_schema_creation_is_additive_and_idempotent(monkeypatch):
    conn = FakeConnection()
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    video_hub_store.ensure_schema()
    sql = "\n".join(call[0] for call in conn.calls)
    assert "CREATE TABLE IF NOT EXISTS studio_video_hub_jobs" in sql
    assert "CREATE TABLE IF NOT EXISTS studio_video_hub_scenes" in sql
    assert "CREATE INDEX IF NOT EXISTS" in sql
    assert "ON DELETE CASCADE" in sql


def test_create_plan_inserts_job_and_scenes_once(monkeypatch):
    conn = FakeConnection(rows=[{"job_id": "job-123"}])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    created = video_hub_store.create_plan("job-123", _plan(), topic="נושא בדיקה")
    assert created is True
    assert len(conn.calls) == 3
    assert "ON CONFLICT (job_id) DO NOTHING" in conn.calls[0][0]
    assert all("ON CONFLICT (job_id, scene_number) DO NOTHING" in call[0] for call in conn.calls[1:])


def test_duplicate_plan_does_not_overwrite_or_reinsert_scenes(monkeypatch):
    conn = FakeConnection(rows=[None])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    created = video_hub_store.create_plan("job-existing", _plan())
    assert created is False
    assert len(conn.calls) == 1


def test_claim_next_scene_uses_skip_locked_and_increments_attempt(monkeypatch):
    conn = FakeConnection(rows=[{"scene_number": 1, "status": "running", "attempt_count": 1}])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    scene = video_hub_store.claim_next_scene("job-1", "worker-a")
    assert scene["status"] == "running"
    sql, params = conn.calls[0]
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "attempt_count = scene.attempt_count + 1" in sql
    assert params == ("job-1", "worker-a")


def test_claim_rejects_empty_worker_id(monkeypatch):
    monkeypatch.setattr(video_hub_store, "_connect", lambda: (_ for _ in ()).throw(AssertionError("DB must not be touched")))
    import pytest
    with pytest.raises(ValueError):
        video_hub_store.claim_next_scene("job-1", "")


def test_complete_scene_requires_current_worker_lease(monkeypatch):
    conn = FakeConnection(rows=[{"scene_number": 1}])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    completed = video_hub_store.complete_scene(
        "job-1", 1, "worker-a", provider_id="kaggle-ltx-095",
        model_id="LTX-Video-0.9.5", output_uri="artifact://scene-1",
        output_sha256="abc123",
    )
    assert completed is True
    sql, params = conn.calls[0]
    assert "status = 'running' AND worker_id = %s" in sql
    assert params[-1] == "worker-a"


def test_ambiguous_submission_is_marked_non_retryable(monkeypatch):
    conn = FakeConnection(rows=[{"scene_number": 1}])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    updated = video_hub_store.fail_scene(
        "job-1", 1, "worker-a", error="request timed out after submit",
        submission_state="unknown",
    )
    assert updated is True
    sql, params = conn.calls[0]
    assert "SET status = %s" in sql
    assert params[0] == "submission_unknown"
    assert params[1] == "unknown"


def test_ambiguous_submission_cannot_be_requeued(monkeypatch):
    conn = FakeConnection(rows=[None])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    requeued = video_hub_store.requeue_failed_scene("job-1", 1)
    assert requeued is False
    sql, _ = conn.calls[0]
    assert "status = 'failed'" in sql
    assert "submission_state IN ('not_submitted', 'rejected')" in sql
    assert "'unknown'" not in sql



def test_expired_worker_lease_is_quarantined_not_requeued(monkeypatch):
    conn = FakeConnection(rows=[[{"scene_number": 1}]])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    changed = video_hub_store.mark_expired_leases_unknown("job-1", lease_seconds=900)
    assert changed == 1
    sql, params = conn.calls[0]
    assert "status = 'submission_unknown'" in sql
    assert "submission_state = 'unknown'" in sql
    assert "updated_at < NOW() - make_interval(secs => %s)" in sql
    assert params == ("job-1", 900)


def test_worker_heartbeat_renews_only_the_current_lease_owner(monkeypatch):
    conn = FakeConnection(rows=[{"scene_number": 1}])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    renewed = video_hub_store.renew_scene_lease("job-1", 1, "worker-a")
    assert renewed is True
    sql, params = conn.calls[0]
    assert "SET updated_at = NOW()" in sql
    assert "status = 'running' AND worker_id = %s" in sql
    assert params == ("job-1", 1, "worker-a")


def test_worker_heartbeat_rejects_empty_worker_id(monkeypatch):
    import pytest
    monkeypatch.setattr(video_hub_store, "_connect", lambda: (_ for _ in ()).throw(AssertionError("DB must not be touched")))
    with pytest.raises(ValueError):
        video_hub_store.renew_scene_lease("job-1", 1, "")


def test_expired_lease_rejects_unsafe_timeout(monkeypatch):
    import pytest
    monkeypatch.setattr(video_hub_store, "_connect", lambda: (_ for _ in ()).throw(AssertionError("DB must not be touched")))
    with pytest.raises(ValueError):
        video_hub_store.mark_expired_leases_unknown("job-1", lease_seconds=1)


def test_claim_and_completion_refresh_parent_job_status(monkeypatch):
    conn = FakeConnection(rows=[{"scene_number": 1, "status": "running"}])
    monkeypatch.setattr(video_hub_store, "_connect", lambda: conn)
    video_hub_store.claim_next_scene("job-1", "worker-a")
    assert any("UPDATE studio_video_hub_jobs AS job" in call[0] for call in conn.calls)
