"""RajOS Personal Assistant (Jarvis) — central service.

Integrates the existing agents (Atlas, Sage, Nova, Echo, Pulse), the reminder
engine and persistent reminder preferences. Voice reminders are spoken locally
by the Android app with TextToSpeech. No SMS or paid calling provider is used.
"""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.agents.agent_router import get_agent_instance
from app.agents.enhanced_agent_router import EnhancedAgentRouter
from app.database.connection import SessionLocal
from app.models.reminder import ReminderFrequency, ReminderStatus
from app.models.reminder_preference import ReminderPreference
from app.models.task import Task
from app.services.context_builder import ContextBuilder
from app.services.reminder_engine import (
    get_reminder_engine,
    to_utc,
    utcnow,
)
from app.services.reminder_writer import reminder_writer

logger = logging.getLogger(__name__)


class PersonalAssistant:
    """Jarvis-style assistant for one user."""

    def __init__(self, user_id: int):
        self.user_id = user_id
        self.reminder_engine = get_reminder_engine()
        self._voice_enabled: Optional[bool] = None

    # ── message pipeline ─────────────────────────────────────────────────────

    def _build_context(self) -> Dict[str, Any]:
        db = SessionLocal()
        try:
            try:
                return ContextBuilder().build(db, self.user_id)
            except Exception as exc:
                logger.warning("Context builder failed, using minimal context: %s", exc)
                return {"user_id": self.user_id, "profile": {}, "preferences": {}, "memory": []}
        finally:
            db.close()

    def process_message(
        self, message: str, context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        try:
            ctx = context if isinstance(context, dict) else self._build_context()

            # Route with the existing router's real signature: route(message, requested_agent).
            agent_id = EnhancedAgentRouter.route(message, None)
            agent = get_agent_instance(agent_id)
            agent_result = agent.run(message, ctx)
            if not isinstance(agent_result, dict):
                agent_result = {"response": str(agent_result), "agent_id": agent_id}

            response = self._handle_assistant_action(message, agent_result, ctx)
            return {
                "response": response,
                "user_id": self.user_id,
                "actions": agent_result.get("actions", []),
                "agent_id": agent_result.get("agent_id") or agent_id,
            }
        except Exception as exc:
            logger.error("Error processing message: %s", exc, exc_info=True)
            return {
                "response": "I'm having trouble processing your request. Please try again.",
                "user_id": self.user_id,
                "actions": [],
                "agent_id": "atlas",
                "error": str(exc),
            }

    def _handle_assistant_action(
        self,
        message: str,
        agent_result: Dict[str, Any],
        context: Dict[str, Any],
    ) -> str:
        lowered = message.lower()
        intent = agent_result.get("intent", "")
        if any(word in lowered for word in ("remind", "reminder", "alert")):
            return self._handle_reminder_intent(message, intent, context)
        if any(word in lowered for word in ("briefing", "daily summary")):
            return self._format_briefing(self._generate_briefing(context))
        if any(word in lowered for word in ("task", "todo", "to-do")):
            return self._handle_task_intent(message, context)
        return agent_result.get(
            "response", "I'm here to help. What would you like to do?"
        )

    def _handle_task_intent(self, message: str, context: Dict[str, Any]) -> str:
        db = SessionLocal()
        try:
            tasks = (
                db.query(Task)
                .filter(Task.user_id == self.user_id)
                .order_by(Task.due_date.asc().nullslast(), Task.id.desc())
                .limit(20)
                .all()
            )
            if not tasks:
                return "You have no tasks yet."
            lines = [f"You have {len(tasks)} task(s):"]
            for task in tasks:
                status = "done" if task.completed else "open"
                due = f" (due {task.due_date})" if task.due_date else ""
                lines.append(f"  - [{status}] {task.title}{due}")
            return "\n".join(lines)
        except Exception as exc:
            logger.error("Error handling task intent: %s", exc, exc_info=True)
            return "I encountered an error while managing your tasks. Please try again."
        finally:
            db.close()

    # ── reminders ────────────────────────────────────────────────────────────

    def _handle_reminder_intent(
        self, message: str, intent: str, context: Dict[str, Any]
    ) -> str:
        lowered = message.lower()
        db = SessionLocal()
        try:
            if "snooze" in lowered:
                reminders = self.reminder_engine.list_reminders(
                    db, self.user_id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=10
                )
                if not reminders:
                    return "No active reminders to snooze"
                success = self.reminder_engine.snooze_reminder(
                    reminders[0].id, 15, user_id=self.user_id, db=db
                )
                db.commit()
                return "I've snoozed your reminder for 15 minutes" if success else "Could not snooze the reminder"

            if "acknowledge" in lowered or lowered.strip() == "done":
                reminders = self.reminder_engine.list_reminders(
                    db, self.user_id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=10
                )
                if not reminders:
                    return "No active reminders to acknowledge"
                success = self.reminder_engine.acknowledge_reminder(
                    reminders[0].id, user_id=self.user_id, db=db
                )
                db.commit()
                return "I've acknowledged your reminder" if success else "Could not acknowledge the reminder"

            if "dismiss" in lowered:
                reminders = self.reminder_engine.list_reminders(
                    db, self.user_id, status=[ReminderStatus.SENT, ReminderStatus.SCHEDULED], limit=10
                )
                if not reminders:
                    return "No active reminders to dismiss"
                success = self.reminder_engine.dismiss_reminder(
                    reminders[0].id, user_id=self.user_id, db=db
                )
                db.commit()
                return "I've dismissed your reminder" if success else "Could not dismiss the reminder"

            if "remind me" in lowered:
                parsed = self._parse_reminder_request(db, message)
                if parsed is not None:
                    reminder = self.reminder_engine.create_reminder(
                        db,
                        user_id=self.user_id,
                        message=parsed["message"],
                        trigger_time=parsed["trigger_time"],
                        task_id=parsed.get("task_id"),
                        kind=parsed.get("kind", ReminderFrequency.ONCE),
                    )
                    db.commit()
                    return (
                        f"Reminder set for {to_utc(reminder.trigger_time).strftime('%d %b %Y %H:%M UTC')}: "
                        f"{reminder.message}"
                    )
                return "I could not understand when to remind you. Try 'remind me in 2 hours to ...' or 'remind me at 17:00 to ...'."

            return "I can help you set reminders, give you a daily briefing, or manage your tasks. What would you like?"
        except Exception as exc:
            db.rollback()
            logger.error("Error handling reminder intent: %s", exc, exc_info=True)
            return "I encountered an error while processing your reminder request. Please try again."
        finally:
            db.close()

    def _extract_task_id(self, text: str) -> Optional[int]:
        match = re.search(r"task\s*#?(\d+)", text, re.IGNORECASE)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                return None
        return None

    def _parse_reminder_request(self, db, message: str) -> Optional[Dict[str, Any]]:
        """Parse 'remind me ...' text into a reminder request for this user."""
        lowered = message.lower()
        parts = re.split(r"remind me", lowered, maxsplit=1)
        remainder = parts[1].strip() if len(parts) > 1 else lowered
        now = utcnow()
        trigger: Optional[datetime] = None
        kind = ReminderFrequency.ONCE

        if re.search(r"\bdaily\b|\bevery day\b", remainder):
            kind = ReminderFrequency.DAILY
        elif re.search(r"\bweekly\b|\bevery week\b", remainder):
            kind = ReminderFrequency.WEEKLY
        elif re.search(r"\bmonthly\b|\bevery month\b", remainder):
            kind = ReminderFrequency.MONTHLY

        rel = re.search(r"\bin\s+(\d+)\s*(minute|min|hour|day|week)s?\b", remainder)
        if rel:
            count = max(1, int(rel.group(1)))
            unit = rel.group(2)
            delta = {
                "minute": timedelta(minutes=count),
                "min": timedelta(minutes=count),
                "hour": timedelta(hours=count),
                "day": timedelta(days=count),
                "week": timedelta(weeks=count),
            }[unit]
            trigger = now + delta

        if trigger is None:
            abs_time = re.search(r"\bat\s+(\d{1,2}):?(\d{2})?\s*(am|pm)?", remainder)
            if abs_time:
                hour = int(abs_time.group(1))
                minute = int(abs_time.group(2) or 0)
                ampm = (abs_time.group(3) or "").lower()
                if ampm == "pm" and hour != 12:
                    hour += 12
                if ampm == "am" and hour == 12:
                    hour = 0
                if 0 <= hour <= 23 and 0 <= minute <= 59:
                    trigger = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    if trigger <= now:
                        trigger += timedelta(days=1)

        task_id = self._extract_task_id(remainder)
        task = None
        if task_id is not None:
            task = db.query(Task).filter(Task.id == task_id, Task.user_id == self.user_id).first()
            if task is None:
                task_id = None

        if trigger is None and task is not None and task.due_date is not None:
            trigger = to_utc(task.due_date)
        if trigger is None:
            return None

        # Extract the "to <action>" part as fallback wording.
        action_match = re.search(r"to\s+(.+)$", remainder)
        action_text = action_match.group(1).strip() if action_match else remainder
        title = task.title if task is not None else action_text or "your reminder"
        wording = reminder_writer.generate(
            title, trigger, kind=kind.value, allow_llm=True
        )
        return {
            "trigger_time": trigger,
            "message": wording["message"],
            "task_id": task_id,
            "kind": kind,
        }

    def generate_reminder_wording(
        self, task_id: int, allow_llm: bool = True, db=None
    ) -> Optional[Dict[str, Any]]:
        """Generate natural reminder wording for one of the user's tasks."""
        own_session = db is None
        session = db or SessionLocal()
        try:
            task = (
                session.query(Task)
                .filter(Task.id == task_id, Task.user_id == self.user_id)
                .first()
            )
            if task is None:
                return None
            prefs = self.reminder_engine.get_preferences(session, self.user_id)
            due = to_utc(task.due_date)
            return reminder_writer.generate(
                task.title,
                due,
                kind="once",
                overdue=bool(due and due < utcnow()),
                minutes_before=prefs.lead_time_minutes if due and due > utcnow() else None,
                allow_llm=allow_llm,
            )
        finally:
            if own_session:
                session.close()

    # ── briefing ─────────────────────────────────────────────────────────────

    def _generate_briefing(self, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        briefing = self.reminder_engine.get_daily_briefing(self.user_id)
        return self._format_briefing(briefing)

    def _format_briefing(self, briefing: Any) -> Any:
        # The API returns the structured dict; conversational callers get text.
        return briefing

    # ── voice preferences (persisted) ────────────────────────────────────────

    def set_voice_enabled(self, enabled: bool):
        db = SessionLocal()
        try:
            pref = self.reminder_engine.get_preferences(db, self.user_id)
            pref.voice_reminders = bool(enabled)
            db.commit()
            self._voice_enabled = bool(enabled)
            logger.info("Voice reminders %s for user %s", "enabled" if enabled else "disabled", self.user_id)
        finally:
            db.close()

    def is_voice_enabled(self) -> bool:
        db = SessionLocal()
        try:
            pref = self.reminder_engine.get_preferences(db, self.user_id)
            db.commit()
            value = bool(pref.voice_reminders)
            self._voice_enabled = value
            return value
        finally:
            db.close()

    def generate_voice_announcement(self, text: str) -> bytes:
        """Return the text that the Android TextToSpeech engine will speak.

        No remote TTS service is used; the phone speaks this text locally.
        """
        return (text or "").encode("utf-8")

    # ── device registration (FCM / push) ─────────────────────────────────────

    def check_device_connection(self, device_id: str) -> Dict[str, Any]:
        db = SessionLocal()
        try:
            from app.models.push_subscription import PushSubscription

            subscription = (
                db.query(PushSubscription)
                .filter(
                    PushSubscription.user_id == self.user_id,
                    PushSubscription.device_id == device_id,
                )
                .first()
            )
            if subscription:
                return {
                    "connected": True,
                    "device_id": device_id,
                    "last_seen": subscription.last_seen.isoformat() if subscription.last_seen else None,
                    "platform": subscription.platform,
                }
            return {"connected": False, "device_id": device_id}
        except Exception as exc:
            logger.error("Error checking device connection: %s", exc)
            return {"connected": False, "device_id": device_id}
        finally:
            db.close()

    def register_device(self, device_id: str, platform: str, push_token: str) -> bool:
        db = SessionLocal()
        try:
            from app.models.push_subscription import PushSubscription

            existing = (
                db.query(PushSubscription)
                .filter(
                    PushSubscription.user_id == self.user_id,
                    PushSubscription.device_id == device_id,
                )
                .first()
            )
            if existing:
                existing.push_token = push_token
                existing.last_seen = utcnow()
                existing.platform = platform
            else:
                subscription = PushSubscription(
                    user_id=self.user_id,
                    device_id=device_id,
                    push_token=push_token,
                    platform=platform,
                    endpoint=f"device:{device_id}",
                    p256dh="n/a",
                    auth="n/a",
                    device_label=platform,
                    last_seen=utcnow(),
                )
                db.add(subscription)
            db.commit()
            return True
        except Exception as exc:
            db.rollback()
            logger.error("Error registering device: %s", exc, exc_info=True)
            return False
        finally:
            db.close()

    def unregister_device(self, device_id: str) -> bool:
        db = SessionLocal()
        try:
            from app.models.push_subscription import PushSubscription

            subscription = (
                db.query(PushSubscription)
                .filter(
                    PushSubscription.user_id == self.user_id,
                    PushSubscription.device_id == device_id,
                )
                .first()
            )
            if subscription:
                db.delete(subscription)
                db.commit()
                return True
            return False
        except Exception as exc:
            db.rollback()
            logger.error("Error unregistering device: %s", exc, exc_info=True)
            return False
        finally:
            db.close()


_personal_assistants: Dict[int, PersonalAssistant] = {}


def get_personal_assistant(user_id: int) -> PersonalAssistant:
    global _personal_assistants
    if user_id not in _personal_assistants:
        _personal_assistants[user_id] = PersonalAssistant(user_id)
    return _personal_assistants[user_id]
