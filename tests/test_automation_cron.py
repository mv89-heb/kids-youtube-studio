"""Daily automation cron: workflow file contract + same-day de-duplication.

The tick endpoint already exists in app/main.py and the ledger in
app/automation_store.py. These tests pin the two behaviours the cron relies
on: (1) the workflow calls the tick exactly once a day (plus manual runs)
with credentials coming only from Actions vars/secrets, and (2) a second
tick on the same UTC day never enqueues a second production.
"""
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "workflows"
    / "automation-cron.yml"
)

HEADERS = {"Authorization": "Bearer test-cron-token"}


def test_cron_workflow_calls_tick_once_a_day_with_manual_dispatch():
    text = WORKFLOW.read_text(encoding="utf-8")

    # Exactly one daily schedule, plus a manual trigger.
    assert text.count("- cron:") == 1
    assert '- cron: "17 5 * * *"' in text
    assert "workflow_dispatch:" in text

    # It calls the tick endpoint, with the base URL from Actions variables
    # and the token only from Actions secrets (never hard-coded).
    assert "/api/automation/tick" in text
    assert "${{ vars.AUTOMATION_BASE_URL }}" in text
    assert "${{ secrets.AUTOMATION_WEBHOOK_TOKEN }}" in text
    assert "Authorization: Bearer ${AUTOMATION_WEBHOOK_TOKEN}" in text

    # Least privilege and no overlapping ticks; no checkout/build steps,
    # so the job is a single curl and stays in the $0 envelope.
    assert "permissions: {}" in text
    assert "cancel-in-progress: false" in text
    assert "actions/checkout" not in text


def _configure_tick(monkeypatch):
    monkeypatch.setenv("AUTOMATION_WEBHOOK_TOKEN", "test-cron-token")
    monkeypatch.setenv("AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("DATABASE_URL", "postgres://example.invalid/studio")
    monkeypatch.setenv("AUTO_UPLOAD_ENABLED", "false")


def test_second_tick_same_day_does_not_enqueue_second_production(monkeypatch):
    from app import automation_store, main

    _configure_tick(monkeypatch)

    # Stateful fake ledger with the same contract as the Postgres one:
    # the first record for a run_date wins, later ones report "exists".
    recorded_dates = set()
    attached = []
    started = []

    def record_scheduled_run(*, run_date, title, topic, source):
        if run_date in recorded_dates:
            return False
        recorded_dates.add(run_date)
        return True

    monkeypatch.setattr(automation_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(automation_store, "get_recent_titles", lambda limit=100: [])
    monkeypatch.setattr(automation_store, "record_scheduled_run", record_scheduled_run)
    monkeypatch.setattr(
        automation_store,
        "attach_job",
        lambda run_date, job_id, auto_upload: attached.append(job_id),
    )
    monkeypatch.setattr(
        main,
        "suggest_new_episodes",
        lambda count, existing_titles: (
            [{"title": "פרק בדיקה", "topic": "חבר קטן לומד סבלנות"}],
            "curated",
        ),
    )

    async def fake_start_generation(payload):
        started.append(payload.topic)
        return {"job_id": "job-cron-1"}

    monkeypatch.setattr(main, "start_generation", fake_start_generation)

    first = client.post("/api/automation/tick", headers=HEADERS)
    second = client.post("/api/automation/tick", headers=HEADERS)

    assert first.status_code == 202
    assert first.json()["status"] == "queued"
    assert second.status_code == 200
    assert second.json()["status"] == "already_scheduled"
    assert second.json()["run_date"] == first.json()["run_date"]
    # The whole point: one production per day, however often cron fires.
    assert len(started) == 1
    assert attached == ["job-cron-1"]


def test_ledger_blocks_duplicate_run_date_at_the_database_level(monkeypatch):
    """The real store must enforce one row per day, retrying only
    deferred/failed runs (which never produced anything)."""
    from datetime import date

    from app import automation_store

    executed = []

    class _FakeCursor:
        def fetchone(self):
            return None  # conflict with a live/completed run: no row back

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, sql, params=None):
            executed.append(sql)
            return _FakeCursor()

    monkeypatch.setattr(automation_store, "_connect", lambda: _FakeConn())

    automation_store.ensure_schema()
    assert "run_date DATE PRIMARY KEY" in executed[-1]

    created = automation_store.record_scheduled_run(
        run_date=date(2026, 12, 24),
        title="פרק בדיקה",
        topic="נושא בדיקה",
        source="curated",
    )
    assert created is False
    insert_sql = executed[-1]
    assert "ON CONFLICT (run_date) DO UPDATE" in insert_sql
    assert "WHERE studio_automation_runs.status IN ('deferred', 'failed')" in insert_sql
