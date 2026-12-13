"""Durable PostgreSQL-backed episode scheduler.

Automation is opt-in, private/unlisted only, and uses a database lease so
multiple web workers cannot claim the same scheduled run.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Callable

import psycopg
from psycopg.rows import dict_row

logger = logging.getLogger(__name__)
_scheduler_started = False
_scheduler_lock = threading.Lock()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS studio_automation_settings (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    interval_hours INTEGER NOT NULL DEFAULT 24 CHECK (interval_hours BETWEEN 12 AND 168),
    target_age TEXT NOT NULL DEFAULT '4-6',
    duration_minutes INTEGER NOT NULL DEFAULT 4 CHECK (duration_minutes BETWEEN 3 AND 5),
    voice TEXT NOT NULL DEFAULT 'he-IL-HilaNeural',
    privacy_status TEXT NOT NULL DEFAULT 'private' CHECK (privacy_status IN ('private','unlisted')),
    auto_upload BOOLEAN NOT NULL DEFAULT TRUE,
    next_run_at TIMESTAMPTZ,
    last_run_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS studio_automation_runs (
    id BIGSERIAL PRIMARY KEY,
    scheduled_for TIMESTAMPTZ NOT NULL UNIQUE,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'running',
    job_id TEXT,
    episode_title TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_studio_automation_runs_started
    ON studio_automation_runs (started_at DESC);
"""

def _database_url() -> str:
    return os.getenv("DATABASE_URL", "").strip()

def _connect():
    url = _database_url()
    if not url:
        raise RuntimeError("DATABASE_URL is not configured")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=5)

def ensure_schema() -> None:
    with _connect() as conn:
        conn.execute(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO studio_automation_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
        )

def get_settings() -> dict:
    ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            """SELECT enabled, interval_hours, target_age, duration_minutes, voice,
                      privacy_status, auto_upload, next_run_at, last_run_at, updated_at
               FROM studio_automation_settings WHERE id = 1"""
        ).fetchone()
    return dict(row)

def update_settings(*, enabled: bool, interval_hours: int, target_age: str,
                    duration_minutes: int, voice: str, privacy_status: str,
                    auto_upload: bool) -> dict:
    ensure_schema()
    if interval_hours < 12 or interval_hours > 168:
        raise ValueError("interval_hours must be between 12 and 168")
    if target_age not in {"3-5", "4-6", "5-8"}:
        raise ValueError("Unsupported target age")
    if duration_minutes not in {3, 4, 5}:
        raise ValueError("duration_minutes must be 3, 4, or 5")
    if voice not in {"he-IL-HilaNeural", "he-IL-AvriNeural"}:
        raise ValueError("Unsupported voice")
    if privacy_status not in {"private", "unlisted"}:
        raise ValueError("Scheduled public publishing is not allowed")
    with _connect() as conn:
        conn.execute(
            """UPDATE studio_automation_settings
               SET enabled=%s, interval_hours=%s, target_age=%s, duration_minutes=%s,
                   voice=%s, privacy_status=%s, auto_upload=%s,
                   next_run_at=CASE WHEN %s THEN NOW() + (%s * INTERVAL '1 hour') ELSE NULL END,
                   updated_at=NOW()
               WHERE id=1""",
            (enabled, interval_hours, target_age, duration_minutes, voice,
             privacy_status, auto_upload, enabled, interval_hours),
        )
    return get_settings()

def list_recent_runs(limit: int = 10) -> list[dict]:
    ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            """SELECT id, scheduled_for, started_at, completed_at, status,
                      job_id, episode_title, error
               FROM studio_automation_runs ORDER BY started_at DESC LIMIT %s""",
            (max(1, min(limit, 25)),),
        ).fetchall()
    return [dict(row) for row in rows]

def _claim_due_run() -> dict | None:
    with _connect() as conn:
        with conn.transaction():
            settings = conn.execute(
                "SELECT * FROM studio_automation_settings WHERE id=1 FOR UPDATE SKIP LOCKED"
            ).fetchone()
            if not settings or not settings["enabled"] or not settings["next_run_at"]:
                return None
            if settings["next_run_at"] > datetime.now(timezone.utc):
                return None
            scheduled_for = settings["next_run_at"]
            inserted = conn.execute(
                """INSERT INTO studio_automation_runs (scheduled_for, status)
                   VALUES (%s, 'running')
                   ON CONFLICT (scheduled_for) DO NOTHING
                   RETURNING id""",
                (scheduled_for,),
            ).fetchone()
            conn.execute(
                """UPDATE studio_automation_settings
                   SET next_run_at = NOW() + (interval_hours * INTERVAL '1 hour'),
                       last_run_at = NOW(), updated_at = NOW()
                   WHERE id=1"""
            )
            if not inserted:
                return None
            return {"run_id": inserted["id"], "settings": dict(settings)}

def _finish_run(run_id: int, *, status: str, job_id: str | None = None,
                episode_title: str | None = None, error: str | None = None) -> None:
    with _connect() as conn:
        conn.execute(
            """UPDATE studio_automation_runs
               SET status=%s, job_id=%s, episode_title=%s, error=%s, completed_at=NOW()
               WHERE id=%s""",
            (status, job_id, episode_title, (error or "")[:1000] or None, run_id),
        )

def _scheduler_loop(callback: Callable[[dict], tuple[str, str]]) -> None:
    try:
        ensure_schema()
    except Exception:
        logger.exception("Automation scheduler unavailable; DATABASE_URL/schema check failed")
        return
    while True:
        try:
            claimed = _claim_due_run()
            if claimed:
                run_id = claimed["run_id"]
                try:
                    job_id, title = callback(claimed["settings"])
                    _finish_run(run_id, status="queued", job_id=job_id, episode_title=title)
                except Exception as exc:
                    logger.exception("Scheduled episode run %s failed", run_id)
                    _finish_run(run_id, status="blocked_or_failed", error=str(exc))
        except Exception:
            logger.exception("Automation scheduler poll failed")
        time.sleep(30)

def start_scheduler(callback: Callable[[dict], tuple[str, str]]) -> bool:
    """Start at most one scheduler thread per process; no-op without DATABASE_URL."""
    global _scheduler_started
    if not _database_url():
        logger.warning("DATABASE_URL missing; durable automation scheduler remains unavailable")
        return False
    with _scheduler_lock:
        if _scheduler_started:
            return True
        thread = threading.Thread(
            target=_scheduler_loop, args=(callback,),
            name="durable-episode-scheduler", daemon=True,
        )
        thread.start()
        _scheduler_started = True
    return True
