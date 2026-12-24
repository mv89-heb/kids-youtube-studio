"""Standalone worker that executes persisted AI Video Hub episode plans.

The worker consumes the scene checkpoints written by ``app.video_hub_store``
(episodes up to 30 minutes, split into segments of up to 5 minutes, checkpointed
per scene). It is deliberately fail-closed and $0-only:

* No executor is enabled by default. The CLI refuses to claim any scene until
  an operator explicitly selects an executor, so a plan can never be marked
  complete by accident or by a placeholder nobody asked for.
* Claims are atomic (``claim_next_scene`` / ``FOR UPDATE SKIP LOCKED`` in the
  store) and completion/failure only succeed for the worker that owns the
  scene lease. A per-job PostgreSQL advisory lock additionally serializes
  workers on the same episode so scenes execute strictly in plan order.
* While a scene executes, a heartbeat thread renews its lease. If renewal
  reports the lease is gone, the worker does not mark the scene complete.
* Crash resume: on every cycle, running scenes whose lease expired are
  quarantined as ``submission_unknown`` by the store. They are *never*
  requeued or retried automatically, because the provider submission outcome
  is ambiguous. Queued scenes of a blocked episode are not executed past an
  unknown/failed scene (continuity), and definitive failures are only
  requeued when the operator explicitly passes ``requeue_failed`` (the store
  itself refuses to requeue ambiguous submissions).
* Executor results are validated (non-empty provider/model/output URI and a
  real SHA-256 hex digest) before a scene may be marked complete. An executor
  that raises an unclassified error is treated as an unknown submission, not
  as a retryable failure.

Run it as a module, for example one bounded cycle suitable for cron::

    python -m app.video_hub_worker --executor ffmpeg-placeholder \
        --output-dir out/video-hub --once

or as a long-lived poller with ``--loop``. ``DATABASE_URL`` must point at the
same PostgreSQL database the web app persists plans to.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal, Protocol

logger = logging.getLogger("video_hub_worker")

SubmissionState = Literal["not_submitted", "accepted", "rejected", "unknown"]
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# Advisory-lock namespace ("KYS") so worker locks cannot collide with other
# advisory locks the application might take on the same database.
_LOCK_NAMESPACE = 0x4B5953


# ---------------------------------------------------------------------------
# Executor contract
# ---------------------------------------------------------------------------

class ExecutionError(Exception):
    """Base class for executor failures that classify their submission state."""

    submission_state: SubmissionState = "unknown"


class DefinitiveExecutionError(ExecutionError):
    """The provider definitively did not accept the work; safe to requeue
    later, but only on explicit operator request."""

    def __init__(self, message: str, *, submission_state: SubmissionState = "not_submitted"):
        if submission_state not in ("not_submitted", "rejected"):
            raise ValueError(
                "DefinitiveExecutionError requires submission_state "
                "'not_submitted' or 'rejected'; use UnknownSubmissionError otherwise"
            )
        super().__init__(message)
        self.submission_state = submission_state


class UnknownSubmissionError(ExecutionError):
    """The request may or may not have reached the provider (timeout after
    submit, connection dropped mid-response, ...). Never auto-retried."""

    submission_state: SubmissionState = "unknown"


@dataclass(frozen=True)
class SceneContext:
    """Everything an executor needs for one scene, and nothing it must guess."""

    job_id: str
    topic: str | None
    scene_number: int
    segment_number: int
    start_seconds: int
    duration_seconds: int
    continuity_group: str
    attempt_count: int
    worker_id: str
    # Set when the heartbeat learns this worker no longer owns the lease.
    # Long-running executors should poll it and abandon work promptly.
    lease_lost: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)

    @property
    def idempotency_key(self) -> str:
        """Stable across attempts/workers: pass to providers that dedupe."""
        return f"video-hub:{self.job_id}:scene-{self.scene_number}"


@dataclass(frozen=True)
class ExecutionResult:
    provider_id: str
    model_id: str
    output_uri: str
    output_sha256: str


class SceneExecutor(Protocol):
    def execute(self, ctx: SceneContext) -> ExecutionResult:
        """Produce the scene output or raise a classified ExecutionError."""
        ...


class Store(Protocol):
    """The subset of ``app.video_hub_store`` the worker depends on."""

    def get_job(self, job_id: str) -> dict[str, Any] | None: ...
    def list_scenes(self, job_id: str) -> list[dict[str, Any]]: ...
    def mark_expired_leases_unknown(self, job_id: str, *, lease_seconds: int = 900) -> int: ...
    def claim_next_scene(self, job_id: str, worker_id: str) -> dict[str, Any] | None: ...
    def renew_scene_lease(self, job_id: str, scene_number: int, worker_id: str) -> bool: ...
    def complete_scene(self, job_id: str, scene_number: int, worker_id: str, *,
                       provider_id: str, model_id: str, output_uri: str,
                       output_sha256: str) -> bool: ...
    def fail_scene(self, job_id: str, scene_number: int, worker_id: str, *,
                   error: str, submission_state: SubmissionState) -> bool: ...
    def requeue_failed_scene(self, job_id: str, scene_number: int) -> bool: ...


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

@dataclass
class SceneOutcome:
    scene_number: int
    segment_number: int
    outcome: str  # completed | failed | submission_unknown | lease_lost
    detail: str = ""


@dataclass
class JobReport:
    job_id: str
    outcome: str = "idle"  # completed|blocked_unknown|blocked_failed|waiting_running|
    #                        budget_reached|skipped_locked|not_found|no_scenes|error|idle
    quarantined_expired: int = 0
    requeued: int = 0
    scenes: list[SceneOutcome] = field(default_factory=list)
    detail: str = ""

    @property
    def completed_count(self) -> int:
        return sum(1 for s in self.scenes if s.outcome == "completed")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WorkerReport:
    worker_id: str
    jobs: list[JobReport] = field(default_factory=list)

    @property
    def has_blockers(self) -> bool:
        return any(
            job.outcome in ("blocked_unknown", "blocked_failed", "error")
            or any(s.outcome != "completed" for s in job.scenes)
            for job in self.jobs
        )

    def to_dict(self) -> dict[str, Any]:
        return {"worker_id": self.worker_id, "jobs": [job.to_dict() for job in self.jobs]}


# ---------------------------------------------------------------------------
# Heartbeat
# ---------------------------------------------------------------------------

class _Heartbeat:
    """Renews one scene lease until stopped or the lease is reported lost."""

    def __init__(self, renew: Callable[[], bool], interval_seconds: float,
                 lease_lost: threading.Event):
        self._renew = renew
        self._interval = interval_seconds
        self._lease_lost = lease_lost
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="video-hub-heartbeat", daemon=True)
        self.renewals = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=max(1.0, self._interval * 2))

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                owned = self._renew()
            except Exception:  # transient DB error: keep trying, complete() will arbitrate
                logger.warning("scene lease heartbeat failed; will retry", exc_info=True)
                continue
            if not owned:
                logger.error("scene lease lost; heartbeat stopping")
                self._lease_lost.set()
                return
            self.renewals += 1


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------

def _default_worker_id() -> str:
    host = re.sub(r"[^A-Za-z0-9_.-]+", "-", socket.gethostname())[:40] or "host"
    return f"{host}-{os.getpid()}-{uuid.uuid4().hex[:8]}"[:120]


class VideoHubWorker:
    """Executes queued scenes of persisted episode plans, in plan order."""

    def __init__(
        self,
        store: Store,
        executor: SceneExecutor,
        *,
        worker_id: str | None = None,
        lease_seconds: int = 900,
        heartbeat_seconds: float = 30.0,
        requeue_failed: bool = False,
        discover_jobs: Callable[[], list[str]] | None = None,
        job_lock_factory: Callable[[str], Any | None] | None = None,
    ):
        if executor is None:
            raise ValueError("an executor is required; refusing to claim scenes without one")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds < 60:
            raise ValueError("lease_seconds must be an integer of at least 60")
        if not 0 < heartbeat_seconds < lease_seconds:
            raise ValueError("heartbeat_seconds must be positive and shorter than lease_seconds")
        self.store = store
        self.executor = executor
        self.worker_id = (worker_id or _default_worker_id()).strip()
        if not self.worker_id or len(self.worker_id) > 120:
            raise ValueError("worker_id must be a non-empty identifier of at most 120 characters")
        self.lease_seconds = lease_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.requeue_failed = requeue_failed
        self._discover_jobs = discover_jobs
        self._job_lock_factory = job_lock_factory

    # -- public entry points ------------------------------------------------

    def run_once(self, job_ids: list[str] | None = None, *,
                 max_scenes_per_job: int | None = None) -> WorkerReport:
        """One bounded cycle over the given (or discovered) jobs."""
        if job_ids is None:
            if self._discover_jobs is None:
                raise ValueError("job_ids or a discover_jobs callable is required")
            job_ids = self._discover_jobs()
        report = WorkerReport(worker_id=self.worker_id)
        for job_id in job_ids:
            try:
                report.jobs.append(self.run_job(job_id, max_scenes=max_scenes_per_job))
            except Exception as exc:  # one broken job must not starve the rest
                logger.exception("job %s failed unexpectedly", job_id)
                report.jobs.append(JobReport(job_id=job_id, outcome="error",
                                             detail=f"{type(exc).__name__}: {exc}"))
        return report

    def run_forever(self, *, poll_seconds: float = 30.0,
                    stop_event: threading.Event | None = None,
                    max_cycles: int | None = None,
                    max_scenes_per_job: int | None = None) -> WorkerReport:
        """Poll for runnable jobs until stopped (SIGTERM/SIGINT via CLI)."""
        if poll_seconds <= 0:
            raise ValueError("poll_seconds must be positive")
        stop = stop_event or threading.Event()
        aggregate = WorkerReport(worker_id=self.worker_id)
        cycles = 0
        while not stop.is_set():
            cycle = self.run_once(max_scenes_per_job=max_scenes_per_job)
            aggregate.jobs.extend(cycle.jobs)
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            stop.wait(poll_seconds)
        return aggregate

    def run_job(self, job_id: str, *, max_scenes: int | None = None) -> JobReport:
        if max_scenes is not None and max_scenes < 1:
            raise ValueError("max_scenes must be at least 1 when given")
        lock = self._job_lock_factory(job_id) if self._job_lock_factory else None
        if self._job_lock_factory is not None and lock is None:
            return JobReport(job_id=job_id, outcome="skipped_locked",
                             detail="another worker holds this job")
        if lock is None:
            return self._run_job_locked(job_id, max_scenes=max_scenes)
        with lock:
            return self._run_job_locked(job_id, max_scenes=max_scenes)

    # -- internals ----------------------------------------------------------

    def _run_job_locked(self, job_id: str, *, max_scenes: int | None) -> JobReport:
        report = JobReport(job_id=job_id)
        job = self.store.get_job(job_id)
        if job is None:
            report.outcome = "not_found"
            return report
        topic = job.get("topic")

        # Crash resume, step 1: quarantine expired running scenes. The store
        # marks them submission_unknown; they are never requeued from here.
        report.quarantined_expired = self.store.mark_expired_leases_unknown(
            job_id, lease_seconds=self.lease_seconds)
        if report.quarantined_expired:
            logger.warning("job %s: %d expired scene lease(s) quarantined as "
                           "submission_unknown; manual reconciliation required",
                           job_id, report.quarantined_expired)

        requeue_attempted = False
        while True:
            scenes = self.store.list_scenes(job_id)
            if not scenes:
                report.outcome = "no_scenes"
                return report

            unknown = [s for s in scenes if s["status"] in ("submission_unknown", "blocked")]
            if unknown:
                report.outcome = "blocked_unknown"
                report.detail = (
                    f"scene(s) {[s['scene_number'] for s in unknown]} have an unknown "
                    "provider submission outcome; not retrying automatically")
                return report

            failed = [s for s in scenes if s["status"] == "failed"]
            if failed:
                requeueable = [s for s in failed
                               if s.get("submission_state") in ("not_submitted", "rejected")]
                if self.requeue_failed and not requeue_attempted and len(requeueable) == len(failed):
                    requeue_attempted = True
                    for scene in requeueable:
                        if self.store.requeue_failed_scene(job_id, scene["scene_number"]):
                            report.requeued += 1
                    if report.requeued:
                        continue
                report.outcome = "blocked_failed"
                report.detail = (
                    f"scene(s) {[s['scene_number'] for s in failed]} failed definitively; "
                    "rerun with requeue_failed to retry them explicitly")
                return report

            if any(s["status"] == "running" for s in scenes):
                # A live (or not-yet-expired crashed) worker owns a scene.
                # Scenes run in order, so wait rather than claim past it.
                report.outcome = "waiting_running"
                return report

            if not any(s["status"] == "queued" for s in scenes):
                report.outcome = ("completed"
                                  if all(s["status"] == "completed" for s in scenes) else "idle")
                return report

            if max_scenes is not None and len(report.scenes) >= max_scenes:
                report.outcome = "budget_reached"
                return report

            claimed = self.store.claim_next_scene(job_id, self.worker_id)
            if claimed is None:  # lost a race despite the lock; re-evaluate
                report.outcome = "waiting_running"
                return report

            outcome = self._execute_scene(job_id, topic, claimed)
            report.scenes.append(outcome)
            if outcome.outcome != "completed":
                # Fail fast per episode: later scenes depend on continuity.
                report.outcome = ("blocked_unknown" if outcome.outcome == "submission_unknown"
                                  else "blocked_failed" if outcome.outcome == "failed"
                                  else "waiting_running")
                report.detail = outcome.detail
                return report

    def _execute_scene(self, job_id: str, topic: str | None,
                       scene: dict[str, Any]) -> SceneOutcome:
        ctx = SceneContext(
            job_id=job_id,
            topic=topic,
            scene_number=scene["scene_number"],
            segment_number=scene["segment_number"],
            start_seconds=scene["start_seconds"],
            duration_seconds=scene["duration_seconds"],
            continuity_group=scene["continuity_group"],
            attempt_count=scene.get("attempt_count", 1),
            worker_id=self.worker_id,
        )
        heartbeat = _Heartbeat(
            renew=lambda: self.store.renew_scene_lease(job_id, ctx.scene_number, self.worker_id),
            interval_seconds=self.heartbeat_seconds,
            lease_lost=ctx.lease_lost,
        )
        heartbeat.start()
        try:
            result = self.executor.execute(ctx)
        except DefinitiveExecutionError as exc:
            return self._record_failure(ctx, str(exc), exc.submission_state)
        except UnknownSubmissionError as exc:
            return self._record_failure(ctx, str(exc), "unknown")
        except Exception as exc:
            # Unclassified executor errors are ambiguous: the work may have
            # been submitted. Quarantine instead of risking a duplicate.
            logger.exception("executor raised unclassified error for %s", ctx.idempotency_key)
            return self._record_failure(
                ctx, f"unclassified executor error: {type(exc).__name__}: {exc}", "unknown")
        finally:
            # BaseException (KeyboardInterrupt, simulated crash, ...) propagates
            # without touching the scene: it stays 'running' and lease expiry
            # will quarantine it, exactly like a real process death.
            heartbeat.stop()

        problem = _validate_result(result)
        if problem:
            return self._record_failure(
                ctx, f"executor returned an unverifiable result: {problem}", "unknown")

        if ctx.lease_lost.is_set():
            return SceneOutcome(ctx.scene_number, ctx.segment_number, "lease_lost",
                                "lease lost during execution; not marking complete")
        completed = self.store.complete_scene(
            job_id, ctx.scene_number, self.worker_id,
            provider_id=result.provider_id, model_id=result.model_id,
            output_uri=result.output_uri, output_sha256=result.output_sha256)
        if not completed:
            return SceneOutcome(ctx.scene_number, ctx.segment_number, "lease_lost",
                                "completion rejected: lease no longer owned by this worker")
        logger.info("job %s scene %d (segment %d) completed via %s",
                    job_id, ctx.scene_number, ctx.segment_number, result.provider_id)
        return SceneOutcome(ctx.scene_number, ctx.segment_number, "completed")

    def _record_failure(self, ctx: SceneContext, error: str,
                        submission_state: SubmissionState) -> SceneOutcome:
        recorded = self.store.fail_scene(
            ctx.job_id, ctx.scene_number, self.worker_id,
            error=error, submission_state=submission_state)
        if not recorded:
            return SceneOutcome(ctx.scene_number, ctx.segment_number, "lease_lost",
                                "failure could not be recorded: lease no longer owned")
        outcome = "submission_unknown" if submission_state == "unknown" else "failed"
        return SceneOutcome(ctx.scene_number, ctx.segment_number, outcome, error[:500])


def _validate_result(result: Any) -> str | None:
    if not isinstance(result, ExecutionResult):
        return f"expected ExecutionResult, got {type(result).__name__}"
    if not result.provider_id.strip() or not result.model_id.strip():
        return "provider_id/model_id must be non-empty"
    if not result.output_uri.strip():
        return "output_uri must be non-empty"
    if not _SHA256_RE.fullmatch(result.output_sha256 or ""):
        return "output_sha256 must be a lowercase SHA-256 hex digest"
    return None


# ---------------------------------------------------------------------------
# Local $0 executor (explicit opt-in; honest placeholder, not episode content)
# ---------------------------------------------------------------------------

_SEGMENT_COLORS = ("0x2b6cb0", "0x2f855a", "0xb7791f", "0x6b46c1", "0x9b2c2c", "0x285e61")


class LocalFfmpegPlaceholderExecutor:
    """Renders a real local MP4 per scene with FFmpeg (registry: ``ffmpeg``,
    ready_free). The clip is a solid-color, silent placeholder whose color is
    deterministic per segment. It proves the queue/heartbeat/resume pipeline
    end to end at $0 and is labeled as a placeholder in ``model_id``; it must
    never be presented as generated episode content. Swap in a cartoon-engine
    or Kaggle executor behind the same protocol for real scenes.

    Output paths are deterministic per (job, scene) and written atomically
    (temp file + rename), so re-executing a scene is idempotent: a valid
    existing file from a previous attempt is reused, not re-rendered.
    """

    provider_id = "ffmpeg"
    model_id = "lavfi-color-placeholder-v1"

    def __init__(self, output_dir: str | Path, *, ffmpeg_bin: str = "ffmpeg",
                 ffprobe_bin: str = "ffprobe", width: int = 1280, height: int = 720,
                 fps: int = 24):
        self.output_dir = Path(output_dir)
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        self.width = width
        self.height = height
        self.fps = fps

    def execute(self, ctx: SceneContext) -> ExecutionResult:
        if shutil.which(self.ffmpeg_bin) is None:
            raise DefinitiveExecutionError(
                f"ffmpeg binary not found: {self.ffmpeg_bin}", submission_state="not_submitted")
        job_dir = self.output_dir / ctx.job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        final = job_dir / f"scene-{ctx.scene_number:04d}-segment-{ctx.segment_number:02d}.mp4"

        if final.is_file() and final.stat().st_size > 0 and self._duration_matches(final, ctx):
            return self._result(final)

        color = _SEGMENT_COLORS[(ctx.segment_number - 1) % len(_SEGMENT_COLORS)]
        tmp = job_dir / f".scene-{ctx.scene_number:04d}.{os.getpid()}.tmp.mp4"
        cmd = [
            self.ffmpeg_bin, "-y", "-v", "error",
            "-f", "lavfi", "-i",
            f"color=c={color}:s={self.width}x{self.height}:r={self.fps}:d={ctx.duration_seconds}",
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-t", str(ctx.duration_seconds),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
            "-c:a", "aac", "-shortest", str(tmp),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=max(120, ctx.duration_seconds * 20))
        except subprocess.TimeoutExpired as exc:
            tmp.unlink(missing_ok=True)
            raise DefinitiveExecutionError(
                f"local ffmpeg render timed out for scene {ctx.scene_number}",
                submission_state="not_submitted") from exc
        if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            raise DefinitiveExecutionError(
                f"local ffmpeg render failed for scene {ctx.scene_number}: "
                f"{(proc.stderr or '').strip()[:400]}",
                submission_state="not_submitted")
        if not self._duration_matches(tmp, ctx):
            tmp.unlink(missing_ok=True)
            raise DefinitiveExecutionError(
                f"local ffmpeg output failed duration verification for scene {ctx.scene_number}",
                submission_state="not_submitted")
        os.replace(tmp, final)  # atomic publish; a crash never leaves a partial final
        return self._result(final)

    def _result(self, path: Path) -> ExecutionResult:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return ExecutionResult(provider_id=self.provider_id, model_id=self.model_id,
                               output_uri=path.resolve().as_uri(),
                               output_sha256=digest.hexdigest())

    def _duration_matches(self, path: Path, ctx: SceneContext) -> bool:
        if shutil.which(self.ffprobe_bin) is None:
            return True  # size already checked; ffprobe is a verification bonus
        try:
            proc = subprocess.run(
                [self.ffprobe_bin, "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", str(path)],
                capture_output=True, text=True, timeout=30)
            actual = float(proc.stdout.strip())
        except (ValueError, subprocess.SubprocessError):
            return False
        return abs(actual - ctx.duration_seconds) <= max(1.0, ctx.duration_seconds * 0.15)


# ---------------------------------------------------------------------------
# PostgreSQL discovery + per-job advisory lock (queue concerns, worker-owned)
# ---------------------------------------------------------------------------

def _connect():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(database_url, row_factory=dict_row, connect_timeout=8)


def discover_runnable_job_ids(limit: int = 20) -> list[str]:
    """Oldest queued/running jobs first. Blocked/failed jobs need an explicit
    operator run (``--job-id``), they are never picked up silently."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT job_id FROM studio_video_hub_jobs
            WHERE status IN ('queued', 'running')
            ORDER BY created_at ASC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    return [row["job_id"] for row in rows]


class _PostgresJobLock:
    """Session-level advisory lock held for the whole job run."""

    def __init__(self, conn: Any, job_id: str):
        self._conn = conn
        self._job_id = job_id

    def __enter__(self) -> "_PostgresJobLock":
        return self

    def __exit__(self, *exc: Any) -> bool:
        try:
            self._conn.execute("SELECT pg_advisory_unlock(%s, hashtext(%s))",
                               (_LOCK_NAMESPACE, self._job_id))
        finally:
            self._conn.close()
        return False


def postgres_job_lock(job_id: str) -> _PostgresJobLock | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT pg_try_advisory_lock(%s, hashtext(%s)) AS locked",
                           (_LOCK_NAMESPACE, job_id)).fetchone()
    except Exception:
        conn.close()
        raise
    if not row or not row["locked"]:
        conn.close()
        return None
    return _PostgresJobLock(conn, job_id)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Execute persisted AI Video Hub episode plans ($0, fail-closed).")
    parser.add_argument("--executor", choices=["ffmpeg-placeholder"],
                        default=os.getenv("VIDEO_HUB_WORKER_EXECUTOR") or None,
                        help="required: no executor runs unless explicitly selected")
    parser.add_argument("--output-dir", default=os.getenv("VIDEO_HUB_WORKER_OUTPUT_DIR", "out/video-hub"))
    parser.add_argument("--job-id", action="append", dest="job_ids",
                        help="run only this job (repeatable); default: discover queued/running")
    parser.add_argument("--once", action="store_true",
                        help="run one bounded cycle (the default; explicit for cron)")
    parser.add_argument("--loop", action="store_true", help="poll forever instead of one cycle")
    parser.add_argument("--poll-seconds", type=float, default=30.0)
    parser.add_argument("--max-scenes-per-job", type=int, default=None,
                        help="bound each job per cycle (cron-friendly)")
    parser.add_argument("--lease-seconds", type=int, default=900)
    parser.add_argument("--heartbeat-seconds", type=float, default=30.0)
    parser.add_argument("--requeue-failed", action="store_true",
                        help="explicitly retry definitively-failed scenes (never unknown ones)")
    parser.add_argument("--worker-id", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        stream=sys.stderr)
    args = _parse_args(argv)
    if args.once and args.loop:
        print("error: --once and --loop are mutually exclusive", file=sys.stderr)
        return 2
    if not args.executor:
        print("error: --executor is required; the worker never claims scenes "
              "without an explicitly selected executor", file=sys.stderr)
        return 2
    if not os.getenv("DATABASE_URL", "").strip():
        print("error: DATABASE_URL is not configured", file=sys.stderr)
        return 2

    from app import video_hub_store  # lazy: keeps the worker core importable without psycopg

    video_hub_store.ensure_schema()
    executor = LocalFfmpegPlaceholderExecutor(args.output_dir)
    worker = VideoHubWorker(
        video_hub_store, executor,
        worker_id=args.worker_id,
        lease_seconds=args.lease_seconds,
        heartbeat_seconds=args.heartbeat_seconds,
        requeue_failed=args.requeue_failed,
        discover_jobs=lambda: discover_runnable_job_ids(),
        job_lock_factory=postgres_job_lock,
    )
    if args.loop:
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        report = worker.run_forever(poll_seconds=args.poll_seconds, stop_event=stop,
                                    max_scenes_per_job=args.max_scenes_per_job)
    else:
        report = worker.run_once(args.job_ids, max_scenes_per_job=args.max_scenes_per_job)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 3 if report.has_blockers else 0


if __name__ == "__main__":
    raise SystemExit(main())
