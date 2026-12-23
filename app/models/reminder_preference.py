"""Per-user Jarvis reminder preferences (persistent)."""

from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, func
from sqlalchemy.orm import relationship

from app.database.connection import Base


class ReminderPreference(Base):
    __tablename__ = "reminder_preferences"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )

    # Master switch and feature switches
    master_enabled = Column(Boolean, nullable=False, default=True)
    task_notifications = Column(Boolean, nullable=False, default=True)
    voice_reminders = Column(Boolean, nullable=False, default=True)
    daily_briefing = Column(Boolean, nullable=False, default=True)
    overdue_reminders = Column(Boolean, nullable=False, default=True)
    upcoming_alerts = Column(Boolean, nullable=False, default=True)
    recurring_reminders = Column(Boolean, nullable=False, default=True)

    # "HH:MM" local times in the user's timezone
    morning_briefing_time = Column(String, nullable=False, default="09:00")
    evening_summary_time = Column(String, nullable=False, default="18:00")

    # Reminder rules
    lead_time_minutes = Column(Integer, nullable=False, default=30)
    quiet_hours_start = Column(String, nullable=True, default="22:00")
    quiet_hours_end = Column(String, nullable=True, default="06:00")
    max_attempts = Column(Integer, nullable=False, default=3)
    repeat_interval_minutes = Column(Integer, nullable=False, default=10)

    # IANA timezone name, e.g. "Asia/Kolkata", "UTC"
    timezone = Column(String, nullable=False, default="UTC")

    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    user = relationship("User", back_populates="reminder_preference")

    def __repr__(self):
        return f"<ReminderPreference user={self.user_id} master={self.master_enabled}>"
