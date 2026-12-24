"""Durable storage layer for job state and artifact *metadata*.

Why this exists
---------------
Job state used to live only in the in-memory ``_JOBS`` dict in
``app.main`` and export files only under ``/tmp``.  On Render (free plan)
the filesystem is ephemeral: a restart/redeploy wipes both, so job
history, queue state and download metadata disappeared.

What this layer does (and deliberately does not do)
---------------------------------------------------
* Persists job records (the exact dict shape the Worker already uses:
  ``job_id``, ``status``, ``progress``, ``message``, ``logs``,
  ``result``, ``error``, ...) and small artifact metadata rows
  (kind / filename / size / expiry) so state survives a restart.
* Does **not** store video files.  Per the product decision, generated
  videos are short-lived downloads in ``/tmp`` (12h TTL, capped count);
  only their metadata is recorded here.  After a restart on a fresh
  container the metadata survives but the file is gone, and the
  download endpoints correctly return 404 ("expired").

Backends ($0 only)
------------------
``create_job_store_from_env`` picks, in ``auto`` mode:

1. ``DATABASE_URL`` set  -> :class:`PostgresJobStore`
   (external Postgres; this is the only option that survives a Render
   restart/redeploy.  ``render.yaml`` already declares ``DATABASE_URL``
   as ``sync: false`` and ``psycopg`` is already a dependency, shared
   with ``automation_store`` / ``video_hub_store``.  A free-tier
   external Postgres, e.g. Supabase/Neon, fits the $0 rule -- check the
   provider's current free-tier limits before relying on it.)
2. ``JOB_STORE_DB_PATH`` (or ``DATA_DIR``) set -> :class:`SqliteJobStore`
   (durable across process restarts on the same disk; useful locally.
   On Render's ephemeral disk it does *not* survive a redeploy.)
3. Neither -> :class:`MemoryJobStore` (previous behaviour, not durable;
   a loud warning is logged by the caller).

``JOB_STORE_BACKEND`` may force ``postgres`` / ``sqlite`` / ``memory``.
No paid service, disk or add-on is ever required by this module.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol

ACTIVE_STATUSES = ("queued", "running")


def _json_safe(value: Any) -> Any:
    """Recursively convert a job/artifact payload to JSON-safe values.

    The Worker stores plain dicts, but ``result`` may contain ``Path``
    or datetime values depending on the pipeline path; those become
    strings instead of crashing persistence.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (Path, datetime, date)):
        return str(value)
    return str(value)


class JobStore(Protocol):
    """Interface every backend implements; ``app.main`` depends only on this."""

    backend: str
    #: Survives a process restart on the same machine/disk.
    persistent: bool
    #: Survives a Render restart/redeploy (ephemeral filesystem wiped).
    render_durable: bool

    def ensure_schema(self) -> None: ...
    def upsert_job(self, job: Mapping[str, Any]) -> None: ...
    def get_job(self, job_id: str) -> Optional[dict]: ...
    def list_jobs(self, limit: int = 25) -> list[dict]: ...
    def delete_job(self, job_id: str) -> None: ...
    def prune_jobs(self, keep: int) -> None: ...
    def upsert_artifact(self, artifact: Mapping[str, Any]) -> None: ...
    def list_artifacts(self) -> list[dict]: ...
    def delete_artifact(self, job_id: str, kind: str) -> None: ...
    def describe(self) -> dict: ...


class _BaseStore:
    backend = "base"
    persistent = False
    render_durable = False

    def describe(self) -> dict:
        return {
            "backend": self.backend,
            "persistent": self.persistent,
            "render_durable": self.render_durable,
        }


class MemoryJobStore(_BaseStore):
    """Previous behaviour: process-local only. Explicit fallback, never silent."""

    backend = "memory"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._artifacts: dict[tuple[str, str], dict] = {}

    def ensure_schema(self) -> None:
        return None

    def upsert_job(self, job: Mapping[str, Any]) -> None:
        record = _json_safe(dict(job))
        with self._lock:
            self._jobs[str(record["job_id"])] = record

    def get_job(self, job_id: str) -> Optional[dict]:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def list_jobs(self, limit: int = 25) -> list[dict]:
        with self._lock:
            jobs = list(self._jobs.values())
        jobs.sort(key=lambda j: float(j.get("last_activity_ts") or 0))
        return [dict(j) for j in jobs[-limit:]]

    def delete_job(self, job_id: str) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)

    def prune_jobs(self, keep: int) -> None:
        with self._lock:
            if len(self._jobs) <= keep:
                return
            ordered = sorted(
                self._jobs.values(),
                key=lambda j: float(j.get("last_activity_ts") or 0),
            )
            excess = len(self._jobs) - keep
            for job in ordered:
                if excess <= 0:
                    break
                if job.get("status") in ACTIVE_STATUSES:
                    continue
                self._jobs.pop(str(job["job_id"]), None)
                excess -= 1

    def upsert_artifact(self, artifact: Mapping[str, Any]) -> None:
        record = _json_safe(dict(artifact))
        with self._lock:
            self._artifacts[(str(record["job_id"]), str(record["kind"]))] = record

    def list_artifacts(self) -> list[dict]:
        with self._lock:
            return [dict(a) for a in self._artifacts.values()]

    def delete_artifact(self, job_id: str, kind: str) -> None:
        with self._lock:
            self._artifacts.pop((job_id, kind), None)


class SqliteJobStore(_BaseStore):
    """Local file-backed store (stdlib sqlite3, $0).

    Durable across process restarts on the same disk.  On Render free
    the disk is ephemeral, so this alone does not survive a redeploy --
    use Postgres there.  WAL mode + a lock keep the single web process
    (worker threads included) consistent.
    """

    backend = "sqlite"
    persistent = True
    render_durable = False

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def ensure_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS studio_jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT '',
                    payload TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS studio_artifacts (
                    job_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (job_id, kind)
                )
                """
            )

    def upsert_job(self, job: Mapping[str, Any]) -> None:
        record = _json_safe(dict(job))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO studio_jobs (job_id, status, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status = excluded.status,
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (
                    str(record["job_id"]),
                    str(record.get("status") or ""),
                    json.dumps(record, ensure_ascii=False),
                    time.time(),
                ),
            )

    def get_job(self, job_id: str) -> Optional[dict]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM studio_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def list_jobs(self, limit: int = 25) -> list[dict]:
        # Newest window, returned oldest-first (insertion order of the old dict).
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM studio_jobs ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        rows.reverse()
        return [json.loads(row[0]) for row in rows]

    def delete_job(self, job_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM studio_jobs WHERE job_id = ?", (job_id,))

    def prune_jobs(self, keep: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                DELETE FROM studio_jobs
                WHERE job_id IN (
                    SELECT job_id FROM studio_jobs
                    WHERE status NOT IN (?, ?)
                    ORDER BY updated_at DESC
                    LIMIT -1 OFFSET ?
                )
                """,
                (*ACTIVE_STATUSES, int(keep)),
            )

    def upsert_artifact(self, artifact: Mapping[str, Any]) -> None:
        record = _json_safe(dict(artifact))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO studio_artifacts (job_id, kind, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(job_id, kind) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (
                    str(record["job_id"]),
                    str(record["kind"]),
                    json.dumps(record, ensure_ascii=False),
                    time.time(),
                ),
            )

    def list_artifacts(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM studio_artifacts ORDER BY updated_at ASC"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def delete_artifact(self, job_id: str, kind: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM studio_artifacts WHERE job_id = ? AND kind = ?",
                (job_id, kind),
            )


class PostgresJobStore(_BaseStore):
    """External Postgres via the existing ``DATABASE_URL`` (psycopg).

    This is the Render-durable path: state lives outside the ephemeral
    container.  Construction is lazy (no connection), so importing the
    app never blocks on the database; failures surface on use and are
    logged by the caller without breaking job execution.
    """

    backend = "postgres"
    persistent = True
    render_durable = True

    def __init__(self, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("DATABASE_URL is not configured.")
        self._database_url = database_url.strip()
        self._schema_ready = False
        self._lock = threading.Lock()

    def _connect(self):
        import psycopg  # already a project dependency
        from psycopg.rows import dict_row

        return psycopg.connect(
            self._database_url, row_factory=dict_row, connect_timeout=8
        )

    def ensure_schema(self) -> None:
        with self._lock:
            if self._schema_ready:
                return
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS studio_jobs (
                        job_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL DEFAULT '',
                        payload JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS studio_artifacts (
                        job_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        payload JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (job_id, kind)
                    )
                    """
                )
            self._schema_ready = True

    def upsert_job(self, job: Mapping[str, Any]) -> None:
        from psycopg.types.json import Jsonb

        record = _json_safe(dict(job))
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO studio_jobs (job_id, status, payload, updated_at)
                VALUES (%s, %s, %s, NOW())
                ON CONFLICT (job_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    payload = EXCLUDED.payload,
                    updated_at = NOW()
                """,
                (str(record["job_id"]), str(record.get("status") or ""), Jsonb(record)),
            )

    def get_job(self, job_id: str) -> Optional[dict]:
        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM studio_jobs WHERE job_id = %s", (job_id,)
            ).fetchone()
        return dict(row["payload"]) if row else None

    def list_jobs(self, limit: int = 25) -> list[dict]:
        self.ensure_schema()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload FROM (
                    SELECT payload, updated_at FROM studio_jobs
                    ORDER BY updated_at DESC LIMIT %s
                ) recent ORDER BY updated_at ASC
                """,
                (int(limit),),
            ).fetchall()
        return [dict(row["payload"]) for row in rows]

    def delete_job(self, job_id: str) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute("DELETE FROM studio_jobs WHERE job_id = %s", (job_id,))

    def prune_jobs(self, keep: int) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                DELETE FROM studio_jobs
                WHERE job_id IN (
                    SELECT job_id FROM studio_jobs
                    WHERE status NOT IN (%s, %s)
                    ORDER BY updated_at DESC
                    OFFSET %s
                )
                """,
                (*ACTIVE_STATUSES, int(keep)),
            )

    def upsert_artifact(self, artifact: Mapping[str, Any]) -> None:
        from psycopg.types.json import Jsonb

        record = _json_safe(dict(artifact))
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO studio_artifacts (job_id, kind, payload, updated_at)
                VALUES (%s, %s, %s, NOW())
                ON CONFLICT (job_id, kind) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = NOW()
                """,
                (str(record["job_id"]), str(record["kind"]), Jsonb(record)),
            )

    def list_artifacts(self) -> list[dict]:
        self.ensure_schema()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM studio_artifacts ORDER BY updated_at ASC"
            ).fetchall()
        return [dict(row["payload"]) for row in rows]

    def delete_artifact(self, job_id: str, kind: str) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM studio_artifacts WHERE job_id = %s AND kind = %s",
                (job_id, kind),
            )


def create_job_store_from_env(env: Optional[Mapping[str, str]] = None) -> JobStore:
    """Build the store selected by environment; never requires payment.

    ``JOB_STORE_BACKEND=auto`` (default): Postgres if ``DATABASE_URL``
    is set, else SQLite if ``JOB_STORE_DB_PATH``/``DATA_DIR`` is set,
    else in-memory.  Explicit backends raise ``ValueError`` when their
    required setting is missing, so misconfiguration is visible.
    """
    env = os.environ if env is None else env
    backend = (env.get("JOB_STORE_BACKEND") or "auto").strip().lower()
    database_url = (env.get("DATABASE_URL") or "").strip()
    sqlite_path = (env.get("JOB_STORE_DB_PATH") or "").strip()
    if not sqlite_path and (env.get("DATA_DIR") or "").strip():
        sqlite_path = str(Path(env["DATA_DIR"].strip()) / "studio-jobs.sqlite3")

    if backend == "postgres" or (backend == "auto" and database_url):
        if not database_url:
            raise ValueError(
                "JOB_STORE_BACKEND=postgres requires DATABASE_URL "
                "(external free Postgres; see docs/DURABLE_STORAGE_HE.md)."
            )
        return PostgresJobStore(database_url)
    if backend == "sqlite" or (backend == "auto" and sqlite_path):
        if not sqlite_path:
            raise ValueError(
                "JOB_STORE_BACKEND=sqlite requires JOB_STORE_DB_PATH or DATA_DIR."
            )
        return SqliteJobStore(sqlite_path)
    if backend in {"auto", "memory"}:
        return MemoryJobStore()
    raise ValueError(f"Unknown JOB_STORE_BACKEND: {backend!r}")
