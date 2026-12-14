"""Persistent, idempotent schedule ledger for Kids YouTube Studio."""
from __future__ import annotations

import os
from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row


def _connect():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    return psycopg.connect(database_url, row_factory=dict_row, connect_timeout=8)


def ensure_schema() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS studio_automation_runs (
                run_date DATE PRIMARY KEY,
                title TEXT NOT NULL,
                topic TEXT NOT NULL,
                source TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                job_id TEXT UNIQUE,
                auto_upload BOOLEAN NOT NULL DEFAULT FALSE,
                error_text TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )


def get_recent_titles(limit: int = 100) -> list[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT title FROM studio_automation_runs ORDER BY run_date DESC LIMIT %s",
            (limit,),
        ).fetchall()
    return [row["title"] for row in rows]


def record_scheduled_run(*, run_date: date, title: str, topic: str, source: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            """
            INSERT INTO studio_automation_runs (run_date, title, topic, source, status)
            VALUES (%s, %s, %s, %s, 'scheduled')
            ON CONFLICT (run_date) DO UPDATE
                SET title = EXCLUDED.title,
                    topic = EXCLUDED.topic,
                    source = EXCLUDED.source,
                    status = 'scheduled',
                    job_id = NULL,
                    error_text = NULL,
                    updated_at = NOW()
                WHERE studio_automation_runs.status IN ('deferred', 'failed')
            RETURNING run_date
            """,
            (run_date, title, topic, source),
        ).fetchone()
    return row is not None


def attach_job(run_date: date, job_id: str, *, auto_upload: bool) -> None:
    with _connect() as conn:
        conn.execute(
            """
            UPDATE studio_automation_runs
            SET job_id = %s, status = 'queued', auto_upload = %s, error_text = NULL, updated_at = NOW()
            WHERE run_date = %s
            """,
            (job_id, auto_upload, run_date),
        )


def update_by_date(run_date: date, *, status: str, error: str | None = None) -> None:
    with _connect() as conn:
        conn.execute(
            """
            UPDATE studio_automation_runs
            SET status = %s, error_text = %s, updated_at = NOW()
            WHERE run_date = %s
            """,
            (status, error, run_date),
        )


def update_by_job_id(job_id: str, *, status: str, error: str | None = None) -> None:
    with _connect() as conn:
        conn.execute(
            """
            UPDATE studio_automation_runs
            SET status = %s, error_text = %s, updated_at = NOW()
            WHERE job_id = %s
            """,
            (status, error, job_id),
        )


def list_recent_runs(limit: int = 10) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT run_date, title, source, status, job_id, auto_upload, error_text, created_at, updated_at
            FROM studio_automation_runs
            ORDER BY run_date DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
