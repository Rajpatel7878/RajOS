"""Per-day, per-region phone-number usage for login quotas."""

from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint

from app.database.connection import Base


class PhoneRegionUsage(Base):
    __tablename__ = "phone_region_usage"
    __table_args__ = (
        UniqueConstraint("region", "phone_number", "day", name="uq_region_phone_day"),
    )

    id = Column(Integer, primary_key=True)
    region = Column(String, index=True, nullable=False)
    phone_number = Column(String, nullable=False)
    day = Column(String(10), index=True, nullable=False)  # UTC date: YYYY-MM-DD
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
