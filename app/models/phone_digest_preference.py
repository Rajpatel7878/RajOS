from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Integer, String

from app.database.connection import Base


class PhoneDigestPreference(Base):
    """Per-user delivery settings for the daily task digest.

    `channel` is one of `sms`, `call` or `both`. A missing row means the user
    never changed the defaults, so the server-wide PHONE_DAILY_DIGEST_* values
    apply.
    """

    __tablename__ = "phone_digest_preferences"

    id = Column(Integer, primary_key=True)

    user_id = Column(Integer, unique=True, nullable=False, index=True)

    enabled = Column(Boolean, nullable=False, default=True)

    channel = Column(String, nullable=False, default="both")

    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
