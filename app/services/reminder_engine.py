"""RajOS Jarvis Reminder Engine.

Database-backed reminder scheduling, recurrence and lifecycle handling.

Design notes
------------
* All timestamps are handled as timezone-aware UTC datetimes.
* Reminder rows keep their existing `kind` column; `Reminder.frequency` is an
  alias property so old callers keep working.
* Delivery itself is local (Android notification + TextToSpeech). The backend
  records delivery, sends an optional FCM push, and exposes synchronized data
  through the API. No SMS or phone-call provider is used.
* Every operation that touches a reminder checks the owning user id.
"""

import logging
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database.connection import SessionLocal
from app.models.reminder import Reminder, ReminderFrequency, ReminderStatus
from app.models.reminder_preference import ReminderPreference
from app.models.task import Task
from app.services.reminder_writer import local_reminder_message, reminder_writer

logger = logging.getLogger(__name__)

# Statuses that are still "active" for scheduling / cancellation.
ACTIVE_STATUSES = (ReminderStatus.SCHEDULED, ReminderStatus.SENT)
HISTORY_STATUSES = (
    ReminderStatus.SENT,
    ReminderStatus.DELIVERED,
    ReminderStatus.ACKNOWLEDGED,
    ReminderStatus.DISMISSED,
    ReminderStatus.CANCELLED,
    ReminderStatus.FAILED,
)

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

PREFERENCE_DEFAULTS: Dict[str, Any] = {
    "master_enabled": True,
    "task_notifications": True,
    "voice_reminders": True,
    "daily_briefing": True,
    "overdue_reminders": True,
    "upcoming_alerts": True,
    "recurring_reminders": True,
    "morning_briefing_time": "09:00",
    "evening_summary_time": "18:00",
    "lead_time_minutes": 30,
    "quiet_hours_start": "22:00",
    "quiet_hours_end": "06:00",
    "max_attempts": 3,
    "repeat_interval_minutes": 10,
    "timezone": "UTC",
}

BOOL_PREF_KEYS = {
    "master_enabled",
    "task_notifications",
    "voice_reminders",
    "daily_briefing",
    "overdue_reminders",
    "upcoming_alerts",
    "recurring_reminders",
}
TIME_PREF_KEYS = {"morning_briefing_time", "evening_summary_time"}
OPTIONAL_TIME_PREF_KEYS = {"quiet_hours_start", "quiet_hours_end"}
INT_RANGES = {
    "lead_time_minutes": (0, 1440),
    "max_attempts": (1, 20),
    "repeat_interval_minutes": (1, 1440),
}


# ── Time helpers ─────────────────────────────────────────────────────────────

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_utc(value: Optional[datetime]) -> Optional[datetime]:
    """Return an aware UTC datetime. Naive values are treated as UTC."""
    if value is None:
        return None
    if isinstance(value, str):
        value = parse_datetime(value)
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_datetime(value: str) -> Optional[datetime]:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _get_zone(tz_name: Optional[str]):
    if not tz_name:
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(tz_name)
    except Exception:
        return timezone.utc


def _add_months(local_dt: datetime, months: int) -> datetime:
    """Add calendar months, clamping the day to the target month's length."""
    import calendar

    month_index = local_dt.month - 1 + months
    year = local_dt.year + month_index // 12
    month = month_index % 12 + 1
    day = min(local_dt.day, calendar.monthrange(year, month)[1])
    return local_dt.replace(year=year, month=month, day=day)


def next_occurrence(
    trigger_time: datetime,
    kind,
    interval_count: int = 1,
    interval_unit=None,
    tz_name: str = "UTC",
) -> Optional[datetime]:
    """Compute the next occurrence of a recurring reminder in UTC.

    Recurrence is calculated in the user's local timezone so daily/weekly
    reminders keep the same wall-clock time across daylight-saving changes.
    Returns None for one-time reminders or an unusable recurrence type.
    """
    if isinstance(kind, str):
        try:
            kind = ReminderFrequency(kind.lower())
        except ValueError:
            try:
                kind = ReminderFrequency[kind.upper()]
            except KeyError:
                return None
    if kind is None or kind == ReminderFrequency.ONCE:
        return None

    unit = interval_unit
    if isinstance(unit, str):
        try:
            unit = ReminderFrequency(unit.lower())
        except ValueError:
            try:
                unit = ReminderFrequency[unit.upper()]
            except KeyError:
                unit = None
    if kind == ReminderFrequency.CUSTOM:
        if unit is None or unit in (ReminderFrequency.ONCE, ReminderFrequency.CUSTOM):
            return None
    else:
        unit = unit or kind

    count = max(1, int(interval_count or 1))
    trigger = to_utc(trigger_time)
    zone = _get_zone(tz_name)
    local_dt = trigger.astimezone(zone)

    if unit == ReminderFrequency.DAILY:
        nxt = local_dt + timedelta(days=count)
    elif unit == ReminderFrequency.WEEKLY:
        nxt = local_dt + timedelta(weeks=count)
    elif unit == ReminderFrequency.MONTHLY:
        nxt = _add_months(local_dt, count)
    elif unit == ReminderFrequency.YEARLY:
        nxt = _add_months(local_dt, 12 * count)
    elif unit == ReminderFrequency.CUSTOM:
        # Custom falls back to the unit it wraps.
        if interval_unit in (ReminderFrequency.DAILY, ReminderFrequency.WEEKLY, ReminderFrequency.MONTHLY, ReminderFrequency.YEARLY):
            return next_occurrence(trigger, interval_unit, count, interval_unit, tz_name)
        return None
    else:
        return None

    return nxt.astimezone(timezone.utc)


def is_within_quiet_hours(prefs: Optional[ReminderPreference], now: Optional[datetime] = None) -> bool:
    """Check the user's quiet hours in their own timezone."""
    if prefs is None:
        return False
    start_s = prefs.quiet_hours_start
    end_s = prefs.quiet_hours_end
    if not start_s or not end_s:
        return False
    if not TIME_RE.match(start_s) or not TIME_RE.match(end_s):
        return False
    if start_s == end_s:
        return False
    current = (to_utc(now) if now else utcnow()).astimezone(_get_zone(prefs.timezone))
    minutes_now = current.hour * 60 + current.minute
    sh, sm = (int(x) for x in start_s.split(":"))
    eh, em = (int(x) for x in end_s.split(":"))
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m <= end_m:
        return start_m <= minutes_now < end_m
    return minutes_now >= start_m or minutes_now < end_m


# ── Preferences validation ───────────────────────────────────────────────────

def validate_preferences_patch(patch: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize a preference update. Raises ValueError on bad input."""
    cleaned: Dict[str, Any] = {}
    for key, value in patch.items():
        if key not in PREFERENCE_DEFAULTS:
            continue
        if key in BOOL_PREF_KEYS:
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
            cleaned[key] = value
        elif key in TIME_PREF_KEYS:
            if not isinstance(value, str) or not TIME_RE.match(value.strip()):
                raise ValueError(f"{key} must use HH:MM format (24-hour)")
            cleaned[key] = value.strip()
        elif key in OPTIONAL_TIME_PREF_KEYS:
            if value in (None, ""):
                cleaned[key] = None
            elif isinstance(value, str) and TIME_RE.match(value.strip()):
                cleaned[key] = value.strip()
            else:
                raise ValueError(f"{key} must use HH:MM format or be empty")
        elif key in INT_RANGES:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{key} must be a number")
            number = int(value)
            if float(value) != number:
                raise ValueError(f"{key} must be a whole number")
            low, high = INT_RANGES[key]
            if not (low <= number <= high):
                raise ValueError(f"{key} must be between {low} and {high}")
            cleaned[key] = number
        elif key == "timezone":
            if not isinstance(value, str) or not value.strip() or len(value) > 64:
                raise ValueError("timezone must be a valid IANA timezone name")
            tz_value = value.strip()
            if tz_value.upper() not in ("UTC", "GMT"):
                try:
                    from zoneinfo import ZoneInfo

                    ZoneInfo(tz_value)
                except Exception:
                    raise ValueError("timezone must be a valid IANA timezone name")
            cleaned[key] = tz_value
    if not cleaned:
        raise ValueError("No valid preference fields were provided")
    return cleaned


# ── Engine ───────────────────────────────────────────────────────────────────

class ReminderEngine:
    """Jarvis reminder engine with persistence, recurrence and ownership checks."""

    def __init__(self):
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    # -- lifecycle -----------------------------------------------------------

    def start(self):
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="reminder-engine")
        self._thread.start()
        logger.info("Reminder engine started")

    def stop(self):
        self._running = False
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        logger.info("Reminder engine stopped")

    @property
    def is_running(self) -> bool:
        return self._running

    def _run_loop(self):
        while self._running and not self._stop_event.is_set():
            try:
                self.process_due_reminders()
            except Exception as exc:  # pragma: no cover - defensive loop guard
                logger.error("Error in reminder engine loop: %s", exc)
            self._stop_event.wait(30)

    @contextmanager
    def _session(self, db: Optional[Session]):
        if db is not None:
            yield db
        else:
            session = SessionLocal()
            try:
                yield session
            finally:
                session.close()

    # -- preferences ---------------------------------------------------------

    def get_preferences(self, db: Session, user_id: int) -> ReminderPreference:
        pref = db.query(ReminderPreference).filter(ReminderPreference.user_id == user_id).first()
        if pref is None:
            pref = ReminderPreference(user_id=user_id)
            for key, value in PREFERENCE_DEFAULTS.items():
                setattr(pref, key, value)
            db.add(pref)
            db.flush()
        else:
            # Fill in defaults safely for rows created before a new field existed.
            for key, value in PREFERENCE_DEFAULTS.items():
                if getattr(pref, key, None) is None and key not in OPTIONAL_TIME_PREF_KEYS:
                    setattr(pref, key, value)
        return pref

    def update_preferences(self, db: Session, user_id: int, patch: Dict[str, Any]) -> ReminderPreference:
        cleaned = validate_preferences_patch(patch)
        pref = self.get_preferences(db, user_id)
        for key, value in cleaned.items():
            setattr(pref, key, value)
        pref.updated_at = utcnow()
        db.flush()
        return pref

    def reset_preferences(self, db: Session, user_id: int) -> ReminderPreference:
        pref = self.get_preferences(db, user_id)
        for key, value in PREFERENCE_DEFAULTS.items():
            setattr(pref, key, value)
        pref.updated_at = utcnow()
        db.flush()
        return pref

    # -- CRUD ----------------------------------------------------------------

    def _get_owned_reminder(self, db: Session, user_id: int, reminder_id: int) -> Optional[Reminder]:
        return (
            db.query(Reminder)
            .filter(Reminder.id == reminder_id, Reminder.user_id == user_id)
            .first()
        )

    def create_reminder(
        self,
        db: Session,
        user_id: int,
        message: str,
        trigger_time: datetime,
        task_id: Optional[int] = None,
        kind: ReminderFrequency = ReminderFrequency.ONCE,
        interval_count: int = 1,
        interval_unit: Optional[ReminderFrequency] = None,
        quiet_hours_start: Optional[int] = None,
        quiet_hours_end: Optional[int] = None,
        allow_duplicate: bool = False,
    ) -> Reminder:
        if not message or not str(message).strip():
            raise ValueError("Reminder message is required")
        if trigger_time is None:
            raise ValueError("Reminder trigger time is required")
        trigger = to_utc(trigger_time)
        if task_id is not None:
            task = db.query(Task).filter(Task.id == task_id, Task.user_id == user_id).first()
            if task is None:
                raise ValueError("Task not found for this user")
        if isinstance(kind, str):
            kind = ReminderFrequency(kind.lower())
        if interval_unit is not None and isinstance(interval_unit, str):
            interval_unit = ReminderFrequency(interval_unit.lower())
        interval_count = max(1, int(interval_count or 1))
        for hour in (quiet_hours_start, quiet_hours_end):
            if hour is not None and not (0 <= int(hour) <= 23):
                raise ValueError("Quiet hours hour must be between 0 and 23")

        if not allow_duplicate:
            query = db.query(Reminder).filter(
                Reminder.user_id == user_id,
                Reminder.status.in_(ACTIVE_STATUSES),
                Reminder.kind == kind,
                Reminder.trigger_time == trigger,
            )
            if task_id is None:
                query = query.filter(Reminder.task_id.is_(None), Reminder.message == message)
            else:
                query = query.filter(Reminder.task_id == task_id)
            existing = query.first()
            if existing is not None:
                return existing

        reminder = Reminder(
            user_id=user_id,
            task_id=task_id,
            message=str(message).strip(),
            trigger_time=trigger,
            kind=kind,
            interval_count=interval_count,
            interval_unit=interval_unit,
            quiet_hours_start=quiet_hours_start,
            quiet_hours_end=quiet_hours_end,
            status=ReminderStatus.SCHEDULED,
        )
        db.add(reminder)
        db.flush()
        return reminder

    def list_reminders(
        self,
        db: Session,
        user_id: int,
        status: Optional[List[ReminderStatus]] = None,
        task_id: Optional[int] = None,
        limit: int = 100,
    ) -> List[Reminder]:
        query = db.query(Reminder).filter(Reminder.user_id == user_id)
        if status:
            query = query.filter(Reminder.status.in_(status))
        if task_id is not None:
            query = query.filter(Reminder.task_id == task_id)
        return query.order_by(Reminder.trigger_time.asc()).limit(max(1, min(limit, 500))).all()

    def get_reminder(self, db: Session, user_id: int, reminder_id: int) -> Optional[Reminder]:
        return self._get_owned_reminder(db, user_id, reminder_id)

    def update_reminder(self, db: Session, user_id: int, reminder_id: int, **fields) -> Optional[Reminder]:
        reminder = self._get_owned_reminder(db, user_id, reminder_id)
        if reminder is None:
            return None
        if "message" in fields and fields["message"] is not None:
            text = str(fields["message"]).strip()
            if not text:
                raise ValueError("Reminder message cannot be empty")
            reminder.message = text
        if "trigger_time" in fields and fields["trigger_time"] is not None:
            reminder.trigger_time = to_utc(fields["trigger_time"])
        if "kind" in fields and fields["kind"] is not None:
            reminder.kind = fields["kind"] if isinstance(fields["kind"], ReminderFrequency) else ReminderFrequency(fields["kind"])
        if "interval_count" in fields and fields["interval_count"] is not None:
            reminder.interval_count = max(1, int(fields["interval_count"]))
        if "interval_unit" in fields:
            unit = fields["interval_unit"]
            reminder.interval_unit = None if unit is None else (unit if isinstance(unit, ReminderFrequency) else ReminderFrequency(unit))
        if "status" in fields and fields["status"] is not None:
            reminder.status = fields["status"] if isinstance(fields["status"], ReminderStatus) else ReminderStatus(fields["status"])
        for key in ("quiet_hours_start", "quiet_hours_end"):
            if key in fields:
                value = fields[key]
                if value is not None and not (0 <= int(value) <= 23):
                    raise ValueError("Quiet hours hour must be between 0 and 23")
                setattr(reminder, key, value)
        db.flush()
        return reminder

    def delete_reminder(self, db: Session, user_id: int, reminder_id: int) -> bool:
        reminder = self._get_owned_reminder(db, user_id, reminder_id)
        if reminder is None:
            return False
        db.delete(reminder)
        db.flush()
        return True

    def snooze_reminder_app(
        self, db: Session, user_id: int, reminder_id: int, snooze_minutes: int = 15
    ) -> Optional[Reminder]:
        reminder = self._get_owned_reminder(db, user_id, reminder_id)
        if reminder is None:
            return None
        if reminder.status not in (
            ReminderStatus.SENT,
            ReminderStatus.SCHEDULED,
            ReminderStatus.DELIVERED,
        ):
            raise ValueError("Reminder cannot be snoozed in its current state")
        minutes = int(snooze_minutes)
        if not (1 <= minutes <= 1440):
            raise ValueError("snooze_minutes must be between 1 and 1440")
        reminder.trigger_time = utcnow() + timedelta(minutes=minutes)
        reminder.status = ReminderStatus.SCHEDULED
        db.flush()
        return reminder

    def acknowledge_reminder_app(self, db: Session, user_id: int, reminder_id: int) -> Optional[Reminder]:
        reminder = self._get_owned_reminder(db, user_id, reminder_id)
        if reminder is None:
            return None
        reminder.mark_acknowledged()
        db.flush()
        return reminder

    def dismiss_reminder_app(self, db: Session, user_id: int, reminder_id: int) -> Optional[Reminder]:
        reminder = self._get_owned_reminder(db, user_id, reminder_id)
        if reminder is None:
            return None
        reminder.mark_dismissed()
        db.flush()
        return reminder

    def get_upcoming(
        self, db: Session, user_id: int, limit: int = 50, hours: Optional[int] = None
    ) -> List[Reminder]:
        now = utcnow()
        query = db.query(Reminder).filter(
            Reminder.user_id == user_id,
            Reminder.status.in_(ACTIVE_STATUSES),
            Reminder.trigger_time >= now,
        )
        if hours is not None:
            query = query.filter(Reminder.trigger_time <= now + timedelta(hours=hours))
        return query.order_by(Reminder.trigger_time.asc()).limit(limit).all()

    def get_overdue(self, db: Session, user_id: int, limit: int = 100) -> List[Reminder]:
        now = utcnow()
        return (
            db.query(Reminder)
            .filter(
                Reminder.user_id == user_id,
                Reminder.status.in_(ACTIVE_STATUSES),
                Reminder.trigger_time < now,
            )
            .order_by(Reminder.trigger_time.asc())
            .limit(limit)
            .all()
        )

    def get_history(self, db: Session, user_id: int, limit: int = 100) -> List[Reminder]:
        return (
            db.query(Reminder)
            .filter(
                Reminder.user_id == user_id,
                Reminder.status.in_(HISTORY_STATUSES),
            )
            .order_by(Reminder.trigger_time.desc())
            .limit(limit)
            .all()
        )

    # -- task lifecycle hooks (run inside the caller's transaction) ----------

    def _task_reminder_time(self, prefs: ReminderPreference, due_date: datetime) -> Tuple[datetime, Optional[int]]:
        due = to_utc(due_date)
        lead = int(prefs.lead_time_minutes or 0)
        trigger = due - timedelta(minutes=lead)
        now = utcnow()
        if trigger < now:
            if due > now:
                return now, None
            if prefs.overdue_reminders:
                return now, lead
            return now, lead
        return trigger, lead

    def on_task_created(self, db: Session, task: Task) -> Optional[Reminder]:
        if task is None or task.due_date is None:
            return None
        prefs = self.get_preferences(db, task.user_id)
        if not (prefs.master_enabled and prefs.task_notifications and prefs.upcoming_alerts):
            return None
        # Do not create a duplicate for a task that already has an active reminder.
        existing = (
            db.query(Reminder)
            .filter(
                Reminder.user_id == task.user_id,
                Reminder.task_id == task.id,
                Reminder.status.in_(ACTIVE_STATUSES),
            )
            .first()
        )
        if existing is not None:
            return existing
        due = to_utc(task.due_date)
        trigger, lead = self._task_reminder_time(prefs, due)
        overdue = due <= utcnow()
        message = local_reminder_message(
            task.title,
            due,
            kind="once",
            overdue=overdue,
            minutes_before=None if overdue else lead,
        )
        return self.create_reminder(
            db,
            user_id=task.user_id,
            message=message,
            trigger_time=trigger,
            task_id=task.id,
            kind=ReminderFrequency.ONCE,
        )

    def on_task_updated(
        self,
        db: Session,
        task: Task,
        old_due_date: Optional[datetime],
        old_priority: Optional[str] = None,
    ) -> List[Reminder]:
        """Reschedule linked reminders when the deadline changes."""
        old_due = to_utc(old_due_date)
        new_due = to_utc(task.due_date)
        changed: List[Reminder] = []
        if old_due == new_due:
            return changed

        reminders = (
            db.query(Reminder)
            .filter(
                Reminder.user_id == task.user_id,
                Reminder.task_id == task.id,
                Reminder.status.in_(ACTIVE_STATUSES),
            )
            .all()
        )
        if new_due is None:
            for reminder in reminders:
                reminder.status = ReminderStatus.CANCELLED
                reminder.dismissed_at = utcnow()
                changed.append(reminder)
            db.flush()
            return changed

        if old_due is None:
            created = self.on_task_created(db, task)
            return [created] if created else []

        delta = new_due - old_due
        prefs = self.get_preferences(db, task.user_id)
        for reminder in reminders:
            if reminder.kind == ReminderFrequency.ONCE:
                reminder.trigger_time = to_utc(reminder.trigger_time) + delta
            else:
                reminder.trigger_time = to_utc(reminder.trigger_time) + delta
            if not prefs.master_enabled:
                reminder.status = ReminderStatus.CANCELLED
            changed.append(reminder)
        if not reminders:
            # The previous reminder was acknowledged/dismissed. An explicit
            # deadline change starts a fresh reminder for the new deadline.
            created = self.on_task_created(db, task)
            if created is not None:
                changed.append(created)
        db.flush()
        return changed

    def on_task_completed(self, db: Session, task_id: int, user_id: int) -> int:
        reminders = (
            db.query(Reminder)
            .filter(
                Reminder.user_id == user_id,
                Reminder.task_id == task_id,
                Reminder.status.in_(ACTIVE_STATUSES),
            )
            .all()
        )
        now = utcnow()
        for reminder in reminders:
            reminder.status = ReminderStatus.CANCELLED
            reminder.dismissed_at = now
        db.flush()
        return len(reminders)

    def on_task_deleted(self, db: Session, task_id: int, user_id: int) -> int:
        """Detach and cancel reminders so task deletion keeps reminder history."""
        reminders = (
            db.query(Reminder)
            .filter(Reminder.user_id == user_id, Reminder.task_id == task_id)
            .all()
        )
        now = utcnow()
        for reminder in reminders:
            reminder.task_id = None
            if reminder.status in ACTIVE_STATUSES:
                reminder.status = ReminderStatus.CANCELLED
                reminder.dismissed_at = now
        db.flush()
        return len(reminders)

    def on_task_reopened(self, db: Session, task: Task) -> Optional[Reminder]:
        return self.on_task_created(db, task)

    def ensure_task_reminders(self, db: Session, user_id: int) -> List[Reminder]:
        """Backfill reminders for the user's open tasks that have a due date."""
        prefs = self.get_preferences(db, user_id)
        if not (prefs.master_enabled and prefs.task_notifications and prefs.upcoming_alerts):
            return []
        tasks = (
            db.query(Task)
            .filter(
                Task.user_id == user_id,
                Task.completed == False,  # noqa: E712
                Task.due_date.isnot(None),
            )
            .all()
        )
        created: List[Reminder] = []
        for task in tasks:
            task_reminders = (
                db.query(Reminder)
                .filter(
                    Reminder.user_id == user_id,
                    Reminder.task_id == task.id,
                )
                .all()
            )
            if any(r.status in ACTIVE_STATUSES for r in task_reminders):
                continue
            # Done/Acknowledge/Dismiss must stay closed until the user changes
            # the deadline or reopens the task. Do not resurrect them on sync.
            if any(
                r.status in (ReminderStatus.ACKNOWLEDGED, ReminderStatus.DISMISSED)
                for r in task_reminders
            ):
                continue
            reminder = self.on_task_created(db, task)
            if reminder is not None:
                created.append(reminder)
        return created

    # -- delivery processing -------------------------------------------------

    def process_due_reminders(self, db: Optional[Session] = None) -> List[int]:
        """Deliver due reminders and advance recurring ones. Returns reminder ids."""
        processed: List[int] = []
        with self._session(db) as session:
            now = utcnow()
            due = (
                session.query(Reminder)
                .outerjoin(Task, Reminder.task_id == Task.id)
                .filter(
                    Reminder.status == ReminderStatus.SCHEDULED,
                    Reminder.trigger_time <= now,
                    or_(Reminder.task_id.is_(None), Task.completed == False),  # noqa: E712
                )
                .all()
            )
            for reminder in due:
                try:
                    if not self._deliver_reminder(session, reminder, now):
                        continue
                    processed.append(reminder.id)
                except Exception as exc:
                    session.rollback()
                    logger.error("Error delivering reminder %s: %s", reminder.id, exc)
            if db is None:
                session.commit()
        return processed

    def _deliver_reminder(self, db: Session, reminder: Reminder, now: datetime) -> bool:
        prefs = self.get_preferences(db, reminder.user_id)
        if not (prefs.master_enabled and prefs.task_notifications):
            if reminder.kind == ReminderFrequency.ONCE:
                reminder.status = ReminderStatus.CANCELLED
            db.flush()
            return False

        trigger = to_utc(reminder.trigger_time)
        last = to_utc(reminder.last_delivered_at)
        # Duplicate prevention: this occurrence was already delivered.
        if last is not None and last >= trigger:
            self._advance_recurrence(reminder, prefs, now)
            db.flush()
            return False

        if reminder.quiet_hours_start is not None and reminder.quiet_hours_end is not None:
            if not self._within_quiet_hours(reminder, now):
                pass

        push_ok = True
        try:
            from app.services.push_service import push_service

            push_service.send_to_user(
                reminder.user_id,
                db,
                title="RajOS Reminder",
                body=reminder.message,
                url="/tasks",
            )
        except Exception as exc:
            push_ok = False
            logger.warning("Push delivery failed for reminder %s: %s", reminder.id, exc)

        if not push_ok:
            reminder.delivery_attempts = (reminder.delivery_attempts or 0) + 1
            if reminder.delivery_attempts >= int(prefs.max_attempts or 3):
                reminder.status = ReminderStatus.FAILED
            else:
                reminder.trigger_time = now + timedelta(minutes=int(prefs.repeat_interval_minutes or 10))
            db.flush()
            return False

        reminder.last_delivered_at = now
        reminder.delivery_attempts = (reminder.delivery_attempts or 0) + 1

        if reminder.kind != ReminderFrequency.ONCE:
            self._advance_recurrence(reminder, prefs, now)
        else:
            reminder.status = ReminderStatus.SENT
        db.flush()
        return True

    def _advance_recurrence(self, reminder: Reminder, prefs: ReminderPreference, now: datetime) -> None:
        if reminder.kind == ReminderFrequency.ONCE:
            reminder.status = ReminderStatus.SENT
            return
        if not prefs.recurring_reminders:
            reminder.status = ReminderStatus.SENT
            return
        current = to_utc(reminder.trigger_time)
        nxt = next_occurrence(
            current,
            reminder.kind,
            reminder.interval_count,
            reminder.interval_unit,
            prefs.timezone,
        )
        # Skip missed occurrences until the next one is in the future.
        guard = 0
        while nxt is not None and nxt <= now and guard < 500:
            nxt = next_occurrence(
                nxt,
                reminder.kind,
                reminder.interval_count,
                reminder.interval_unit,
                prefs.timezone,
            )
            guard += 1
        if nxt is None:
            reminder.status = ReminderStatus.SENT
        else:
            reminder.trigger_time = nxt
            reminder.status = ReminderStatus.SCHEDULED

    def _within_quiet_hours(self, reminder: Reminder, now: datetime) -> bool:
        if reminder.quiet_hours_start is None or reminder.quiet_hours_end is None:
            return True
        start = int(reminder.quiet_hours_start)
        end = int(reminder.quiet_hours_end)
        hour = to_utc(now).hour
        if start == end:
            return True
        if start <= end:
            return not (start <= hour < end)
        return not (hour >= start or hour < end)

    # -- legacy / convenience API (used by older callers and tests) ----------

    def set_reminder(
        self,
        user_id: int,
        message: str,
        trigger_time: datetime,
        task_id: Optional[int] = None,
        frequency: ReminderFrequency = ReminderFrequency.ONCE,
        interval_count: int = 1,
        interval_unit: Optional[ReminderFrequency] = None,
        quiet_hours_start: Optional[int] = None,
        quiet_hours_end: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> Reminder:
        with self._session(db) as session:
            reminder = self.create_reminder(
                session,
                user_id=user_id,
                message=message,
                trigger_time=trigger_time,
                task_id=task_id,
                kind=frequency,
                interval_count=interval_count,
                interval_unit=interval_unit,
                quiet_hours_start=quiet_hours_start,
                quiet_hours_end=quiet_hours_end,
            )
            if db is None:
                session.commit()
                session.refresh(reminder)
            return reminder

    def _calculate_trigger_time(self, due_date: datetime, offset: str) -> datetime:
        """Calculate a trigger time from a base date and an offset string."""
        base = to_utc(due_date) or utcnow()
        text = (offset or "").strip().lower()

        if text.startswith("custom:"):
            hhmm = text.split(":", 1)[1].strip()
            match = TIME_RE.match(hhmm)
            if match:
                now = utcnow()
                candidate = now.replace(
                    hour=int(match.group(1)), minute=int(match.group(2)), second=0, microsecond=0
                )
                if candidate <= now:
                    candidate += timedelta(days=1)
                return candidate
            return base

        if text in ("at deadline", "deadline", "due", ""):
            return base

        match = re.match(r"(\d+)\s*(day|hour|minute|min)s?\s*(before|after)?", text)
        if match:
            count = max(1, int(match.group(1)))
            unit = match.group(2)
            direction = match.group(3) or "before"
            delta = {
                "day": timedelta(days=count),
                "hour": timedelta(hours=count),
                "minute": timedelta(minutes=count),
                "min": timedelta(minutes=count),
            }[unit]
            return base - delta if direction == "before" else base + delta
        return base

    def schedule_task_reminder(
        self,
        user_id: int,
        task_id: int,
        trigger_offset: str,
        db: Optional[Session] = None,
    ) -> Reminder:
        with self._session(db) as session:
            task = session.query(Task).filter(Task.id == task_id, Task.user_id == user_id).first()
            if task is None:
                raise ValueError(f"Task {task_id} not found or not accessible")
            if task.due_date is None:
                raise ValueError(f"Task {task_id} has no due_date set")
            trigger_time = self._calculate_trigger_time(task.due_date, trigger_offset)
            writer_result = reminder_writer.generate(
                task.title, to_utc(task.due_date), kind="once", allow_llm=True
            )
            reminder = self.create_reminder(
                session,
                user_id=user_id,
                message=writer_result["message"],
                trigger_time=trigger_time,
                task_id=task_id,
            )
            if db is None:
                session.commit()
                session.refresh(reminder)
            return reminder

    def get_user_reminders(
        self,
        user_id: int,
        status: Optional[List[ReminderStatus]] = None,
        limit: int = 50,
        db: Optional[Session] = None,
    ) -> List[Reminder]:
        with self._session(db) as session:
            reminders = self.list_reminders(session, user_id, status=status, limit=limit)
            # Detach from the temporary session so attributes stay readable.
            session.expunge_all()
            return reminders

    def snooze_reminder(
        self,
        reminder_id: int,
        snooze_minutes: int = 15,
        user_id: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> bool:
        with self._session(db) as session:
            reminder = session.query(Reminder).filter(Reminder.id == reminder_id).first()
            if reminder is None:
                return False
            if user_id is not None and reminder.user_id != user_id:
                return False
            try:
                self.snooze_reminder_app(session, reminder.user_id, reminder_id, snooze_minutes)
            except ValueError:
                return False
            if db is None:
                session.commit()
            return True

    def acknowledge_reminder(
        self,
        reminder_id: int,
        user_id: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> bool:
        with self._session(db) as session:
            reminder = session.query(Reminder).filter(Reminder.id == reminder_id).first()
            if reminder is None:
                return False
            if user_id is not None and reminder.user_id != user_id:
                return False
            reminder.mark_acknowledged()
            if db is None:
                session.commit()
            else:
                session.flush()
            return True

    def dismiss_reminder(
        self,
        reminder_id: int,
        user_id: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> bool:
        with self._session(db) as session:
            reminder = session.query(Reminder).filter(Reminder.id == reminder_id).first()
            if reminder is None:
                return False
            if user_id is not None and reminder.user_id != user_id:
                return False
            reminder.mark_dismissed()
            if db is None:
                session.commit()
            else:
                session.flush()
            return True

    def complete_task_reminder(
        self, task_id: int, user_id: int, db: Optional[Session] = None
    ) -> bool:
        with self._session(db) as session:
            task = session.query(Task).filter(Task.id == task_id, Task.user_id == user_id).first()
            if task is None:
                return False
            self.on_task_completed(session, task_id, user_id)
            if db is None:
                session.commit()
            else:
                session.flush()
            return True

    def get_daily_briefing(self, user_id: int, date: Optional[datetime] = None) -> Dict[str, Any]:
        day = to_utc(date) if date else utcnow()
        start_of_day = day.replace(hour=0, minute=0, second=0, microsecond=0)
        end_of_day = start_of_day + timedelta(days=1)
        now = utcnow()

        with self._session(None) as db:
            prefs = self.get_preferences(db, user_id)
            tasks = (
                db.query(Task)
                .filter(
                    Task.user_id == user_id,
                    Task.completed == False,  # noqa: E712
                    Task.due_date.isnot(None),
                    Task.due_date >= start_of_day,
                    Task.due_date < end_of_day,
                )
                .all()
            )
            overdue_tasks = (
                db.query(Task)
                .filter(
                    Task.user_id == user_id,
                    Task.completed == False,  # noqa: E712
                    Task.due_date.isnot(None),
                    Task.due_date < now,
                )
                .all()
            )
            reminders = (
                db.query(Reminder)
                .filter(
                    Reminder.user_id == user_id,
                    Reminder.trigger_time >= start_of_day,
                    Reminder.trigger_time < end_of_day,
                    Reminder.status.in_(ACTIVE_STATUSES),
                )
                .all()
            )
            completed_today = (
                db.query(Task)
                .filter(
                    Task.user_id == user_id,
                    Task.completed == True,  # noqa: E712
                    Task.completed_at >= start_of_day,
                    Task.completed_at < end_of_day,
                )
                .count()
            )

            high = [t for t in tasks if t.priority == "high"]
            medium = [t for t in tasks if t.priority == "medium"]
            low = [t for t in tasks if t.priority == "low"]

            return {
                "date": day.strftime("%B %d, %Y"),
                "day_of_week": day.strftime("%A"),
                "tasks_today": len(tasks),
                "high_priority": len(high),
                "medium_priority": len(medium),
                "low_priority": len(low),
                "overdue_tasks": len(overdue_tasks),
                "completed_today": completed_today,
                "tasks": [
                    {
                        "id": t.id,
                        "title": t.title,
                        "priority": t.priority,
                        "due": t.due_date.isoformat() if t.due_date else None,
                        "completed": t.completed,
                    }
                    for t in sorted(tasks, key=lambda x: (x.due_date or now))
                ],
                "overdue": [
                    {
                        "id": t.id,
                        "title": t.title,
                        "priority": t.priority,
                        "due": t.due_date.isoformat() if t.due_date else None,
                    }
                    for t in sorted(overdue_tasks, key=lambda x: (x.due_date or now))
                ],
                "reminders": [
                    {
                        "id": r.id,
                        "message": r.message,
                        "trigger": r.trigger_time.isoformat() if r.trigger_time else None,
                    }
                    for r in sorted(reminders, key=lambda x: x.trigger_time or now)
                ],
                "quiet_hours": {
                    "start": prefs.quiet_hours_start,
                    "end": prefs.quiet_hours_end,
                    "active": is_within_quiet_hours(prefs, now),
                },
                "recommendations": self._generate_recommendations(
                    tasks, overdue_tasks, completed_today
                ),
            }

    def _generate_recommendations(
        self,
        tasks: List[Task],
        overdue_tasks: List[Task],
        completed_today: int,
    ) -> List[str]:
        recommendations: List[str] = []
        if overdue_tasks:
            recommendations.append(
                f"You have {len(overdue_tasks)} overdue task(s). Prioritize completing them."
            )
        if completed_today > 0:
            recommendations.append(f"Great! You completed {completed_today} task(s) today.")
        high_priority_tasks = [t for t in tasks if t.priority == "high"]
        if high_priority_tasks:
            recommendations.append(
                f"Start with your {len(high_priority_tasks)} high-priority task(s)."
            )
        if not recommendations:
            recommendations.append("You're all caught up! Take time to relax.")
        return recommendations


# Singleton instance
_reminder_engine_instance: Optional[ReminderEngine] = None


def get_reminder_engine() -> ReminderEngine:
    global _reminder_engine_instance
    if _reminder_engine_instance is None:
        _reminder_engine_instance = ReminderEngine()
    return _reminder_engine_instance
