"""Worker integration tests: crash + resume, idempotency, heartbeat, and the
rule that an unknown provider submission is never retried automatically.

The in-memory store mirrors the SQL contract of ``app.video_hub_store``
(atomic claim, lease-owner-only completion, expired lease -> submission_unknown,
requeue only for definitive failures) with a controllable clock, so a worker
crash can be simulated deterministically without a live PostgreSQL.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import threading
import time

import pytest

from app import video_hub_worker as worker_mod
from app.video_hub_planner import build_episode_plan
from app.video_hub_worker import (
    DefinitiveExecutionError,
    ExecutionResult,
    LocalFfmpegPlaceholderExecutor,
    UnknownSubmissionError,
    VideoHubWorker,
)


class SimulatedCrash(BaseException):
    """Process death mid-scene: must propagate without touching scene state."""


class InMemoryStore:
    def __init__(self):
        self.now = 1_000_000.0
        self.jobs: dict[str, dict] = {}
        self.scenes: dict[str, list[dict]] = {}
        self.renewals: list[tuple[str, int, str]] = []

    def create_plan(self, job_id, plan, topic=None):
        if job_id in self.jobs:
            return False
        self.jobs[job_id] = {"job_id": job_id, "topic": topic, "status": "queued", "plan": plan}
        self.scenes[job_id] = [
            {**scene, "job_id": job_id, "status": "queued",
             "submission_state": "not_submitted", "worker_id": None,
             "provider_id": None, "model_id": None, "output_uri": None,
             "output_sha256": None, "error_text": None, "attempt_count": 0,
             "updated_at": self.now}
            for scene in plan["scenes"]
        ]
        return True

    def get_job(self, job_id):
        job = self.jobs.get(job_id)
        return dict(job) if job else None

    def list_scenes(self, job_id):
        return [dict(s) for s in sorted(self.scenes.get(job_id, []),
                                        key=lambda s: s["scene_number"])]

    def _scene(self, job_id, scene_number):
        return next(s for s in self.scenes[job_id] if s["scene_number"] == scene_number)

    def mark_expired_leases_unknown(self, job_id, *, lease_seconds=900):
        changed = 0
        for scene in self.scenes.get(job_id, []):
            if scene["status"] == "running" and scene["updated_at"] < self.now - lease_seconds:
                scene.update(status="submission_unknown", submission_state="unknown",
                             error_text="Worker lease expired", updated_at=self.now)
                changed += 1
        return changed

    def claim_next_scene(self, job_id, worker_id):
        for scene in sorted(self.scenes.get(job_id, []), key=lambda s: s["scene_number"]):
            if scene["status"] == "queued":
                scene.update(status="running", worker_id=worker_id,
                             attempt_count=scene["attempt_count"] + 1,
                             error_text=None, updated_at=self.now)
                return dict(scene)
        return None

    def renew_scene_lease(self, job_id, scene_number, worker_id):
        scene = self._scene(job_id, scene_number)
        if scene["status"] == "running" and scene["worker_id"] == worker_id:
            scene["updated_at"] = self.now
            self.renewals.append((job_id, scene_number, worker_id))
            return True
        return False

    def complete_scene(self, job_id, scene_number, worker_id, *, provider_id,
                       model_id, output_uri, output_sha256):
        scene = self._scene(job_id, scene_number)
        if scene["status"] != "running" or scene["worker_id"] != worker_id:
            return False
        scene.update(status="completed", submission_state="accepted",
                     provider_id=provider_id, model_id=model_id,
                     output_uri=output_uri, output_sha256=output_sha256,
                     updated_at=self.now)
        return True

    def fail_scene(self, job_id, scene_number, worker_id, *, error, submission_state):
        scene = self._scene(job_id, scene_number)
        if scene["status"] != "running" or scene["worker_id"] != worker_id:
            return False
        scene.update(
            status="submission_unknown" if submission_state == "unknown" else "failed",
            submission_state=submission_state, error_text=error, updated_at=self.now)
        return True

    def requeue_failed_scene(self, job_id, scene_number):
        scene = self._scene(job_id, scene_number)
        if scene["status"] == "failed" and scene["submission_state"] in ("not_submitted", "rejected"):
            scene.update(status="queued", worker_id=None, error_text=None, updated_at=self.now)
            return True
        return False


class RecordingExecutor:
    """Succeeds deterministically; ``behaviour`` may override per scene number."""

    def __init__(self, behaviour=None):
        self.calls: list[int] = []
        self.behaviour = behaviour or {}

    def execute(self, ctx):
        self.calls.append(ctx.scene_number)
        action = self.behaviour.get(ctx.scene_number)
        if action is not None:
            return action(ctx)
        digest = hashlib.sha256(ctx.idempotency_key.encode()).hexdigest()
        return ExecutionResult("fake-local", "fake-v1",
                               f"artifact://{ctx.job_id}/{ctx.scene_number}", digest)


def _store_with_plan(duration_minutes=2, scene_seconds=30, segment_minutes=1):
    store = InMemoryStore()
    plan = build_episode_plan(duration_minutes, scene_duration_seconds=scene_seconds,
                              segment_minutes=segment_minutes)
    assert store.create_plan("job-1", plan, topic="פרק בדיקה")
    return store, plan


def _worker(store, executor, **kwargs):
    kwargs.setdefault("worker_id", "worker-a")
    kwargs.setdefault("heartbeat_seconds", 5.0)
    return VideoHubWorker(store, executor, **kwargs)


# ---------------------------------------------------------------------------
# Crash + resume (the core integration scenario)
# ---------------------------------------------------------------------------

def test_crash_mid_scene_quarantines_unknown_and_never_retries():
    store, plan = _store_with_plan()  # 4 scenes, 2 segments of 1 minute
    assert plan["segment_count"] == 2 and plan["scene_count"] == 4

    def crash(ctx):
        raise SimulatedCrash("process died after possibly submitting scene 2")

    executor_a = RecordingExecutor({2: crash})
    with pytest.raises(SimulatedCrash):
        _worker(store, executor_a).run_job("job-1")

    scenes = store.list_scenes("job-1")
    assert [s["status"] for s in scenes] == ["completed", "running", "queued", "queued"]
    assert executor_a.calls == [1, 2]

    # Lease still valid: a second worker must wait, not claim past scene 2.
    executor_b = RecordingExecutor()
    report = _worker(store, executor_b, worker_id="worker-b").run_job("job-1")
    assert report.outcome == "waiting_running"
    assert executor_b.calls == []

    # Lease expires (crashed worker never heartbeats again) -> quarantine.
    store.now += 901
    report = _worker(store, executor_b, worker_id="worker-b").run_job("job-1")
    assert report.outcome == "blocked_unknown"
    assert report.quarantined_expired == 1
    scenes = store.list_scenes("job-1")
    assert scenes[1]["status"] == "submission_unknown"
    assert scenes[1]["submission_state"] == "unknown"
    assert scenes[1]["attempt_count"] == 1
    # Later scenes are not executed past the unknown one (continuity).
    assert [s["status"] for s in scenes[2:]] == ["queued", "queued"]
    assert executor_b.calls == []

    # Even an explicit requeue request must not retry an unknown submission.
    report = _worker(store, executor_b, worker_id="worker-b",
                     requeue_failed=True).run_job("job-1")
    assert report.outcome == "blocked_unknown"
    assert report.requeued == 0
    assert executor_b.calls == []
    assert store.list_scenes("job-1")[1]["attempt_count"] == 1


def test_resume_after_clean_stop_completes_remaining_scenes_once():
    store, _ = _store_with_plan()
    executor = RecordingExecutor()

    report_a = _worker(store, executor).run_job("job-1", max_scenes=2)
    assert report_a.outcome == "budget_reached"
    assert report_a.completed_count == 2
    assert executor.calls == [1, 2]

    # A fresh worker (new process) resumes exactly where the plan left off.
    report_b = _worker(store, executor, worker_id="worker-b").run_job("job-1")
    assert report_b.outcome == "completed"
    assert executor.calls == [1, 2, 3, 4]
    scenes = store.list_scenes("job-1")
    assert all(s["status"] == "completed" and s["attempt_count"] == 1 for s in scenes)

    # Idempotency: rerunning a completed job claims and executes nothing.
    report_c = _worker(store, executor, worker_id="worker-c").run_job("job-1")
    assert report_c.outcome == "completed"
    assert report_c.scenes == []
    assert executor.calls == [1, 2, 3, 4]


def test_full_30_minute_plan_runs_in_segment_order():
    store, plan = _store_with_plan(duration_minutes=30, scene_seconds=30, segment_minutes=5)
    assert plan["segment_count"] == 6 and plan["scene_count"] == 60
    executor = RecordingExecutor()
    report = _worker(store, executor).run_job("job-1")
    assert report.outcome == "completed"
    assert executor.calls == list(range(1, 61))
    segments = [s["segment_number"] for s in store.list_scenes("job-1")]
    assert segments == sorted(segments)


# ---------------------------------------------------------------------------
# Failure classification
# ---------------------------------------------------------------------------

def test_unknown_submission_error_blocks_job_without_retry():
    store, _ = _store_with_plan()

    def timeout_after_submit(ctx):
        raise UnknownSubmissionError("request timed out after submit")

    executor = RecordingExecutor({1: timeout_after_submit})
    report = _worker(store, executor).run_job("job-1")
    assert report.outcome == "blocked_unknown"
    assert executor.calls == [1]
    scene = store.list_scenes("job-1")[0]
    assert scene["status"] == "submission_unknown" and scene["submission_state"] == "unknown"

    report = _worker(store, executor, requeue_failed=True).run_job("job-1")
    assert report.outcome == "blocked_unknown"
    assert executor.calls == [1]  # never retried


def test_unclassified_executor_error_is_treated_as_unknown():
    store, _ = _store_with_plan()
    executor = RecordingExecutor({1: lambda ctx: (_ for _ in ()).throw(RuntimeError("boom"))})
    report = _worker(store, executor).run_job("job-1")
    assert report.outcome == "blocked_unknown"
    assert store.list_scenes("job-1")[0]["submission_state"] == "unknown"


def test_definitive_failure_requires_explicit_requeue_then_resumes():
    store, _ = _store_with_plan()
    attempts = {"n": 0}

    def flaky(ctx):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise DefinitiveExecutionError("provider rejected: quota window closed",
                                           submission_state="rejected")
        digest = hashlib.sha256(ctx.idempotency_key.encode()).hexdigest()
        return ExecutionResult("fake-local", "fake-v1", "artifact://scene-1", digest)

    executor = RecordingExecutor({1: flaky})
    report = _worker(store, executor).run_job("job-1")
    assert report.outcome == "blocked_failed"
    assert executor.calls == [1]

    # No silent retry on the next cycle either.
    report = _worker(store, executor).run_job("job-1")
    assert report.outcome == "blocked_failed"
    assert executor.calls == [1]

    # Explicit operator requeue resumes the whole episode.
    report = _worker(store, executor, requeue_failed=True).run_job("job-1")
    assert report.outcome == "completed"
    assert report.requeued == 1
    assert executor.calls == [1, 1, 2, 3, 4]
    assert store.list_scenes("job-1")[0]["attempt_count"] == 2


def test_unverifiable_result_is_not_marked_complete():
    store, _ = _store_with_plan()
    executor = RecordingExecutor(
        {1: lambda ctx: ExecutionResult("fake", "fake", "artifact://x", "not-a-sha")})
    report = _worker(store, executor).run_job("job-1")
    assert report.outcome == "blocked_unknown"
    scene = store.list_scenes("job-1")[0]
    assert scene["status"] == "submission_unknown"
    assert scene["output_uri"] is None


# ---------------------------------------------------------------------------
# Heartbeat / lease ownership
# ---------------------------------------------------------------------------

def test_heartbeat_renews_lease_during_long_execution():
    store, _ = _store_with_plan(duration_minutes=1, scene_seconds=30, segment_minutes=1)

    def slow(ctx):
        time.sleep(0.22)
        digest = hashlib.sha256(ctx.idempotency_key.encode()).hexdigest()
        return ExecutionResult("fake-local", "fake-v1", "artifact://slow", digest)

    executor = RecordingExecutor({1: slow, 2: slow})
    worker = _worker(store, executor, heartbeat_seconds=0.03)
    report = worker.run_job("job-1")
    assert report.outcome == "completed"
    assert len(store.renewals) >= 4  # both scenes heartbeated repeatedly
    assert {r[2] for r in store.renewals} == {"worker-a"}


def test_lease_lost_during_execution_prevents_completion():
    store, _ = _store_with_plan(duration_minutes=1, scene_seconds=30, segment_minutes=1)
    original_renew = store.renew_scene_lease
    store.renew_scene_lease = lambda *a: False  # lease taken away

    def slow(ctx):
        time.sleep(0.12)
        digest = hashlib.sha256(ctx.idempotency_key.encode()).hexdigest()
        return ExecutionResult("fake-local", "fake-v1", "artifact://slow", digest)

    executor = RecordingExecutor({1: slow})
    worker = _worker(store, executor, heartbeat_seconds=0.02)
    report = worker.run_job("job-1")
    assert report.scenes[0].outcome == "lease_lost"
    assert store.list_scenes("job-1")[0]["status"] == "running"  # not completed by us
    store.renew_scene_lease = original_renew


def test_job_lock_contention_skips_job_without_claiming():
    store, _ = _store_with_plan()
    executor = RecordingExecutor()
    worker = _worker(store, executor, job_lock_factory=lambda job_id: None)
    report = worker.run_job("job-1")
    assert report.outcome == "skipped_locked"
    assert executor.calls == []
    assert all(s["status"] == "queued" for s in store.list_scenes("job-1"))


def test_run_once_discovers_jobs_and_isolates_job_errors():
    store, _ = _store_with_plan()
    executor = RecordingExecutor()
    worker = _worker(store, executor, discover_jobs=lambda: ["missing-job", "job-1"])
    report = worker.run_once()
    assert [j.outcome for j in report.jobs] == ["not_found", "completed"]
    assert not report.has_blockers


def test_worker_configuration_is_fail_closed():
    store, _ = _store_with_plan()
    with pytest.raises(ValueError):
        VideoHubWorker(store, None)
    with pytest.raises(ValueError):
        VideoHubWorker(store, RecordingExecutor(), lease_seconds=30)
    with pytest.raises(ValueError):
        VideoHubWorker(store, RecordingExecutor(), lease_seconds=60, heartbeat_seconds=60)
    with pytest.raises(ValueError):
        DefinitiveExecutionError("x", submission_state="unknown")


# ---------------------------------------------------------------------------
# Local FFmpeg executor + CLI guards
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_local_ffmpeg_executor_renders_real_idempotent_file(tmp_path):
    store, _ = _store_with_plan(duration_minutes=1, scene_seconds=30, segment_minutes=1)
    # Shrink scene durations so the render test stays fast; the worker only
    # passes duration_seconds through to the executor.
    for scene in store.scenes["job-1"]:
        scene["duration_seconds"] = 2
    executor = LocalFfmpegPlaceholderExecutor(tmp_path, width=320, height=180, fps=12)
    report = _worker(store, executor).run_job("job-1")
    assert report.outcome == "completed"

    scenes = store.list_scenes("job-1")
    for scene in scenes:
        assert scene["provider_id"] == "ffmpeg"
        assert scene["model_id"] == "lavfi-color-placeholder-v1"
        path = tmp_path / "job-1" / f"scene-{scene['scene_number']:04d}-segment-01.mp4"
        assert path.is_file() and path.stat().st_size > 0
        assert hashlib.sha256(path.read_bytes()).hexdigest() == scene["output_sha256"]
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=30)
        assert abs(float(probe.stdout.strip()) - 2) <= 1.0

    # Re-executing the same scene reuses the valid file instead of re-rendering.
    from app.video_hub_worker import SceneContext
    ctx = SceneContext(job_id="job-1", topic=None, scene_number=1, segment_number=1,
                       start_seconds=0, duration_seconds=2, continuity_group="segment-01",
                       attempt_count=2, worker_id="worker-b")
    path = tmp_path / "job-1" / "scene-0001-segment-01.mp4"
    mtime = path.stat().st_mtime_ns
    result = executor.execute(ctx)
    assert result.output_sha256 == scenes[0]["output_sha256"]
    assert path.stat().st_mtime_ns == mtime


def test_local_ffmpeg_executor_missing_binary_is_definitive(tmp_path):
    executor = LocalFfmpegPlaceholderExecutor(tmp_path, ffmpeg_bin="ffmpeg-does-not-exist-xyz")
    from app.video_hub_worker import SceneContext
    ctx = SceneContext(job_id="job-1", topic=None, scene_number=1, segment_number=1,
                       start_seconds=0, duration_seconds=2, continuity_group="segment-01",
                       attempt_count=1, worker_id="worker-a")
    with pytest.raises(DefinitiveExecutionError) as excinfo:
        executor.execute(ctx)
    assert excinfo.value.submission_state == "not_submitted"


def test_cli_refuses_to_run_without_executor_or_database(monkeypatch):
    monkeypatch.delenv("VIDEO_HUB_WORKER_EXECUTOR", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert worker_mod.main([]) == 2
    assert worker_mod.main(["--executor", "ffmpeg-placeholder"]) == 2


def test_discovery_query_only_picks_queued_or_running(monkeypatch):
    calls = []

    class FakeCursor:
        def fetchall(self):
            return [{"job_id": "job-9"}]

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params=None):
            calls.append((sql, params))
            return FakeCursor()

    monkeypatch.setattr(worker_mod, "_connect", lambda: FakeConn())
    assert worker_mod.discover_runnable_job_ids(limit=5) == ["job-9"]
    sql, params = calls[0]
    assert "status IN ('queued', 'running')" in sql
    assert params == (5,)


def test_run_forever_polls_until_stopped():
    store, _ = _store_with_plan()
    executor = RecordingExecutor()
    worker = _worker(store, executor, discover_jobs=lambda: ["job-1"])
    stop = threading.Event()
    timer = threading.Timer(0.15, stop.set)
    timer.start()
    try:
        report = worker.run_forever(poll_seconds=0.05, stop_event=stop)
    finally:
        timer.cancel()
    assert report.jobs[0].outcome == "completed"
    assert executor.calls == [1, 2, 3, 4]  # later polls claim nothing
