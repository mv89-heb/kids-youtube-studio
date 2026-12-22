"""Durable, idempotent scene-plan storage for the AI Video Hub.

This store persists plans and scene checkpoints only. It does not invoke providers,
consume credits, or automatically retry ambiguous submissions.
"""
from __future__ import annotations

import os
from typing import Any, Literal

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SubmissionState = Literal["not_submitted", "accepted", "rejected", "unknown"]


def _connect():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    return psycopg.connect(database_url, row_factory=dict_row, connect_timeout=8)


def ensure_schema() -> None:
    """Create additive tables/indexes. Existing application tables are untouched."""
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS studio_video_hub_jobs (
                job_id TEXT PRIMARY KEY,
                topic TEXT,
                status TEXT NOT NULL DEFAULT 'planned'
                    CHECK (status IN ('planned', 'queued', 'running', 'completed', 'failed', 'blocked')),
                duration_minutes INTEGER NOT NULL CHECK (duration_minutes BETWEEN 1 AND 30),
                scene_count INTEGER NOT NULL CHECK (scene_count > 0),
                segment_count INTEGER NOT NULL CHECK (segment_count > 0),
                plan JSONB NOT NULL,
                error_text TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS studio_video_hub_scenes (
                job_id TEXT NOT NULL REFERENCES studio_video_hub_jobs(job_id) ON DELETE CASCADE,
                scene_number INTEGER NOT NULL CHECK (scene_number > 0),
                segment_number INTEGER NOT NULL CHECK (segment_number > 0),
                start_seconds INTEGER NOT NULL CHECK (start_seconds >= 0),
                duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
                continuity_group TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'running', 'completed', 'failed', 'submission_unknown', 'blocked')),
                submission_state TEXT NOT NULL DEFAULT 'not_submitted'
                    CHECK (submission_state IN ('not_submitted', 'accepted', 'rejected', 'unknown')),
                provider_id TEXT,
                model_id TEXT,
                worker_id TEXT,
                output_uri TEXT,
                output_sha256 TEXT,
                error_text TEXT,
                attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
                started_at TIMESTAMPTZ,
                completed_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (job_id, scene_number)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_studio_video_hub_scenes_claim
            ON studio_video_hub_scenes (job_id, status, scene_number)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_studio_video_hub_jobs_recent
            ON studio_video_hub_jobs (created_at DESC)
            """
        )


def create_plan(job_id: str, plan: dict, *, topic: str | None = None) -> bool:
    """Persist a plan exactly once; conflict never overwrites existing progress."""
    with _connect() as conn:
        inserted = conn.execute(
            """
            INSERT INTO studio_video_hub_jobs
                (job_id, topic, status, duration_minutes, scene_count, segment_count, plan)
            VALUES (%s, %s, 'queued', %s, %s, %s, %s)
            ON CONFLICT (job_id) DO NOTHING
            RETURNING job_id
            """,
            (
                job_id,
                topic,
                plan["duration_minutes"],
                plan["scene_count"],
                plan["segment_count"],
                Jsonb(plan),
            ),
        ).fetchone()
        if inserted is None:
            return False

        for scene in plan["scenes"]:
            conn.execute(
                """
                INSERT INTO studio_video_hub_scenes
                    (job_id, scene_number, segment_number, start_seconds,
                     duration_seconds, continuity_group, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'queued')
                ON CONFLICT (job_id, scene_number) DO NOTHING
                """,
                (
                    job_id,
                    scene["scene_number"],
                    scene["segment_number"],
                    scene["start_seconds"],
                    scene["duration_seconds"],
                    scene["continuity_group"],
                ),
            )
    return True


def get_job(job_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT job_id, topic, status, duration_minutes, scene_count,
                   segment_count, plan, error_text, created_at, updated_at
            FROM studio_video_hub_jobs
            WHERE job_id = %s
            """,
            (job_id,),
        ).fetchone()
    return dict(row) if row else None


def list_scenes(job_id: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT scene_number, segment_number, start_seconds, duration_seconds,
                   continuity_group, status, submission_state, provider_id, model_id,
                   worker_id, output_uri, output_sha256, error_text, attempt_count,
                   started_at, completed_at, created_at, updated_at
            FROM studio_video_hub_scenes
            WHERE job_id = %s
            ORDER BY scene_number
            """,
            (job_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _refresh_job_status(job_id: str) -> None:
    """Keep the parent job state consistent with its scene checkpoints."""
    with _connect() as conn:
        conn.execute(
            """
            UPDATE studio_video_hub_jobs AS job
            SET status = CASE
                WHEN EXISTS (SELECT 1 FROM studio_video_hub_scenes WHERE job_id = %s AND status = 'running') THEN 'running'
                WHEN EXISTS (SELECT 1 FROM studio_video_hub_scenes WHERE job_id = %s AND status = 'queued') THEN 'queued'
                WHEN EXISTS (SELECT 1 FROM studio_video_hub_scenes WHERE job_id = %s AND status IN ('submission_unknown', 'blocked')) THEN 'blocked'
                WHEN EXISTS (SELECT 1 FROM studio_video_hub_scenes WHERE job_id = %s AND status = 'failed') THEN 'failed'
                WHEN NOT EXISTS (SELECT 1 FROM studio_video_hub_scenes WHERE job_id = %s AND status <> 'completed') THEN 'completed'
                ELSE 'planned'
            END,
            updated_at = NOW()
            WHERE job.job_id = %s
            """,
            (job_id, job_id, job_id, job_id, job_id, job_id),
        )


def renew_scene_lease(job_id: str, scene_number: int, worker_id: str) -> bool:
    """Extend a running scene lease; only the worker that owns it may send heartbeats."""
    if not worker_id or len(worker_id) > 120:
        raise ValueError("worker_id must be a non-empty identifier of at most 120 characters")
    with _connect() as conn:
        row = conn.execute(
            """
            UPDATE studio_video_hub_scenes
            SET updated_at = NOW()
            WHERE job_id = %s AND scene_number = %s
              AND status = 'running' AND worker_id = %s
            RETURNING scene_number
            """,
            (job_id, scene_number, worker_id),
        ).fetchone()
    return row is not None


def mark_expired_leases_unknown(job_id: str, *, lease_seconds: int = 900) -> int:
    """Quarantine stale, unrenewed running scenes; never requeue ambiguous submissions."""
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds < 60:
        raise ValueError("lease_seconds must be an integer of at least 60")
    with _connect() as conn:
        rows = conn.execute(
            """
            UPDATE studio_video_hub_scenes
            SET status = 'submission_unknown',
                submission_state = 'unknown',
                error_text = 'Worker lease expired; provider submission outcome requires manual reconciliation.',
                updated_at = NOW()
            WHERE job_id = %s AND status = 'running'
              AND updated_at < NOW() - make_interval(secs => %s)
            RETURNING scene_number
            """,
            (job_id, lease_seconds),
        ).fetchall()
    if rows:
        _refresh_job_status(job_id)
    return len(rows)


def claim_next_scene(job_id: str, worker_id: str) -> dict[str, Any] | None:
    """Atomically claim one queued scene; concurrent workers cannot claim the same row."""
    if not worker_id or len(worker_id) > 120:
        raise ValueError("worker_id must be a non-empty identifier of at most 120 characters")
    with _connect() as conn:
        row = conn.execute(
            """
            WITH next_scene AS (
                SELECT job_id, scene_number
                FROM studio_video_hub_scenes
                WHERE job_id = %s AND status = 'queued'
                ORDER BY scene_number
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE studio_video_hub_scenes AS scene
            SET status = 'running',
                worker_id = %s,
                attempt_count = scene.attempt_count + 1,
                started_at = NOW(),
                updated_at = NOW(),
                error_text = NULL
            FROM next_scene
            WHERE scene.job_id = next_scene.job_id
              AND scene.scene_number = next_scene.scene_number
            RETURNING scene.*
            """,
            (job_id, worker_id),
        ).fetchone()
    if row:
        _refresh_job_status(job_id)
    return dict(row) if row else None


def complete_scene(
    job_id: str,
    scene_number: int,
    worker_id: str,
    *,
    provider_id: str,
    model_id: str,
    output_uri: str,
    output_sha256: str,
) -> bool:
    """Mark a running scene complete only for the worker that owns its lease."""
    with _connect() as conn:
        row = conn.execute(
            """
            UPDATE studio_video_hub_scenes
            SET status = 'completed',
                submission_state = 'accepted',
                provider_id = %s,
                model_id = %s,
                output_uri = %s,
                output_sha256 = %s,
                completed_at = NOW(),
                updated_at = NOW(),
                error_text = NULL
            WHERE job_id = %s AND scene_number = %s
              AND status = 'running' AND worker_id = %s
            RETURNING scene_number
            """,
            (provider_id, model_id, output_uri, output_sha256, job_id, scene_number, worker_id),
        ).fetchone()
    if row:
        _refresh_job_status(job_id)
    return row is not None


def fail_scene(
    job_id: str,
    scene_number: int,
    worker_id: str,
    *,
    error: str,
    submission_state: SubmissionState,
) -> bool:
    """Record failure. Unknown submission outcomes become non-retryable submission_unknown."""
    if submission_state not in ("not_submitted", "accepted", "rejected", "unknown"):
        raise ValueError("invalid submission_state")
    scene_status = "submission_unknown" if submission_state == "unknown" else "failed"
    with _connect() as conn:
        row = conn.execute(
            """
            UPDATE studio_video_hub_scenes
            SET status = %s,
                submission_state = %s,
                error_text = %s,
                updated_at = NOW()
            WHERE job_id = %s AND scene_number = %s
              AND status = 'running' AND worker_id = %s
            RETURNING scene_number
            """,
            (scene_status, submission_state, error[:2000], job_id, scene_number, worker_id),
        ).fetchone()
    if row:
        _refresh_job_status(job_id)
    return row is not None


def requeue_failed_scene(job_id: str, scene_number: int) -> bool:
    """Explicit retry for definitive failures only; ambiguous submissions never requeue."""
    with _connect() as conn:
        row = conn.execute(
            """
            UPDATE studio_video_hub_scenes
            SET status = 'queued',
                worker_id = NULL,
                error_text = NULL,
                updated_at = NOW()
            WHERE job_id = %s AND scene_number = %s
              AND status = 'failed'
              AND submission_state IN ('not_submitted', 'rejected')
            RETURNING scene_number
            """,
            (job_id, scene_number),
        ).fetchone()
    if row:
        _refresh_job_status(job_id)
    return row is not None
