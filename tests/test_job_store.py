"""Durable job-store tests, including a simulated process restart.

The restart tests run real subprocesses: one process writes job state,
a second (fresh) process must read it back.  That is the exact failure
mode of the old in-memory ``_JOBS`` dict on Render.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.job_store import (
    MemoryJobStore,
    PostgresJobStore,
    SqliteJobStore,
    create_job_store_from_env,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _job(job_id: str, status: str = "completed", **extra) -> dict:
    job = {
        "job_id": job_id,
        "status": status,
        "progress": 100,
        "message": "הסתיים",
        "topic": "נושא בדיקה",
        "logs": ["[10:00:00] התחלה"],
        "result": {"download_url": f"/api/download/{job_id}"},
        "error": None,
        "last_activity_ts": 1000.0,
    }
    job.update(extra)
    return job


def test_sqlite_round_trip_update_delete_and_prune(tmp_path):
    store = SqliteJobStore(tmp_path / "jobs.sqlite3")
    assert store.describe() == {
        "backend": "sqlite",
        "persistent": True,
        "render_durable": False,
    }
    store.upsert_job(_job("aaaa1111", last_activity_ts=1.0))
    store.upsert_job(_job("bbbb2222", status="running", last_activity_ts=2.0))
    store.upsert_job(_job("aaaa1111", status="failed", error="boom", last_activity_ts=3.0))

    loaded = store.get_job("aaaa1111")
    assert loaded["status"] == "failed"
    assert loaded["error"] == "boom"
    assert loaded["result"]["download_url"] == "/api/download/aaaa1111"
    assert [j["job_id"] for j in store.list_jobs(limit=10)] == ["bbbb2222", "aaaa1111"]

    # Prune keeps the newest finished jobs and never drops active ones.
    for i in range(5):
        store.upsert_job(_job(f"cccc{i:04d}", last_activity_ts=10.0 + i))
    store.prune_jobs(keep=2)
    remaining = {j["job_id"] for j in store.list_jobs(limit=50)}
    assert "bbbb2222" in remaining  # running: never pruned
    assert "cccc0004" in remaining and "cccc0003" in remaining
    assert "aaaa1111" not in remaining

    store.delete_job("bbbb2222")
    assert store.get_job("bbbb2222") is None


def test_sqlite_artifact_metadata_round_trip(tmp_path):
    store = SqliteJobStore(tmp_path / "jobs.sqlite3")
    store.upsert_artifact(
        {"job_id": "aaaa1111", "kind": "video", "filename": "aaaa1111.mp4",
         "size_bytes": 123, "expires_at_ts": 9999999999.0}
    )
    store.upsert_artifact(
        {"job_id": "aaaa1111", "kind": "thumbnail", "filename": "aaaa1111_thumb.jpg",
         "size_bytes": 45, "expires_at_ts": 9999999999.0}
    )
    artifacts = {(a["job_id"], a["kind"]): a for a in store.list_artifacts()}
    assert artifacts[("aaaa1111", "video")]["size_bytes"] == 123
    store.delete_artifact("aaaa1111", "video")
    assert [a["kind"] for a in store.list_artifacts()] == ["thumbnail"]


def test_non_json_values_are_sanitised_not_fatal(tmp_path):
    store = SqliteJobStore(tmp_path / "jobs.sqlite3")
    store.upsert_job(_job("aaaa1111", result={"path": Path("/tmp/x.mp4")}))
    assert store.get_job("aaaa1111")["result"]["path"] == "/tmp/x.mp4"


def test_env_selection():
    assert isinstance(create_job_store_from_env({}), MemoryJobStore)
    assert create_job_store_from_env({}).render_durable is False

    pg = create_job_store_from_env({"DATABASE_URL": "postgresql://example.invalid/db"})
    assert isinstance(pg, PostgresJobStore)
    assert pg.render_durable is True  # construction is lazy: no connection made

    with pytest.raises(ValueError):
        create_job_store_from_env({"JOB_STORE_BACKEND": "postgres"})
    with pytest.raises(ValueError):
        create_job_store_from_env({"JOB_STORE_BACKEND": "bogus"})


def test_env_sqlite_path(tmp_path):
    store = create_job_store_from_env(
        {"JOB_STORE_DB_PATH": str(tmp_path / "nested" / "jobs.sqlite3")}
    )
    assert isinstance(store, SqliteJobStore)


def _run_python(code: str, env_extra: dict) -> subprocess.CompletedProcess:
    env = {**os.environ, **env_extra}
    env.pop("DATABASE_URL", None)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_job_state_survives_process_restart(tmp_path):
    """Write in one process, read back in a brand-new process (restart)."""
    db_path = str(tmp_path / "jobs.sqlite3")
    writer = _run_python(
        "from app.job_store import create_job_store_from_env\n"
        "store = create_job_store_from_env()\n"
        "store.upsert_job({'job_id': 'deadbeef', 'status': 'completed',"
        " 'topic': 'שרידות', 'logs': ['x'], 'result': {'download_url': '/api/download/deadbeef'},"
        " 'error': None, 'last_activity_ts': 5.0})\n"
        "store.upsert_artifact({'job_id': 'deadbeef', 'kind': 'video',"
        " 'filename': 'deadbeef.mp4', 'size_bytes': 7, 'expires_at_ts': 9999999999.0})\n",
        {"JOB_STORE_DB_PATH": db_path},
    )
    assert writer.returncode == 0, writer.stderr

    reader = _run_python(
        "import json\n"
        "from app.job_store import create_job_store_from_env\n"
        "store = create_job_store_from_env()\n"
        "print(json.dumps({'job': store.get_job('deadbeef'),"
        " 'artifacts': store.list_artifacts()}, ensure_ascii=False))\n",
        {"JOB_STORE_DB_PATH": db_path},
    )
    assert reader.returncode == 0, reader.stderr
    payload = json.loads(reader.stdout.strip().splitlines()[-1])
    assert payload["job"]["status"] == "completed"
    assert payload["job"]["topic"] == "שרידות"
    assert payload["artifacts"][0]["filename"] == "deadbeef.mp4"


def test_main_hydration_marks_interrupted_jobs_failed_after_restart(tmp_path):
    """Full app restart: a job left 'running' by a dead process is restored
    as failed (not lost, not blocking the queue), finished jobs survive."""
    db_path = tmp_path / "jobs.sqlite3"
    seed = SqliteJobStore(db_path)
    seed.upsert_job(_job("aaaa1111", status="running", last_activity_ts=1.0))
    seed.upsert_job(_job("bbbb2222", status="completed", last_activity_ts=2.0))
    del seed

    result = _run_python(
        "import json\n"
        "from app import main\n"
        "print(json.dumps({jid: job['status'] for jid, job in main._JOBS.items()}))\n"
        "print(main._JOB_STORE.describe()['backend'])\n",
        {"JOB_STORE_DB_PATH": str(db_path)},
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().splitlines()
    statuses = json.loads(lines[-2])
    assert statuses == {"aaaa1111": "failed", "bbbb2222": "completed"}
    assert lines[-1] == "sqlite"

    # The interrupted marking itself was persisted, not just in memory.
    assert SqliteJobStore(db_path).get_job("aaaa1111")["status"] == "failed"


def test_download_resolves_export_file_after_restart_on_same_disk(tmp_path, monkeypatch):
    """Empty in-memory cache (fresh process) still finds the /tmp export."""
    from app import main

    export = tmp_path / "abcdef123456.mp4"
    export.write_bytes(b"fake-mp4")
    monkeypatch.setattr(main, "EXPORT_DIR", tmp_path)
    cache: dict = {}
    resolved = main._resolve_export_file("abcdef123456", cache, "abcdef123456.mp4")
    assert resolved == export
    assert cache["abcdef123456"] == export
    # Unknown / malformed ids never resolve outside the cache.
    assert main._resolve_export_file("../etc", {}, "../etc") is None


def test_main_write_through_update_and_log(tmp_path, monkeypatch):
    """Worker contract unchanged: _update_job/_append_log persist as-is."""
    from app import main

    store = SqliteJobStore(tmp_path / "jobs.sqlite3")
    monkeypatch.setattr(main, "_JOB_STORE", store)
    job_id = "feed1234"
    with main._JOBS_LOCK:
        main._JOBS[job_id] = _job(job_id, status="queued", logs=[])
    try:
        main._persist_all_jobs()
        main._update_job(job_id, status="running", progress=42, message="רץ")
        main._append_log(job_id, "שלב ביניים")

        stored = SqliteJobStore(tmp_path / "jobs.sqlite3").get_job(job_id)
        assert stored["status"] == "running"
        assert stored["progress"] == 42
        assert stored["message"] == "רץ"
        assert any("שלב ביניים" in line for line in stored["logs"])
    finally:
        with main._JOBS_LOCK:
            main._JOBS.pop(job_id, None)
