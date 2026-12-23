"""Jarvis reminder agent tests (isolated temporary database)."""

import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import configure_mappers

from app.database.connection import Base, SessionLocal
from app.models.reminder import Reminder, ReminderFrequency, ReminderStatus
from app.models.reminder_preference import ReminderPreference
from app.models.task import Task
from app.models.user import User
from app.security.dependencies import get_current_user_strict  # noqa: F401
from app.security.jwt import create_access_token
from app.services.reminder_engine import (
    get_reminder_engine,
    next_occurrence,
    to_utc,
    utcnow,
)


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def client():
    from app.main import app

    Base.metadata.create_all(bind=SessionLocal.kw["bind"])
    return TestClient(app)


@pytest.fixture(autouse=True)
def clean_tables():
    Base.metadata.create_all(bind=SessionLocal.kw["bind"])
    db = SessionLocal()
    try:
        db.query(Reminder).delete()
        db.query(ReminderPreference).delete()
        db.query(Task).delete()
        db.query(User).delete()
        db.commit()
    finally:
        db.close()
    yield


def make_user(email: str, username: str | None = None) -> User:
    db = SessionLocal()
    try:
        user = User(
            username=username or email.split("@")[0],
            email=email,
            password="not-used-in-tests",
            notifications_enabled=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        db.expunge(user)
        return user
    finally:
        db.close()


def auth_headers(user: User) -> dict:
    token = create_access_token({"sub": user.email})
    return {"Authorization": f"Bearer {token}"}


def create_task_via_api(client: TestClient, headers: dict, title: str, due: datetime, priority: str = "normal"):
    body = {"title": title, "priority": priority, "due_date": to_utc(due).isoformat()}
    res = client.post("/tasks/", json=body, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


# ── 1. Mapper configuration ──────────────────────────────────────────────────

def test_mapper_configuration():
    configure_mappers()
    assert "reminders" in User.__mapper__.relationships
    assert "reminder_preference" in User.__mapper__.relationships
    assert "reminders" in Task.__mapper__.relationships
    assert "user" in Reminder.__mapper__.relationships
    assert "task" in Reminder.__mapper__.relationships
    assert "user" in ReminderPreference.__mapper__.relationships

    # `frequency` alias works with the existing `kind` column.
    r = Reminder(message="test", trigger_time=utcnow(), kind=ReminderFrequency.DAILY)
    assert r.kind == ReminderFrequency.DAILY
    assert r.frequency == ReminderFrequency.DAILY
    r.frequency = ReminderFrequency.WEEKLY
    assert r.kind == ReminderFrequency.WEEKLY


# ── 2. Migration ─────────────────────────────────────────────────────────────

def _alembic(db_path: Path, *args):
    root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(root / "alembic.ini"), *args],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_migration_creates_tables_on_fresh_database(tmp_path):
    db_path = tmp_path / "fresh.db"
    result = _alembic(db_path, "upgrade", "head")
    assert result.returncode == 0, result.stderr

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert "reminders" in tables
    assert "reminder_preferences" in tables
    reminder_columns = {c["name"] for c in inspector.get_columns("reminders")}
    assert {"kind", "trigger_time", "status", "user_id", "task_id", "message"} <= reminder_columns
    pref_columns = {c["name"] for c in inspector.get_columns("reminder_preferences")}
    assert {"master_enabled", "voice_reminders", "lead_time_minutes", "timezone"} <= pref_columns
    engine.dispose()


def test_migration_preserves_existing_reminders_table(tmp_path):
    db_path = tmp_path / "existing.db"
    # Apply only the initial migration, then simulate an existing reminders table.
    result = _alembic(db_path, "upgrade", "c4e8a1f6b2d7")
    assert result.returncode == 0, result.stderr

    import sqlite3

    con = sqlite3.connect(str(db_path))
    con.execute(
        "INSERT INTO users (id, username, email, password) VALUES (1, 'raj', 'raj@example.com', 'x')"
    )
    con.execute(
        "INSERT INTO tasks (id, title, user_id, completed) VALUES (1, 'Existing task', 1, 0)"
    )
    con.execute(
        """CREATE TABLE reminders (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, task_id INTEGER,
            kind VARCHAR(7) NOT NULL, trigger_time DATETIME NOT NULL,
            interval_count INTEGER NOT NULL, interval_unit VARCHAR(7),
            message VARCHAR(255) NOT NULL, status VARCHAR(12) NOT NULL,
            delivery_attempts INTEGER NOT NULL, last_delivered_at DATETIME,
            acknowledged_at DATETIME, dismissed_at DATETIME,
            quiet_hours_start INTEGER, quiet_hours_end INTEGER, created_at DATETIME
        )"""
    )
    con.execute(
        """INSERT INTO reminders (id, user_id, task_id, kind, trigger_time, interval_count, message, status, delivery_attempts)
           VALUES (7, 1, 1, 'ONCE', '2026-12-31 10:00:00.000000', 1, 'Keep me', 'SCHEDULED', 0)"""
    )
    con.commit()
    con.close()

    result = _alembic(db_path, "upgrade", "head")
    assert result.returncode == 0, result.stderr

    con = sqlite3.connect(str(db_path))
    rows = con.execute("SELECT id, message FROM reminders").fetchall()
    assert rows == [(7, "Keep me")]
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "reminder_preferences" in tables
    con.close()


# ── 3. Route registration + auth ─────────────────────────────────────────────

def test_routes_registered(client):
    from app.main import app

    paths = set(app.openapi().get("paths", {}).keys())
    expected = {
        "/v2/assistant/reminders",
        "/v2/assistant/reminders/upcoming",
        "/v2/assistant/reminders/overdue",
        "/v2/assistant/reminders/history",
        "/v2/assistant/reminders/{reminder_id}",
        "/v2/assistant/reminders/{reminder_id}/snooze",
        "/v2/assistant/reminders/{reminder_id}/acknowledge",
        "/v2/assistant/reminders/{reminder_id}/dismiss",
        "/v2/assistant/preferences",
        "/v2/assistant/preferences/reset",
        "/v2/assistant/sync",
        "/v2/assistant/reminders/complete-task/{task_id}",
    }
    assert expected <= paths


def test_reminder_endpoints_require_valid_jwt(client):
    assert client.get("/v2/assistant/reminders").status_code == 401
    assert client.get("/v2/assistant/preferences").status_code == 401
    assert client.get("/v2/assistant/sync").status_code == 401
    bad = {"Authorization": "Bearer not-a-real-token"}
    assert client.get("/v2/assistant/reminders", headers=bad).status_code == 401
    assert client.get("/v2/assistant/preferences", headers=bad).status_code == 401


# ── 4. CRUD + ownership + actions ────────────────────────────────────────────

def test_reminder_crud_actions_and_ownership(client):
    alice = make_user("alice@example.com")
    bob = make_user("bob@example.com")
    alice_headers = auth_headers(alice)
    bob_headers = auth_headers(bob)

    trigger = (utcnow() + timedelta(hours=2)).replace(microsecond=0)
    created = client.post(
        "/v2/assistant/reminders",
        headers=alice_headers,
        json={"message": "Call the bank", "trigger_time": trigger.isoformat()},
    )
    assert created.status_code == 201, created.text
    reminder = created.json()
    rid = reminder["id"]
    assert reminder["kind"] == "once"
    assert reminder["frequency"] == "once"
    assert reminder["status"] == "scheduled"

    # List / detail
    listed = client.get("/v2/assistant/reminders", headers=alice_headers)
    assert listed.status_code == 200
    assert [r["id"] for r in listed.json()] == [rid]
    detail = client.get(f"/v2/assistant/reminders/{rid}", headers=alice_headers)
    assert detail.status_code == 200 and detail.json()["message"] == "Call the bank"

    # Upcoming contains it; overdue does not
    upcoming = client.get("/v2/assistant/reminders/upcoming", headers=alice_headers)
    assert rid in [r["id"] for r in upcoming.json()]
    overdue = client.get("/v2/assistant/reminders/overdue", headers=alice_headers)
    assert rid not in [r["id"] for r in overdue.json()]

    # Cross-user access is denied (404, not leaking existence)
    assert client.get(f"/v2/assistant/reminders/{rid}", headers=bob_headers).status_code == 404
    assert client.patch(f"/v2/assistant/reminders/{rid}", headers=bob_headers, json={"message": "hack"}).status_code == 404
    assert client.post(f"/v2/assistant/reminders/{rid}/snooze", headers=bob_headers, json={"snooze_minutes": 5}).status_code == 404
    assert client.delete(f"/v2/assistant/reminders/{rid}", headers=bob_headers).status_code == 404
    # Bob's list is empty
    assert client.get("/v2/assistant/reminders", headers=bob_headers).json() == []

    # Update
    new_trigger = trigger + timedelta(hours=1)
    updated = client.patch(
        f"/v2/assistant/reminders/{rid}",
        headers=alice_headers,
        json={"message": "Call the bank tomorrow", "kind": "daily", "trigger_time": new_trigger.isoformat()},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["kind"] == "daily"
    assert updated.json()["message"] == "Call the bank tomorrow"

    # Snooze
    snoozed = client.post(
        f"/v2/assistant/reminders/{rid}/snooze",
        headers=alice_headers,
        json={"snooze_minutes": 30},
    )
    assert snoozed.status_code == 200
    assert snoozed.json()["status"] == "scheduled"
    assert to_utc(datetime.fromisoformat(snoozed.json()["trigger_time"])) > utcnow() + timedelta(minutes=25)

    # Acknowledge -> history
    acked = client.post(f"/v2/assistant/reminders/{rid}/acknowledge", headers=alice_headers)
    assert acked.status_code == 200 and acked.json()["status"] == "acknowledged"
    history = client.get("/v2/assistant/reminders/history", headers=alice_headers)
    assert rid in [r["id"] for r in history.json()]

    # Dismiss
    dismissed = client.post(f"/v2/assistant/reminders/{rid}/dismiss", headers=alice_headers)
    assert dismissed.status_code == 200 and dismissed.json()["status"] == "dismissed"

    # Delete
    deleted = client.delete(f"/v2/assistant/reminders/{rid}", headers=alice_headers)
    assert deleted.status_code == 200
    assert client.get(f"/v2/assistant/reminders/{rid}", headers=alice_headers).status_code == 404


# ── 5. Task lifecycle integration ────────────────────────────────────────────

def test_task_creation_schedules_and_completion_cancels_reminders(client):
    user = make_user("taskuser@example.com")
    headers = auth_headers(user)
    due = utcnow() + timedelta(days=1)
    task = create_task_via_api(client, headers, "Submit report", due)

    reminders = client.get(f"/v2/assistant/reminders?task_id={task['id']}", headers=headers).json()
    assert len(reminders) == 1
    rem = reminders[0]
    assert rem["task_id"] == task["id"]
    assert rem["status"] == "scheduled"
    trigger = to_utc(datetime.fromisoformat(rem["trigger_time"]))
    # Default lead time is 30 minutes
    assert abs((trigger - (to_utc(due) - timedelta(minutes=30))).total_seconds()) < 2

    # Completing the task cancels its pending reminders
    done = client.patch(f"/tasks/{task['id']}/complete", headers=headers)
    assert done.status_code == 200
    after = client.get(f"/v2/assistant/reminders?task_id={task['id']}", headers=headers).json()
    assert after[0]["status"] == "cancelled"

    # Reopening recalculates a reminder
    reopened = client.patch(f"/tasks/{task['id']}/toggle", headers=headers)
    assert reopened.status_code == 200 and reopened.json()["completed"] is False
    after_reopen = client.get(f"/v2/assistant/reminders?task_id={task['id']}", headers=headers).json()
    assert any(r["status"] == "scheduled" for r in after_reopen)


def test_deadline_change_reschedules_and_delete_detaches(client):
    user = make_user("deadline@example.com")
    headers = auth_headers(user)
    old_due = utcnow() + timedelta(days=2)
    task = create_task_via_api(client, headers, "Prepare slides", old_due)
    reminder = client.get(f"/v2/assistant/reminders?task_id={task['id']}", headers=headers).json()[0]
    old_trigger = to_utc(datetime.fromisoformat(reminder["trigger_time"]))

    new_due = old_due + timedelta(days=3)
    both = client.patch(
        f"/tasks/{task['id']}",
        headers=headers,
        json={"due_date": new_due.isoformat(), "priority": "high"},
    )
    assert both.status_code == 200, both.text

    updated = client.get(f"/v2/assistant/reminders?task_id={task['id']}", headers=headers).json()
    assert len(updated) == 1
    new_trigger = to_utc(datetime.fromisoformat(updated[0]["trigger_time"]))
    assert abs((new_trigger - old_trigger - timedelta(days=3)).total_seconds()) < 2

    # Explicit reschedule endpoint for the rescheduled payload (fresh reminder)
    rescheduled = client.post(f"/v2/assistant/reminders/task/{task['id']}/reschedule", headers=headers)
    assert rescheduled.status_code == 200
    assert rescheduled.json()["reminders"]

    # Deleting a task keeps reminder history but cancels and detaches reminders
    deleted = client.delete(f"/tasks/{task['id']}", headers=headers)
    assert deleted.status_code == 200
    detached = client.get(f"/v2/assistant/reminders?task_id={task['id']}", headers=headers).json()
    assert detached == []
    all_reminders = client.get("/v2/assistant/reminders?status=cancelled", headers=headers).json()
    assert any(r["task_id"] is None for r in all_reminders)


def test_task_ownership_on_reminder_task_endpoints(client):
    alice = make_user("alice2@example.com")
    bob = make_user("bob2@example.com")
    headers_a = auth_headers(alice)
    headers_b = auth_headers(bob)
    task = create_task_via_api(client, headers_a, "Private task", utcnow() + timedelta(days=1))

    # Bob cannot cancel/reschedule Alice's task reminders via reminder endpoints
    assert client.post(f"/v2/assistant/reminders/complete-task/{task['id']}", headers=headers_b).status_code == 404
    assert client.post(f"/v2/assistant/reminders/task/{task['id']}/reschedule", headers=headers_b).status_code == 404
    assert client.post(f"/v2/assistant/tasks/{task['id']}/deadline", headers=headers_b, json={"due_date": None}).status_code == 404
    # Bob cannot create a reminder linked to Alice's task
    res = client.post(
        "/v2/assistant/reminders",
        headers=headers_b,
        json={"task_id": task["id"], "message": "sneaky", "trigger_offset": "1 hour before"},
    )
    assert res.status_code == 404


# ── 6. Preferences ───────────────────────────────────────────────────────────

def test_preferences_persistence_validation_and_reset(client):
    alice = make_user("prefs-a@example.com")
    bob = make_user("prefs-b@example.com")
    headers_a = auth_headers(alice)
    headers_b = auth_headers(bob)

    defaults = client.get("/v2/assistant/preferences", headers=headers_a)
    assert defaults.status_code == 200
    data = defaults.json()
    assert data["master_enabled"] is True
    assert data["lead_time_minutes"] == 30
    assert data["quiet_hours_start"] == "22:00"
    assert data["timezone"] == "UTC"

    update = {
        "master_enabled": False,
        "voice_reminders": False,
        "task_notifications": False,
        "morning_briefing_time": "07:30",
        "evening_summary_time": "20:15",
        "lead_time_minutes": 45,
        "quiet_hours_start": "23:00",
        "quiet_hours_end": "05:30",
        "max_attempts": 5,
        "repeat_interval_minutes": 20,
        "timezone": "Asia/Kolkata",
    }
    saved = client.put("/v2/assistant/preferences", headers=headers_a, json=update)
    assert saved.status_code == 200, saved.text
    # Reload restores saved values
    reloaded = client.get("/v2/assistant/preferences", headers=headers_a).json()
    for key, value in update.items():
        assert reloaded[key] == value, key

    # Bob has independent default settings
    bob_prefs = client.get("/v2/assistant/preferences", headers=headers_b).json()
    assert bob_prefs["lead_time_minutes"] == 30
    assert bob_prefs["master_enabled"] is True

    # Validation rejects bad values and leaves settings intact
    for bad in (
        {"lead_time_minutes": -5},
        {"max_attempts": 0},
        {"morning_briefing_time": "25:99"},
        {"repeat_interval_minutes": 99999},
        {"timezone": "Not/AZone"},
        {"master_enabled": "yes"},
    ):
        res = client.put("/v2/assistant/preferences", headers=headers_a, json=bad)
        assert res.status_code in (400, 422), (bad, res.status_code, res.text)
    still_saved = client.get("/v2/assistant/preferences", headers=headers_a).json()
    assert still_saved["lead_time_minutes"] == 45

    # Reset restores defaults
    reset = client.post("/v2/assistant/preferences/reset", headers=headers_a)
    assert reset.status_code == 200
    assert reset.json()["lead_time_minutes"] == 30
    assert reset.json()["master_enabled"] is True


# ── 7. Recurrence + duplicate prevention + scheduling ────────────────────────

def test_recurrence_next_occurrence_rules():
    base = datetime(2026, 1, 31, 9, 0, tzinfo=timezone.utc)
    assert next_occurrence(base, ReminderFrequency.DAILY) == datetime(2026, 2, 1, 9, 0, tzinfo=timezone.utc)
    assert next_occurrence(base, ReminderFrequency.WEEKLY) == datetime(2026, 2, 7, 9, 0, tzinfo=timezone.utc)
    # Monthly clamps Jan 31 -> Feb 28 (2026 is not a leap year)
    assert next_occurrence(base, ReminderFrequency.MONTHLY) == datetime(2026, 2, 28, 9, 0, tzinfo=timezone.utc)
    assert next_occurrence(base, ReminderFrequency.YEARLY) == datetime(2027, 1, 31, 9, 0, tzinfo=timezone.utc)
    assert next_occurrence(base, ReminderFrequency.ONCE) is None
    assert next_occurrence(base, None) is None
    assert next_occurrence(base, ReminderFrequency.CUSTOM, 2, ReminderFrequency.DAILY) == datetime(
        2026, 2, 2, 9, 0, tzinfo=timezone.utc
    )
    assert next_occurrence(base, ReminderFrequency.CUSTOM, 1, None) is None

    # DST: daily 09:00 New York stays 09:00 local across the spring forward.
    before_dst = datetime(2026, 3, 7, 14, 0, tzinfo=timezone.utc)  # 09:00 EST
    after_dst = next_occurrence(before_dst, ReminderFrequency.DAILY, tz_name="America/New_York")
    assert after_dst == datetime(2026, 3, 8, 13, 0, tzinfo=timezone.utc)  # 09:00 EDT


def test_recurring_delivery_and_duplicate_prevention(client, monkeypatch):
    import app.services.push_service as push_module

    calls = []
    monkeypatch.setattr(
        push_module.push_service,
        "send_to_user",
        lambda user_id, db, title, body, url="/tasks": calls.append((user_id, body)) or 1,
    )

    user = make_user("recurring@example.com")
    engine = get_reminder_engine()
    db = SessionLocal()
    try:
        past = utcnow() - timedelta(minutes=5)
        reminder = engine.create_reminder(
            db,
            user_id=user.id,
            message="Daily standup",
            trigger_time=past,
            kind=ReminderFrequency.DAILY,
            interval_count=1,
        )
        # Creating the same reminder again is deduplicated.
        duplicate = engine.create_reminder(
            db,
            user_id=user.id,
            message="Daily standup",
            trigger_time=past,
            kind=ReminderFrequency.DAILY,
            interval_count=1,
        )
        assert duplicate.id == reminder.id
        db.commit()
        rid = reminder.id
    finally:
        db.close()

    processed = engine.process_due_reminders()
    assert rid in processed
    assert len(calls) == 1
    assert "Daily standup" in calls[0][1]

    db = SessionLocal()
    try:
        again = db.query(Reminder).filter(Reminder.id == rid).first()
        assert again.status == ReminderStatus.SCHEDULED
        assert to_utc(again.trigger_time) > utcnow()
        assert again.delivery_attempts == 1
    finally:
        db.close()

    # A second pass must not deliver the same occurrence again.
    assert engine.process_due_reminders() == []
    assert len(calls) == 1


def test_one_time_reminder_marks_sent_and_overdue_list(client, monkeypatch):
    import app.services.push_service as push_module

    monkeypatch.setattr(push_module.push_service, "send_to_user", lambda *a, **k: 1)
    user = make_user("overdue@example.com")
    headers = auth_headers(user)
    db = SessionLocal()
    try:
        reminder = get_reminder_engine().create_reminder(
            db,
            user_id=user.id,
            message="Past reminder",
            trigger_time=utcnow() - timedelta(hours=1),
        )
        db.commit()
        rid = reminder.id
    finally:
        db.close()

    overdue = client.get("/v2/assistant/reminders/overdue", headers=headers).json()
    assert rid in [r["id"] for r in overdue]
    assert overdue[0]["urgency"] == "overdue"

    get_reminder_engine().process_due_reminders()
    db = SessionLocal()
    try:
        assert db.query(Reminder).filter(Reminder.id == rid).first().status == ReminderStatus.SENT
    finally:
        db.close()


def test_background_engine_starts_and_stops():
    engine = get_reminder_engine()
    engine.start()
    try:
        assert engine.is_running is True
        assert engine._thread is not None and engine._thread.is_alive()
    finally:
        engine.stop()
    assert engine.is_running is False


def test_sync_endpoint_backfills_tasks_for_android(client):
    user = make_user("sync@example.com")
    headers = auth_headers(user)
    db = SessionLocal()
    try:
        # Pre-existing task created without going through the API hook.
        task = Task(
            title="Legacy task",
            user_id=user.id,
            due_date=utcnow() + timedelta(hours=3),
            completed=False,
        )
        db.add(task)
        db.commit()
    finally:
        db.close()

    res = client.get("/v2/assistant/sync", headers=headers)
    assert res.status_code == 200, res.text
    payload = res.json()
    assert "server_time" in payload
    assert "preferences" in payload
    assert any(t["title"] == "Legacy task" for t in payload["tasks"])
    reminder = next(r for r in payload["reminders"] if r["task_title"] == "Legacy task")
    assert reminder["status"] == "scheduled"
    assert reminder["trigger_time"].endswith("+00:00")
    assert payload["preferences"]["last_sync_at"] is not None

    # Second sync does not duplicate the reminder
    payload2 = client.get("/v2/assistant/sync", headers=headers).json()
    assert len([r for r in payload2["reminders"] if r["task_title"] == "Legacy task"]) == 1


# ── 8. Gemini wording + fallback + assistant routing ─────────────────────────

def test_reminder_writer_gemini_success_and_fallback(monkeypatch):
    from app.llm.llm_config import llm_config
    from app.llm.llm_router import llm_router
    from app.services.reminder_writer import ReminderMessageWriter

    class FakeProvider:
        def __init__(self, response=None, error=False):
            self.response = response
            self.error = error

        def generate(self, prompt):
            if self.error:
                raise RuntimeError("provider down")
            return {"provider": "gemini", "response": self.response}

    monkeypatch.setattr(llm_config, "DEFAULT_PROVIDER", "gemini")

    # Success
    monkeypatch.setattr(llm_router, "get_provider", lambda name: FakeProvider("Your report is due soon — finish it now."))
    writer = ReminderMessageWriter()
    ok = writer.generate("Submit report", utcnow() + timedelta(hours=1), kind="once", minutes_before=30)
    assert ok["source"] == "gemini"
    assert ok["message"] == "Your report is due soon — finish it now."

    # Provider failure falls back to deterministic local wording
    monkeypatch.setattr(llm_router, "get_provider", lambda name: FakeProvider(error=True))
    failed = writer.generate("Submit report", datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc), minutes_before=30)
    assert failed["source"] == "local_fallback"
    assert "Submit report" in failed["message"]

    # Missing key / provider error string also falls back
    monkeypatch.setattr(llm_router, "get_provider", lambda name: FakeProvider("Gemini API key not configured."))
    missing = writer.generate("Pay bills", datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc))
    assert missing["source"] == "local_fallback"
    assert "Pay bills" in missing["message"]

    # Local provider setup: allow_llm False always local and delivery never depends on LLM
    local = writer.generate("Standup", None, allow_llm=False)
    assert local["source"] == "local"
    assert "Standup" in local["message"]


def test_personal_assistant_process_message_uses_existing_router(monkeypatch):
    from app.services.personal_assistant import get_personal_assistant

    user = make_user("assistant@example.com")
    assistant = get_personal_assistant(user.id)

    # The existing LLM provider is forced to local in tests, so no network is used.
    result = assistant.process_message("hello there", context={"conversation_history": [], "memory": []})
    assert isinstance(result, dict)
    assert "response" in result
    assert result["agent_id"] in {"atlas", "sage", "nova", "echo", "pulse"}
    assert "error" not in result

    # Creating a task then asking for Gemini wording should return a safe result.
    db = SessionLocal()
    try:
        task = Task(title="Wording test", user_id=user.id, due_date=utcnow() + timedelta(hours=2))
        db.add(task)
        db.commit()
        tid = task.id
    finally:
        db.close()
    wording = assistant.generate_reminder_wording(tid, allow_llm=True)
    assert wording is not None
    assert "Wording test" in wording["message"]
    assert wording["source"] in {"local", "local_fallback", "gemini", "openai"}


def test_voice_preference_is_persisted(client):
    user = make_user("voice@example.com")
    headers = auth_headers(user)
    res = client.post("/v2/assistant/voice/settings", headers=headers, json={"voice_enabled": False})
    assert res.status_code == 200 and res.json()["voice_enabled"] is False
    assert client.get("/v2/assistant/preferences", headers=headers).json()["voice_reminders"] is False
    status = client.get("/v2/assistant/voice/status", headers=headers).json()
    assert status["voice_enabled"] is False
    res2 = client.post("/v2/assistant/voice/settings", headers=headers, json={"voice_enabled": True})
    assert res2.json()["voice_enabled"] is True
