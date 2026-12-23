"""Add reminders and reminder preferences tables.

Revision ID: b7e4c2a91f30
Revises: c4e8a1f6b2d7
Create Date: 2026-12-23 00:00:00.000000

This migration is safe for existing databases: each table and index is only
created when it does not exist, so an already-present `reminders` table and
its rows are left untouched.
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "b7e4c2a91f30"
down_revision = "c4e8a1f6b2d7"
branch_labels = None
depends_on = None

FREQ_VALUES = ("ONCE", "DAILY", "WEEKLY", "MONTHLY", "YEARLY", "CUSTOM")
STATUS_VALUES = (
    "SCHEDULED",
    "SENT",
    "DELIVERED",
    "ACKNOWLEDGED",
    "DISMISSED",
    "CANCELLED",
    "FAILED",
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_index(table: str, index_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()

    if not _has_table("reminders"):
        op.create_table(
            "reminders",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("task_id", sa.Integer(), nullable=True),
            sa.Column(
                "kind",
                sa.Enum(*FREQ_VALUES, name="reminderfrequency"),
                nullable=False,
            ),
            sa.Column("trigger_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column("interval_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column(
                "interval_unit",
                sa.Enum(*FREQ_VALUES, name="reminderfrequency"),
                nullable=True,
            ),
            sa.Column("message", sa.String(), nullable=False),
            sa.Column(
                "status",
                sa.Enum(*STATUS_VALUES, name="reminderstatus"),
                nullable=False,
            ),
            sa.Column("delivery_attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_delivered_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("quiet_hours_start", sa.Integer(), nullable=True),
            sa.Column("quiet_hours_end", sa.Integer(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=True,
            ),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )

    for idx_name, cols in (
        ("ix_reminders_user_id", ["user_id"]),
        ("ix_reminders_task_id", ["task_id"]),
        ("ix_reminders_status_trigger", ["status", "trigger_time"]),
    ):
        if _has_table("reminders") and not _has_index("reminders", idx_name):
            op.create_index(idx_name, "reminders", cols, unique=False)

    if not _has_table("reminder_preferences"):
        op.create_table(
            "reminder_preferences",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("master_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("task_notifications", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("voice_reminders", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("daily_briefing", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("overdue_reminders", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("upcoming_alerts", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("recurring_reminders", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("morning_briefing_time", sa.String(), nullable=False, server_default="09:00"),
            sa.Column("evening_summary_time", sa.String(), nullable=False, server_default="18:00"),
            sa.Column("lead_time_minutes", sa.Integer(), nullable=False, server_default="30"),
            sa.Column("quiet_hours_start", sa.String(), nullable=True, server_default="22:00"),
            sa.Column("quiet_hours_end", sa.String(), nullable=True, server_default="06:00"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
            sa.Column("repeat_interval_minutes", sa.Integer(), nullable=False, server_default="10"),
            sa.Column("timezone", sa.String(), nullable=False, server_default="UTC"),
            sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=True,
            ),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("user_id", name="uq_reminder_preferences_user_id"),
        )
        op.create_index(
            "ix_reminder_preferences_user_id",
            "reminder_preferences",
            ["user_id"],
            unique=True,
        )

    bind.execute(sa.text("SELECT 1"))


def downgrade() -> None:
    # Make sure push_subscriptions carries the device/FCM columns used by the
    # reminder sync and device registration code. Existing rows are preserved.
    if _has_table("push_subscriptions"):
        existing_cols = {
            col["name"] for col in sa.inspect(op.get_bind()).get_columns("push_subscriptions")
        }
        for col_name, col_type in (
            ("device_id", sa.String()),
            ("platform", sa.String()),
            ("push_token", sa.Text()),
            ("last_seen", sa.DateTime()),
        ):
            if col_name not in existing_cols:
                op.add_column("push_subscriptions", sa.Column(col_name, col_type, nullable=True))

    if _has_table("reminder_preferences"):
        op.drop_index("ix_reminder_preferences_user_id", table_name="reminder_preferences")
        op.drop_table("reminder_preferences")

    if _has_table("reminders"):
        for idx_name in (
            "ix_reminders_status_trigger",
            "ix_reminders_task_id",
            "ix_reminders_user_id",
        ):
            if _has_index("reminders", idx_name):
                op.drop_index(idx_name, table_name="reminders")
        op.drop_table("reminders")
