from sqlalchemy import (
    Column,
    Integer,
    String,
    Boolean,
    DateTime,
    ForeignKey,
    Enum as SQLEnum,
    func,
    Index,
)
from sqlalchemy.orm import relationship
from datetime import datetime, timezone
import enum

from app.database.connection import Base


class ReminderFrequency(enum.Enum):
    ONCE = "once"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"
    CUSTOM = "custom"


class ReminderStatus(enum.Enum):
    SCHEDULED = "scheduled"
    SENT = "sent"
    DELIVERED = "delivered"
    ACKNOWLEDGED = "acknowledged"
    DISMISSED = "dismissed"
    CANCELLED = "cancelled"
    FAILED = "failed"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Reminder(Base):
    __tablename__ = "reminders"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    task_id = Column(
        Integer,
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    # Recurrence type. The column is named `kind` for backward compatibility
    # with existing rows; `frequency` is an alias property (see below).
    kind = Column(
        SQLEnum(ReminderFrequency),
        nullable=False,
        default=ReminderFrequency.ONCE,
    )

    # Schedule timing (stored as UTC)
    trigger_time = Column(
        DateTime(timezone=True),
        nullable=False,
    )

    # For recurring reminders
    interval_count = Column(Integer, default=1, nullable=False)
    interval_unit = Column(
        SQLEnum(ReminderFrequency),
        nullable=True,
    )

    # Reminder content
    message = Column(String, nullable=False)

    # Delivery tracking
    status = Column(
        SQLEnum(ReminderStatus),
        default=ReminderStatus.SCHEDULED,
        nullable=False,
    )

    delivery_attempts = Column(Integer, default=0, nullable=False)

    last_delivered_at = Column(DateTime(timezone=True), nullable=True)

    acknowledged_at = Column(DateTime(timezone=True), nullable=True)

    dismissed_at = Column(DateTime(timezone=True), nullable=True)

    # Quiet hours: hour of day (0-23). Per-reminder override of user settings.
    quiet_hours_start = Column(Integer, nullable=True, default=None)
    quiet_hours_end = Column(Integer, nullable=True, default=None)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    # Relationships
    user = relationship("User", back_populates="reminders")
    task = relationship("Task", back_populates="reminders")

    __table_args__ = (
        Index("ix_reminders_status_trigger", "status", "trigger_time"),
    )

    @property
    def frequency(self) -> ReminderFrequency:
        """Backward-compatible alias for the `kind` column."""
        return self.kind

    @frequency.setter
    def frequency(self, value: ReminderFrequency) -> None:
        self.kind = value

    def __repr__(self):
        return f"<Reminder {self.id}: '{str(self.message)[:30]}...' for user {self.user_id}>"

    def is_overdue(self) -> bool:
        trigger = self.trigger_time
        if trigger is None:
            return False
        if trigger.tzinfo is None:
            trigger = trigger.replace(tzinfo=timezone.utc)
        return _utcnow() > trigger

    def should_send(self) -> bool:
        if self.status in (
            ReminderStatus.ACKNOWLEDGED,
            ReminderStatus.DISMISSED,
            ReminderStatus.CANCELLED,
            ReminderStatus.FAILED,
        ):
            return False
        if self.status == ReminderStatus.DELIVERED and self.delivery_attempts >= 1:
            return False
        return True

    def mark_sent(self):
        self.status = ReminderStatus.SENT
        self.delivery_attempts = (self.delivery_attempts or 0) + 1
        self.last_delivered_at = _utcnow()

    def mark_acknowledged(self):
        self.status = ReminderStatus.ACKNOWLEDGED
        self.acknowledged_at = _utcnow()

    def mark_dismissed(self):
        self.status = ReminderStatus.DISMISSED
        self.dismissed_at = _utcnow()

    def mark_delivered(self):
        self.status = ReminderStatus.DELIVERED
        self.delivery_attempts = (self.delivery_attempts or 0) + 1
        self.last_delivered_at = _utcnow()
