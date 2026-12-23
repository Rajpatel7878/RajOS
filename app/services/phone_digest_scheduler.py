"""Daily scheduler that offers each user's tasks to the Android local channel.

Runs inside the FastAPI process as a daemon thread. Configuration:

    PHONE_DAILY_DIGEST_ENABLED=true   # turn the daily job on/off
    PHONE_DAILY_DIGEST_HOUR=9         # UTC hour at which to deliver
    PHONE_DAILY_DIGEST_CHANNELS=both  # notifications | voice | both

Only users with a phone number and notifications enabled are included, and each
user's saved preference (settings → Daily Task Delivery) can switch delivery off
or choose the channel.
"""

import logging
import threading
from datetime import datetime, timezone

from app.database.connection import SessionLocal
from app.models.user import User
from app.routes.phone_auth import (
    default_digest_channel,
    default_digest_hour,
    digest_enabled_globally,
    run_daily_task_delivery,
)

logger = logging.getLogger(__name__)


class PhoneDigestScheduler:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_run_day: str | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="phone-digest-scheduler", daemon=True
        )
        self._thread.start()
        logger.info(
            "Phone digest scheduler started (enabled=%s, hour=%02d UTC, channels=%s).",
            digest_enabled_globally(),
            default_digest_hour(),
            default_digest_channel(),
        )

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001 - scheduler must never die
                logger.error("Phone digest scheduler error: %s", exc)
            self._stop.wait(60)

    def _tick(self) -> None:
        if not digest_enabled_globally():
            return
        now = datetime.now(timezone.utc)
        day = now.strftime("%Y-%m-%d")
        if now.hour != default_digest_hour() or self._last_run_day == day:
            return
        self._last_run_day = day
        self._deliver_all(day)

    def _deliver_all(self, day: str) -> None:
        db = SessionLocal()
        try:
            users = (
                db.query(User)
                .filter(User.phone_number != None, User.notifications_enabled == True)  # noqa: E711,E712
                .all()
            )
            logger.info("Delivering daily task digest to %d user(s) for %s.", len(users), day)
            for user in users:
                try:
                    result = run_daily_task_delivery(
                        db, user, respect_preferences=True
                    )
                    logger.info(
                        "Daily digest for user %s (%s): %s",
                        user.id,
                        user.phone_number,
                        result.get("status"),
                    )
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    logger.warning("Daily digest failed for user %s: %s", user.id, exc)
        finally:
            db.close()


daily_digest_scheduler = PhoneDigestScheduler()
