"""RajOS V2 — Jarvis Personal Assistant API.

All reminder endpoints require a valid JWT and check ownership of the reminder
or task. Delivery is local to the Android app (notification + TextToSpeech);
no SMS or phone-call provider is used.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.models.reminder import Reminder, ReminderFrequency, ReminderStatus
from app.models.reminder_preference import ReminderPreference
from app.models.task import Task
from app.models.user import User
from app.security.dependencies import get_current_user_strict
from app.services.personal_assistant import PersonalAssistant, get_personal_assistant
from app.services.reminder_engine import (
    ReminderEngine,
    get_reminder_engine,
    is_within_quiet_hours,
    to_utc,
    utcnow,
)
from app.services.reminder_writer import reminder_writer

router = APIRouter(prefix="/v2/assistant", tags=["Personal Assistant V2"])


# ── Schemas ──────────────────────────────────────────────────────────────────

class SetReminderRequest(BaseModel):
    message: Optional[str] = Field(None, description="Reminder message text")
    trigger_offset: Optional[str] = Field(
        None,
        description="When to trigger: '1 day before', '1 hour before', 'at deadline', 'custom:HH:MM', 'in 10 minutes'",
    )
    trigger_time: Optional[datetime] = Field(None, description="Explicit trigger time (ISO 8601)")
    task_id: Optional[int] = Field(None, description="Optional linked task ID")
    kind: Optional[str] = Field(None, description="once | daily | weekly | monthly | yearly | custom")
    frequency: Optional[str] = Field(None, description="Alias for kind")
    interval_count: int = Field(1, ge=1, le=999)
    interval_unit: Optional[str] = None
    quiet_hours_start: Optional[int] = Field(None, ge=0, le=23)
    quiet_hours_end: Optional[int] = Field(None, ge=0, le=23)
    use_ai: bool = Field(True, description="Ask the configured LLM for natural wording when message is omitted")


class UpdateReminderRequest(BaseModel):
    message: Optional[str] = None
    trigger_time: Optional[datetime] = None
    kind: Optional[str] = None
    interval_count: Optional[int] = Field(None, ge=1, le=999)
    interval_unit: Optional[str] = None
    quiet_hours_start: Optional[int] = Field(None, ge=0, le=23)
    quiet_hours_end: Optional[int] = Field(None, ge=0, le=23)
    status: Optional[str] = None


class SnoozeRequest(BaseModel):
    snooze_minutes: int = Field(15, ge=1, le=1440)


class SnoozeLegacyRequest(BaseModel):
    snooze_minutes: int = Field(15, ge=1, le=1440)


class DailyBriefingRequest(BaseModel):
    date: Optional[str] = None


class VoiceSettingsRequest(BaseModel):
    voice_enabled: bool


class WordingRequest(BaseModel):
    task_id: int
    use_ai: bool = True


class DeadlineRequest(BaseModel):
    due_date: Optional[datetime] = None


class PreferencesPayload(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _reject_non_bool_flags(cls, data):
        if isinstance(data, dict):
            for key in (
                "master_enabled",
                "task_notifications",
                "voice_reminders",
                "daily_briefing",
                "overdue_reminders",
                "upcoming_alerts",
                "recurring_reminders",
            ):
                if key in data and data[key] is not None and not isinstance(data[key], bool):
                    raise ValueError(f"{key} must be true or false")
        return data

    master_enabled: Optional[bool] = None
    task_notifications: Optional[bool] = None
    voice_reminders: Optional[bool] = None
    daily_briefing: Optional[bool] = None
    overdue_reminders: Optional[bool] = None
    upcoming_alerts: Optional[bool] = None
    recurring_reminders: Optional[bool] = None
    morning_briefing_time: Optional[str] = None
    evening_summary_time: Optional[str] = None
    lead_time_minutes: Optional[int] = None
    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None
    max_attempts: Optional[int] = None
    repeat_interval_minutes: Optional[int] = None
    timezone: Optional[str] = None


class RegisterDeviceRequest(BaseModel):
    device_id: str
    platform: str
    push_token: str


class UnregisterDeviceRequest(BaseModel):
    device_id: str


class CheckDeviceRequest(BaseModel):
    device_id: str


# ── Helpers ──────────────────────────────────────────────────────────────────

def _enum_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value).lower()


def _iso(dt: Optional[datetime]) -> Optional[str]:
    dt = to_utc(dt)
    return dt.isoformat() if dt else None


def _parse_frequency(value: Optional[str]) -> Optional[ReminderFrequency]:
    if value is None:
        return None
    text = str(value).strip().lower()
    for freq in ReminderFrequency:
        if freq.value == text or freq.name.lower() == text:
            return freq
    raise HTTPException(status_code=400, detail=f"Unsupported reminder kind: {value}")


def _parse_status(value: Optional[str]) -> Optional[ReminderStatus]:
    if value is None:
        return None
    text = str(value).strip().lower()
    for st in ReminderStatus:
        if st.value == text or st.name.lower() == text:
            return st
    raise HTTPException(status_code=400, detail=f"Unsupported reminder status: {value}")


def _serialize_reminder(reminder: Reminder, task: Optional[Task] = None) -> Dict[str, Any]:
    now = utcnow()
    trigger = to_utc(reminder.trigger_time)
    overdue = bool(
        trigger is not None
        and trigger < now
        and reminder.status in (ReminderStatus.SCHEDULED, ReminderStatus.SENT)
    )
    urgency = "overdue" if overdue else ("urgent" if (task and task.priority == "high") else "normal")
    return {
        "id": reminder.id,
        "user_id": reminder.user_id,
        "task_id": reminder.task_id,
        "task_title": task.title if task is not None else None,
        "kind": _enum_value(reminder.kind),
        "frequency": _enum_value(reminder.kind),
        "interval_count": reminder.interval_count,
        "interval_unit": _enum_value(reminder.interval_unit),
        "message": reminder.message,
        "trigger_time": _iso(reminder.trigger_time),
        "status": _enum_value(reminder.status),
        "delivery_attempts": reminder.delivery_attempts or 0,
        "last_delivered_at": _iso(reminder.last_delivered_at),
        "acknowledged_at": _iso(reminder.acknowledged_at),
        "dismissed_at": _iso(reminder.dismissed_at),
        "quiet_hours_start": reminder.quiet_hours_start,
        "quiet_hours_end": reminder.quiet_hours_end,
        "created_at": _iso(reminder.created_at),
        "overdue": overdue,
        "urgency": urgency,
    }


def _serialize_preferences(pref: ReminderPreference) -> Dict[str, Any]:
    return {
        "master_enabled": bool(pref.master_enabled),
        "task_notifications": bool(pref.task_notifications),
        "voice_reminders": bool(pref.voice_reminders),
        "daily_briefing": bool(pref.daily_briefing),
        "overdue_reminders": bool(pref.overdue_reminders),
        "upcoming_alerts": bool(pref.upcoming_alerts),
        "recurring_reminders": bool(pref.recurring_reminders),
        "morning_briefing_time": pref.morning_briefing_time,
        "evening_summary_time": pref.evening_summary_time,
        "lead_time_minutes": pref.lead_time_minutes,
        "quiet_hours_start": pref.quiet_hours_start,
        "quiet_hours_end": pref.quiet_hours_end,
        "max_attempts": pref.max_attempts,
        "repeat_interval_minutes": pref.repeat_interval_minutes,
        "timezone": pref.timezone,
        "last_sync_at": _iso(pref.last_sync_at),
        "updated_at": _iso(pref.updated_at),
        "quiet_hours_active": is_within_quiet_hours(pref),
    }


def _task_map(db: Session, user_id: int, reminders: List[Reminder]) -> Dict[int, Task]:
    ids = {r.task_id for r in reminders if r.task_id is not None}
    if not ids:
        return {}
    rows = db.query(Task).filter(Task.user_id == user_id, Task.id.in_(ids)).all()
    return {t.id: t for t in rows}


def _serialize_tasks(db: Session, user_id: int, tasks: List[Task]) -> List[Dict[str, Any]]:
    return [
        {
            "id": t.id,
            "title": t.title,
            "description": t.description,
            "completed": bool(t.completed),
            "priority": t.priority or "normal",
            "due_date": _iso(t.due_date),
            "completed_at": _iso(t.completed_at),
        }
        for t in tasks
    ]


def _get_owned_task(db: Session, user_id: int, task_id: int) -> Task:
    task = db.query(Task).filter(Task.id == task_id, Task.user_id == user_id).first()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


def _get_owned_reminder(db: Session, user_id: int, reminder_id: int) -> Reminder:
    reminder = (
        db.query(Reminder)
        .filter(Reminder.id == reminder_id, Reminder.user_id == user_id)
        .first()
    )
    if reminder is None:
        raise HTTPException(status_code=404, detail="Reminder not found")
    return reminder


# ── Reminder CRUD ────────────────────────────────────────────────────────────

@router.get("/reminders")
def list_reminders(
    status_filter: Optional[str] = Query(None, alias="status"),
    task_id: Optional[int] = None,
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    statuses = None
    if status_filter:
        parsed = []
        for part in status_filter.split(","):
            st = _parse_status(part.strip())
            if st:
                parsed.append(st)
        statuses = parsed
    reminders = engine.list_reminders(db, user.id, status=statuses, task_id=task_id, limit=limit)
    tasks = _task_map(db, user.id, reminders)
    return [_serialize_reminder(r, tasks.get(r.task_id)) for r in reminders]


@router.get("/reminders/upcoming")
def upcoming_reminders(
    hours: Optional[int] = Query(None, ge=1, le=8760),
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminders = engine.get_upcoming(db, user.id, limit=limit, hours=hours)
    tasks = _task_map(db, user.id, reminders)
    return [_serialize_reminder(r, tasks.get(r.task_id)) for r in reminders]


@router.get("/reminders/overdue")
def overdue_reminders(
    limit: int = Query(100, ge=1, le=300),
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminders = engine.get_overdue(db, user.id, limit=limit)
    tasks = _task_map(db, user.id, reminders)
    return [_serialize_reminder(r, tasks.get(r.task_id)) for r in reminders]


@router.get("/reminders/history")
def reminder_history(
    limit: int = Query(100, ge=1, le=300),
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminders = engine.get_history(db, user.id, limit=limit)
    tasks = _task_map(db, user.id, reminders)
    return [_serialize_reminder(r, tasks.get(r.task_id)) for r in reminders]


@router.post("/reminders", status_code=status.HTTP_201_CREATED)
@router.post("/reminders/set", status_code=status.HTTP_201_CREATED)
def create_reminder(
    req: SetReminderRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    task = None
    trigger_time = to_utc(req.trigger_time) if req.trigger_time else None

    if req.task_id is not None:
        task = _get_owned_task(db, user.id, req.task_id)
        if trigger_time is None:
            if req.trigger_offset:
                base = task.due_date or utcnow()
                trigger_time = engine._calculate_trigger_time(base, req.trigger_offset)
            elif task.due_date is not None:
                prefs = engine.get_preferences(db, user.id)
                trigger_time = to_utc(task.due_date) - timedelta(minutes=int(prefs.lead_time_minutes or 0))
            else:
                raise HTTPException(
                    status_code=400,
                    detail="trigger_time, trigger_offset, or a task due date is required",
                )
    elif trigger_time is None:
        if req.trigger_offset:
            base = utcnow()
            offset = req.trigger_offset.strip().lower()
            rel = None
            if offset.startswith("in "):
                parts = offset[3:].split()
                if len(parts) >= 2 and parts[0].isdigit():
                    unit = parts[1].rstrip("s")
                    if unit in ("minute", "min", "hour", "day", "week"):
                        delta = {
                            "minute": timedelta(minutes=int(parts[0])),
                            "min": timedelta(minutes=int(parts[0])),
                            "hour": timedelta(hours=int(parts[0])),
                            "day": timedelta(days=int(parts[0])),
                            "week": timedelta(weeks=int(parts[0])),
                        }[unit]
                        rel = base + delta
            trigger_time = rel or engine._calculate_trigger_time(base, req.trigger_offset)
        else:
            raise HTTPException(status_code=400, detail="trigger_time or trigger_offset is required")
    elif trigger_time <= utcnow() and not req.task_id:
        raise HTTPException(status_code=400, detail="trigger_time must be in the future")

    kind = _parse_frequency(req.frequency or req.kind) or ReminderFrequency.ONCE
    interval_unit = _parse_frequency(req.interval_unit)

    message = (req.message or "").strip()
    if not message:
        if task is not None:
            wording = reminder_writer.generate(
                task.title,
                to_utc(task.due_date),
                kind=kind.value,
                overdue=bool(task.due_date and to_utc(task.due_date) < utcnow()),
                allow_llm=req.use_ai,
            )
            message = wording["message"]
        else:
            message = f"Reminder for {to_utc(trigger_time).strftime('%d %b %Y %H:%M UTC')}"

    try:
        reminder = engine.create_reminder(
            db,
            user_id=user.id,
            message=message,
            trigger_time=trigger_time,
            task_id=req.task_id,
            kind=kind,
            interval_count=req.interval_count,
            interval_unit=interval_unit,
            quiet_hours_start=req.quiet_hours_start,
            quiet_hours_end=req.quiet_hours_end,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    db.commit()
    db.refresh(reminder)
    return _serialize_reminder(reminder, task)


@router.get("/reminders/{reminder_id}")
def get_reminder(
    reminder_id: int,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    reminder = _get_owned_reminder(db, user.id, reminder_id)
    task = None
    if reminder.task_id is not None:
        task = db.query(Task).filter(Task.id == reminder.task_id, Task.user_id == user.id).first()
    return _serialize_reminder(reminder, task)


@router.patch("/reminders/{reminder_id}")
@router.put("/reminders/{reminder_id}")
def update_reminder(
    reminder_id: int,
    req: UpdateReminderRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminder = _get_owned_reminder(db, user.id, reminder_id)
    fields = req.model_dump(exclude_unset=True)
    if "kind" in fields:
        fields["kind"] = _parse_frequency(fields["kind"])
    if "interval_unit" in fields:
        fields["interval_unit"] = _parse_frequency(fields["interval_unit"])
    if "status" in fields:
        fields["status"] = _parse_status(fields["status"])
    if "trigger_time" in fields and fields["trigger_time"] is not None:
        fields["trigger_time"] = to_utc(fields["trigger_time"])
    try:
        updated = engine.update_reminder(db, user.id, reminder.id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    db.refresh(updated)
    task = None
    if updated.task_id is not None:
        task = db.query(Task).filter(Task.id == updated.task_id, Task.user_id == user.id).first()
    return _serialize_reminder(updated, task)


@router.delete("/reminders/{reminder_id}")
def delete_reminder(
    reminder_id: int,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    if not engine.delete_reminder(db, user.id, reminder_id):
        raise HTTPException(status_code=404, detail="Reminder not found")
    db.commit()
    return {"id": reminder_id, "deleted": True}


@router.post("/reminders/{reminder_id}/snooze")
def snooze_reminder_by_id(
    reminder_id: int,
    req: SnoozeRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    try:
        reminder = engine.snooze_reminder_app(db, user.id, reminder_id, req.snooze_minutes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if reminder is None:
        raise HTTPException(status_code=404, detail="Reminder not found")
    db.commit()
    db.refresh(reminder)
    return _serialize_reminder(reminder)


@router.post("/reminders/{reminder_id}/acknowledge")
def acknowledge_reminder_by_id(
    reminder_id: int,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminder = engine.acknowledge_reminder_app(db, user.id, reminder_id)
    if reminder is None:
        raise HTTPException(status_code=404, detail="Reminder not found")
    db.commit()
    db.refresh(reminder)
    return _serialize_reminder(reminder)


@router.post("/reminders/{reminder_id}/dismiss")
def dismiss_reminder_by_id(
    reminder_id: int,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminder = engine.dismiss_reminder_app(db, user.id, reminder_id)
    if reminder is None:
        raise HTTPException(status_code=404, detail="Reminder not found")
    db.commit()
    db.refresh(reminder)
    return _serialize_reminder(reminder)


# ── Legacy "latest active reminder" endpoints ────────────────────────────────

@router.post("/reminders/snooze-legacy")
def snooze_latest_reminder(
    req: SnoozeLegacyRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminders = engine.list_reminders(
        db, user.id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=1
    )
    if not reminders:
        raise HTTPException(status_code=404, detail="No active reminders to snooze")
    reminder = engine.snooze_reminder_app(db, user.id, reminders[0].id, req.snooze_minutes)
    db.commit()
    db.refresh(reminder)
    return _serialize_reminder(reminder)


@router.post("/reminders/acknowledge-latest")
def acknowledge_latest_reminder(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminders = engine.list_reminders(
        db, user.id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=1
    )
    if not reminders:
        raise HTTPException(status_code=404, detail="No active reminders to acknowledge")
    reminder = engine.acknowledge_reminder_app(db, user.id, reminders[0].id)
    db.commit()
    db.refresh(reminder)
    return _serialize_reminder(reminder)


@router.post("/reminders/dismiss-latest")
def dismiss_latest_reminder(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    reminders = engine.list_reminders(
        db, user.id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=1
    )
    if not reminders:
        raise HTTPException(status_code=404, detail="No active reminders to dismiss")
    reminder = engine.dismiss_reminder_app(db, user.id, reminders[0].id)
    db.commit()
    db.refresh(reminder)
    return _serialize_reminder(reminder)


# ── Task-linked reminder actions ─────────────────────────────────────────────

@router.post("/reminders/complete-task/{task_id}")
@router.post("/reminders/task/{task_id}/cancel")
def cancel_task_reminders(
    task_id: int,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    _get_owned_task(db, user.id, task_id)
    engine = get_reminder_engine()
    count = engine.on_task_completed(db, task_id, user.id)
    db.commit()
    return {"task_id": task_id, "reminders_cancelled": count}


@router.post("/tasks/{task_id}/deadline")
def update_task_deadline(
    task_id: int,
    req: DeadlineRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    """Update a task deadline and reschedule its reminder(s)."""
    task = _get_owned_task(db, user.id, task_id)
    old_due = task.due_date
    task.due_date = req.due_date
    if req.due_date is not None and to_utc(req.due_date) < utcnow() and not task.completed:
        pass
    engine = get_reminder_engine()
    changed = engine.on_task_updated(db, task, old_due, task.priority)
    db.commit()
    for reminder in changed:
        db.refresh(reminder)
    return {
        "task": _serialize_tasks(db, user.id, [task])[0],
        "reminders": [_serialize_reminder(r, task) for r in changed],
    }


@router.post("/reminders/task/{task_id}/reschedule")
def reschedule_task_reminders(
    task_id: int,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    """Cancel active reminders for a task and recreate them from its deadline."""
    task = _get_owned_task(db, user.id, task_id)
    engine = get_reminder_engine()
    engine.on_task_completed(db, task_id, user.id)
    db.flush()
    if task.completed:
        db.commit()
        return {"task_id": task_id, "reminders": []}
    created = engine.on_task_created(db, task)
    db.commit()
    reminders = [created] if created is not None else []
    for r in reminders:
        db.refresh(r)
    return {
        "task_id": task_id,
        "reminders": [_serialize_reminder(r, task) for r in reminders],
    }


@router.post("/reminders/wording")
def generate_wording(
    req: WordingRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    assistant = get_personal_assistant(user.id)
    wording = assistant.generate_reminder_wording(req.task_id, allow_llm=req.use_ai, db=db)
    if wording is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return wording


# ── Preferences ──────────────────────────────────────────────────────────────

@router.get("/preferences")
def get_preferences(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    pref = engine.get_preferences(db, user.id)
    db.commit()
    db.refresh(pref)
    return _serialize_preferences(pref)


@router.put("/preferences")
@router.patch("/preferences")
def update_preferences(
    payload: PreferencesPayload,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    patch = payload.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=400, detail="No preference fields were provided")
    try:
        pref = engine.update_preferences(db, user.id, patch)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    db.refresh(pref)
    return _serialize_preferences(pref)


@router.post("/preferences/reset")
def reset_preferences(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    pref = engine.reset_preferences(db, user.id)
    db.commit()
    db.refresh(pref)
    return _serialize_preferences(pref)


# ── Android sync ─────────────────────────────────────────────────────────────

@router.get("/sync")
def sync_payload(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    """Everything the Android companion needs in one authenticated call."""
    engine = get_reminder_engine()
    try:
        engine.ensure_task_reminders(db, user.id)
    except Exception:
        db.rollback()
        raise
    pref = engine.get_preferences(db, user.id)
    pref.last_sync_at = utcnow()
    db.flush()

    tasks = (
        db.query(Task)
        .filter(Task.user_id == user.id, Task.completed == False)  # noqa: E712
        .order_by(Task.due_date.asc().nullslast(), Task.id.desc())
        .all()
    )
    active = engine.list_reminders(
        db,
        user.id,
        status=[ReminderStatus.SCHEDULED, ReminderStatus.SENT],
        limit=300,
    )
    task_lookup = {t.id: t for t in tasks}
    db.commit()
    db.refresh(pref)
    return {
        "server_time": _iso(utcnow()),
        "tasks": _serialize_tasks(db, user.id, tasks),
        "reminders": [_serialize_reminder(r, task_lookup.get(r.task_id)) for r in active],
        "preferences": _serialize_preferences(pref),
    }


# ── Daily briefing ───────────────────────────────────────────────────────────

@router.post("/briefing")
def get_daily_briefing(
    req: Optional[DailyBriefingRequest] = None,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    date = None
    if req is not None and req.date:
        try:
            date = datetime.strptime(req.date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    briefing = engine.get_daily_briefing(user.id, date)
    return {"briefing": briefing, "generated_at": _iso(utcnow())}


# ── Voice preferences ────────────────────────────────────────────────────────

@router.post("/voice/settings")
def set_voice_settings(
    req: VoiceSettingsRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    pref = engine.update_preferences(db, user.id, {"voice_reminders": req.voice_enabled})
    db.commit()
    db.refresh(pref)
    return {
        "voice_enabled": bool(pref.voice_reminders),
        "message": "Voice reminders enabled" if pref.voice_reminders else "Voice reminders disabled",
    }


@router.get("/voice/status")
def get_voice_status(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    pref = engine.get_preferences(db, user.id)
    db.commit()
    return {"voice_enabled": bool(pref.voice_reminders)}


@router.post("/voice/announce")
def announce_text(
    message: str,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    assistant = get_personal_assistant(user.id)
    text_bytes = assistant.generate_voice_announcement(message)
    return {
        "message": message,
        "speak_text": message,
        "audio_bytes": len(text_bytes),
        "mode": "android_local_tts",
        "voice_enabled": assistant.is_voice_enabled(),
    }


# ── Notifications summary / status ───────────────────────────────────────────

@router.get("/notifications/summary")
def get_notification_summary(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    active = engine.list_reminders(
        db, user.id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=500
    )
    now = utcnow()
    total_tasks = db.query(Task).filter(Task.user_id == user.id).count()
    completed_tasks = db.query(Task).filter(Task.user_id == user.id, Task.completed == True).count()  # noqa: E712
    pending_tasks = total_tasks - completed_tasks
    overdue_tasks = (
        db.query(Task)
        .filter(
            Task.user_id == user.id,
            Task.completed == False,  # noqa: E712
            Task.due_date.isnot(None),
            Task.due_date < now,
        )
        .count()
    )
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_of_day = start_of_day + timedelta(days=1)
    due_today_tasks = (
        db.query(Task)
        .filter(
            Task.user_id == user.id,
            Task.completed == False,  # noqa: E712
            Task.due_date >= start_of_day,
            Task.due_date < end_of_day,
        )
        .count()
    )
    pref = engine.get_preferences(db, user.id)
    db.commit()
    upcoming = [r for r in active if to_utc(r.trigger_time) >= now]
    overdue = [r for r in active if to_utc(r.trigger_time) < now]
    return {
        "pending_reminders": len(active),
        "upcoming_reminders": len(upcoming),
        "overdue_reminders": len(overdue),
        "next_reminder": _iso(min((r.trigger_time for r in upcoming), default=None)),
        "total_tasks": total_tasks,
        "completed_tasks": completed_tasks,
        "pending_tasks": pending_tasks,
        "overdue_tasks": overdue_tasks,
        "due_today": due_today_tasks,
        "notifications_enabled": bool(user.notifications_enabled) and bool(pref.task_notifications),
        "last_sync_at": _iso(pref.last_sync_at),
    }


@router.get("/status")
def get_assistant_status(
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    engine = get_reminder_engine()
    pref = engine.get_preferences(db, user.id)
    active = engine.list_reminders(
        db, user.id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=500
    )
    db.commit()
    return {
        "assistant_active": bool(pref.master_enabled),
        "voice_enabled": bool(pref.voice_reminders),
        "pending_reminders": len(active),
        "last_sync_at": _iso(pref.last_sync_at),
        "checked_at": _iso(utcnow()),
    }


# ── Devices ──────────────────────────────────────────────────────────────────

@router.post("/devices/register", status_code=status.HTTP_201_CREATED)
def register_device(
    req: RegisterDeviceRequest,
    user: User = Depends(get_current_user_strict),
    db: Session = Depends(get_db),
):
    assistant = get_personal_assistant(user.id)
    if not assistant.register_device(req.device_id, req.platform, req.push_token):
        raise HTTPException(status_code=500, detail="Failed to register device")
    return {"device_id": req.device_id, "registered": True}


@router.post("/devices/unregister")
def unregister_device(
    req: UnregisterDeviceRequest,
    user: User = Depends(get_current_user_strict),
):
    assistant = get_personal_assistant(user.id)
    if not assistant.unregister_device(req.device_id):
        raise HTTPException(status_code=404, detail="Device not found")
    return {"device_id": req.device_id, "unregistered": True}


@router.post("/devices/check")
def check_device(
    req: CheckDeviceRequest,
    user: User = Depends(get_current_user_strict),
):
    assistant = get_personal_assistant(user.id)
    return {"device_connection": assistant.check_device_connection(req.device_id)}


# ── Misc compatibility endpoint ──────────────────────────────────────────────

@router.post("/message")
def assistant_message(
    message: str,
    user: User = Depends(get_current_user_strict),
):
    assistant = get_personal_assistant(user.id)
    return assistant.process_message(message)
