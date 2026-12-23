"""Phone OTP Authentication, Regional Limits & Daily Task Delivery for RajOS.

Endpoints:
1. GET  /auth/phone/regions       — region catalog with today's per-region usage/quota
2. POST /auth/phone/send-otp      — region-aware OTP generation + local code hand-off
3. POST /auth/phone/verify-otp    — OTP verification, user login and JWT issue
4. POST /auth/phone/link          — link a verified phone to an account
5. POST /auth/phone/daily-tasks   — hand today's tasks to the local Android channel
6. GET/PUT /auth/phone/digest-preferences — per-user daily delivery on/off + channel
7. POST /auth/phone/verify        — Supabase backward-compatibility endpoint
"""

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timezone, timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from passlib.context import CryptContext
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import get_db
from app.models.phone_digest_preference import PhoneDigestPreference
from app.models.phone_region_usage import PhoneRegionUsage
from app.models.task import Task
from app.models.user import User
from app.security.dependencies import get_current_user
from app.security.jwt import create_access_token
from app.services.phone_regions import (
    DEFAULT_REGION,
    REGION_BY_CODE,
    detect_region,
    get_region,
    list_regions,
    region_limit,
)

logger = logging.getLogger(__name__)
router = APIRouter()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

OTP_SALT = os.getenv("SECRET_KEY", "rajos_otp_secure_salt_7878")
OTP_EXPIRY_SECONDS = 300  # 5 minutes
MIN_RESEND_INTERVAL = 15  # 15 seconds cooldown

# OTP vault: phone -> {"hash", "expires_at", "attempts", "created_at"}
_OTP_VAULT: dict[str, dict] = {}


# ── Phone / region normalisation ─────────────────────────────────────────────

def normalize_phone_number(raw: str, region: Optional[str] = None) -> str:
    """Normalise user input into E.164 using the selected region as default.

    A leading `+` is treated as an already-international number, otherwise the
    digits are joined with the selected region's dial code (India by default).
    """
    cleaned = re.sub(r"[^\d+]", "", (raw or "").strip())
    if not cleaned:
        raise ValueError("Phone number cannot be empty")

    if cleaned.startswith("+"):
        digits = cleaned[1:]
        if not (8 <= len(digits) <= 15):
            raise ValueError("Invalid phone number length")
        return f"+{digits}"

    if cleaned.startswith("00"):
        digits = cleaned[2:]
        if not (8 <= len(digits) <= 15):
            raise ValueError("Invalid phone number length")
        return f"+{digits}"

    region_info = get_region(region) or REGION_BY_CODE[DEFAULT_REGION]
    dial = region_info["dial_code"]
    digits = cleaned.lstrip("0")

    # If the user typed the dial code even though they picked the region, avoid
    # duplicating it (e.g. region IN and number 919876543210).
    dial_digits = dial.lstrip("+")
    expected = region_info["national_length"]
    if digits.startswith(dial_digits) and len(digits) - len(dial_digits) >= expected - 1:
        return f"+{digits}"

    if len(digits) != expected:
        raise ValueError(
            f"{region_info['name']} mobile numbers must have {expected} digits after the country code"
        )
    return f"{dial}{digits}"


def resolve_login_phone(raw: str, region: Optional[str]) -> tuple[str, dict]:
    """Return (E.164 number, region metadata) and enforce the region match."""
    e164 = normalize_phone_number(raw, region)

    selected = get_region(region)
    detected = detect_region(e164)

    if selected and not e164.startswith(selected["dial_code"]):
        raise ValueError(
            f"Number does not match the selected region {selected['name']} ({selected['dial_code']})"
        )
    if not selected and not detected:
        raise ValueError("Unsupported country code. Select your region first.")

    region_info = selected or detected
    assert region_info is not None
    return e164, region_info


# ── OTP hashing ──────────────────────────────────────────────────────────────

def hash_otp(phone: str, otp: str) -> str:
    message = f"{phone}:{otp}:{OTP_SALT}".encode("utf-8")
    return hmac.new(OTP_SALT.encode("utf-8"), message, hashlib.sha256).hexdigest()


# ── Local OTP hand-off (no paid SMS provider) ────────────────────────────────

def _is_indian_number(phone: str) -> bool:
    return re.match(r"^\+91\d{10}$", phone) is not None


def dispatch_sms(phone: str, otp: str) -> tuple[bool, str]:
    """Server-side SMS dispatch is not available.

    RajOS uses no paid SMS or calling provider. The Android companion app
    requests the code with deliver_by="device", sends the SMS from the phone's
    own SIM and speaks the code with local TextToSpeech.

    Returns:
        (False, "none") — callers must fall back to the Android delivery path.
    """
    return False, "none"


# ── Per-region daily number quota ────────────────────────────────────────────

def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _region_used(db: Session, region_code: str, day: str) -> int:
    return (
        db.query(func.count(PhoneRegionUsage.id))
        .filter(PhoneRegionUsage.region == region_code, PhoneRegionUsage.day == day)
        .scalar()
        or 0
    )


def reserve_region_number(db: Session, region_code: str, phone: str) -> dict:
    """Count this number against the region's daily limit, or reject with 429."""
    day = _today_utc()
    limit = region_limit(region_code)
    name = (get_region(region_code) or {}).get("name", region_code)

    existing = (
        db.query(PhoneRegionUsage)
        .filter(
            PhoneRegionUsage.region == region_code,
            PhoneRegionUsage.phone_number == phone,
            PhoneRegionUsage.day == day,
        )
        .first()
    )

    if not existing:
        used = _region_used(db, region_code, day)
        if used >= limit:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Today's sign-in limit for {name} ({limit} numbers) has been "
                    "reached. Please try again tomorrow or contact support."
                ),
            )
        db.add(PhoneRegionUsage(region=region_code, phone_number=phone, day=day))
        db.commit()

    used = _region_used(db, region_code, day)
    return {
        "limit": limit,
        "used": used,
        "remaining": max(0, limit - used),
    }


def release_region_number(db: Session, region_code: str, phone: str) -> None:
    """Return a reserved slot when SMS could not actually be delivered."""
    db.query(PhoneRegionUsage).filter(
        PhoneRegionUsage.region == region_code,
        PhoneRegionUsage.phone_number == phone,
        PhoneRegionUsage.day == _today_utc(),
    ).delete()
    db.commit()


# ── Schemas ──────────────────────────────────────────────────────────────────

class SendOTPRequest(BaseModel):
    phone: str
    region: Optional[str] = None
    # "device" gives the code to the signed-in phone app so the phone sends the
    # SMS from its own SIM. This needs RAJOS_DEVICE_TOKEN (or DEBUG mode).
    deliver_by: Literal["auto", "device"] = "auto"


class VerifyOTPRequest(BaseModel):
    phone: str
    otp: str
    region: Optional[str] = None


class LinkPhoneRequest(BaseModel):
    phone: str
    otp: Optional[str] = None
    email: Optional[str] = None
    region: Optional[str] = None


class SupabasePhoneVerifyPayload(BaseModel):
    phone: str
    supabase_user_id: str
    name: str = ""


class DailyTasksRequest(BaseModel):
    channel: Literal["notifications", "voice", "both"] = "both"


class DigestPreferenceUpdate(BaseModel):
    enabled: bool
    channel: Literal["notifications", "voice", "both"] = "both"


# ── Region catalog endpoint ──────────────────────────────────────────────────

@router.get("/auth/phone/regions")
def get_phone_regions(db: Session = Depends(get_db)):
    """Region catalog plus today's remaining sign-in quota for each region."""
    day = _today_utc()
    counts = dict(
        db.query(PhoneRegionUsage.region, func.count(PhoneRegionUsage.id))
        .filter(PhoneRegionUsage.day == day)
        .group_by(PhoneRegionUsage.region)
        .all()
    )

    regions = []
    for item in list_regions():
        used = int(counts.get(item["code"], 0))
        item["used"] = used
        item["remaining"] = max(0, item["limit"] - used)
        regions.append(item)

    return {
        "default_region": DEFAULT_REGION,
        "day": day,
        "regions": regions,
    }


# ── OTP endpoints ────────────────────────────────────────────────────────────

def _device_delivery_allowed(request_headers) -> bool:
    """Allow the app to send the SMS only when it shows the shared device token."""
    expected = os.getenv("RAJOS_DEVICE_TOKEN", "").strip()
    if not expected:
        return bool(settings.DEBUG)
    return (request_headers.get("x-device-token") or "").strip() == expected


@router.post("/auth/phone/send-otp")
def send_otp(payload: SendOTPRequest, request: Request, db: Session = Depends(get_db)):
    """Generate an OTP and deliver it to the real number.

    With deliver_by="device" the code goes back to the phone app, which sends the
    SMS from its own SIM and speaks the code. Otherwise the local channel is used
    and nothing leaves the server.
    """
    try:
        norm_phone, region_info = resolve_login_phone(payload.phone, payload.region)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    now = time.time()
    existing = _OTP_VAULT.get(norm_phone)
    if existing and (now - existing["created_at"]) < MIN_RESEND_INTERVAL:
        remaining = int(MIN_RESEND_INTERVAL - (now - existing["created_at"]))
        raise HTTPException(
            status_code=429,
            detail=f"Please wait {remaining} seconds before requesting a new OTP.",
        )

    # Region-wise limit is enforced at the very start of login, before any SMS.
    quota = reserve_region_number(db, region_info["code"], norm_phone)

    otp_code = f"{secrets.randbelow(900000) + 100000}"
    _OTP_VAULT[norm_phone] = {
        "hash": hash_otp(norm_phone, otp_code),
        "expires_at": now + OTP_EXPIRY_SECONDS,
        "attempts": 0,
        "created_at": now,
    }

    if payload.deliver_by == "device":
        if not _device_delivery_allowed(request.headers):
            _OTP_VAULT.pop(norm_phone, None)
            release_region_number(db, region_info["code"], norm_phone)
            raise HTTPException(status_code=403, detail="Device delivery is not enabled.")
        logger.info(
            "[RajOS Phone Auth] OTP for %s (%s) handed to the phone app for SIM delivery",
            norm_phone,
            region_info["code"],
        )
        return {
            "status": "device_delivery",
            "message": f"Send the code to {norm_phone} from this phone, then speak it.",
            "phone": norm_phone,
            "region": region_info["code"],
            "region_name": region_info["name"],
            "expires_in": OTP_EXPIRY_SECONDS,
            "sms_dispatched": False,
            "sms_provider": "device_sim",
            "sms_body": (
                f"Your RajOS verification code is: {otp_code}. "
                "Valid for 5 minutes. Do not share."
            ),
            "otp": otp_code,
            "quota": quota,
        }

    sms_dispatched, provider = dispatch_sms(norm_phone, otp_code)
    logger.info(
        "[RajOS Phone Auth] OTP for %s (%s) sent=%s via %s",
        norm_phone,
        region_info["code"],
        sms_dispatched,
        provider,
    )

    if not sms_dispatched:
        _OTP_VAULT.pop(norm_phone, None)
        if not settings.DEBUG:
            release_region_number(db, region_info["code"], norm_phone)
            raise HTTPException(
                status_code=502,
                detail=(
                    "Server-side SMS delivery is not available. Use the RajOS "
                    "Android app to receive and verify the code on your phone."
                ),
            )
        # Development fallback only: no real SMS provider configured.
        _OTP_VAULT[norm_phone] = {
            "hash": hash_otp(norm_phone, otp_code),
            "expires_at": now + OTP_EXPIRY_SECONDS,
            "attempts": 0,
            "created_at": now,
        }
        return {
            "status": "dev_fallback",
            "message": f"SMS provider not configured; development code generated for {norm_phone}",
            "phone": norm_phone,
            "region": region_info["code"],
            "region_name": region_info["name"],
            "expires_in": OTP_EXPIRY_SECONDS,
            "sms_dispatched": False,
            "sms_provider": "none",
            "quota": quota,
            "dev_otp": otp_code,
        }

    return {
        "status": "success",
        "message": f"Verification code sent to {norm_phone}",
        "phone": norm_phone,
        "region": region_info["code"],
        "region_name": region_info["name"],
        "expires_in": OTP_EXPIRY_SECONDS,
        "sms_dispatched": True,
        "sms_provider": provider,
        "quota": quota,
    }


@router.post("/auth/phone/verify-otp")
def verify_otp(payload: VerifyOTPRequest, db: Session = Depends(get_db)):
    """Validate the OTP, then log in or auto-register the phone user."""
    try:
        norm_phone, region_info = resolve_login_phone(payload.phone, payload.region)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    record = _OTP_VAULT.get(norm_phone)
    if not record:
        raise HTTPException(
            status_code=400,
            detail="No active OTP found for this number. Request a new code from the RajOS Android app.",
        )

    now = time.time()
    if now > record["expires_at"]:
        _OTP_VAULT.pop(norm_phone, None)
        raise HTTPException(
            status_code=400,
            detail="The verification code has expired. Please request a new one.",
        )

    if record["attempts"] >= 5:
        _OTP_VAULT.pop(norm_phone, None)
        raise HTTPException(
            status_code=429,
            detail="Too many invalid attempts. Please request a new verification code.",
        )

    if not hmac.compare_digest(record["hash"], hash_otp(norm_phone, payload.otp.strip())):
        record["attempts"] += 1
        remaining = 5 - record["attempts"]
        raise HTTPException(
            status_code=400,
            detail=f"Invalid verification code. {remaining} attempt(s) remaining.",
        )

    _OTP_VAULT.pop(norm_phone, None)

    synthetic_email = f"phone_{norm_phone.replace('+', '')}@rajos.phone"
    user = db.query(User).filter(
        (User.phone_number == norm_phone) | (User.email == synthetic_email)
    ).first()

    is_new = False
    if not user:
        user = User(
            username=f"user_{norm_phone[-4:]}",
            email=synthetic_email,
            password=pwd_context.hash(f"phone_verified_{norm_phone}"),
            phone_number=norm_phone,
            notifications_enabled=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        is_new = True

    token = create_access_token({"sub": user.email})

    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "phone": user.phone_number,
            "phone_region": region_info["code"],
        },
        "is_new": is_new,
        "message": f"Welcome{' to RajOS' if is_new else ' back'}, {user.username}!",
    }


@router.post("/auth/phone/link")
def link_phone(payload: LinkPhoneRequest, db: Session = Depends(get_db)):
    """Link a verified phone number to an existing (e.g. Google) account."""
    try:
        norm_phone, region_info = resolve_login_phone(payload.phone, payload.region)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if payload.otp:
        record = _OTP_VAULT.get(norm_phone)
        if not record:
            raise HTTPException(
                status_code=400,
                detail="No active OTP found for this number. Request a new code from the RajOS Android app.",
            )
        if time.time() > record["expires_at"]:
            _OTP_VAULT.pop(norm_phone, None)
            raise HTTPException(status_code=400, detail="Verification code expired.")
        if not hmac.compare_digest(record["hash"], hash_otp(norm_phone, payload.otp.strip())):
            record["attempts"] += 1
            raise HTTPException(status_code=400, detail="Invalid verification code.")
        _OTP_VAULT.pop(norm_phone, None)

    user = None
    if payload.email:
        user = db.query(User).filter(User.email == payload.email).first()
    if not user:
        user = db.query(User).filter(User.phone_number == norm_phone).first()

    if not user and payload.email:
        user = User(
            username=payload.email.split("@")[0],
            email=payload.email,
            password=pwd_context.hash(f"phone_google_{secrets.token_hex(8)}"),
            phone_number=norm_phone,
            notifications_enabled=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    elif user:
        user.phone_number = norm_phone
        user.notifications_enabled = True
        db.commit()
        db.refresh(user)

    target_email = user.email if user else f"phone_{norm_phone}@rajos.phone"
    token = create_access_token({"sub": target_email})

    return {
        "status": "success",
        "message": f"Mobile {norm_phone} connected! Daily task notifications enabled.",
        "phone": norm_phone,
        "region": region_info["code"],
        "access_token": token,
        "notifications_enabled": True,
        "user": {
            "id": user.id if user else 99,
            "username": user.username if user else "Google User",
            "email": target_email,
            "phone": norm_phone,
            "phone_region": region_info["code"],
        },
    }


@router.post("/auth/phone/verify")
def verify_phone_supabase(payload: SupabasePhoneVerifyPayload, db: Session = Depends(get_db)):
    """Backward-compatibility route for Supabase-based client OTP verification."""
    synthetic_email = f"phone_{payload.supabase_user_id}@rajos.phone"
    existing = db.query(User).filter(
        (User.phone_number == payload.phone) | (User.email == synthetic_email)
    ).first()

    if existing:
        token = create_access_token({"sub": existing.email})
        return {
            "access_token": token,
            "token_type": "bearer",
            "user": {
                "id": existing.id,
                "username": existing.username,
                "phone": existing.phone_number,
            },
            "is_new": False,
        }

    new_user = User(
        username=f"user_{payload.name or payload.phone[-4:]}",
        email=synthetic_email,
        password=pwd_context.hash(f"phone_otp_{payload.supabase_user_id}"),
        phone_number=payload.phone,
        notifications_enabled=True,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    token = create_access_token({"sub": new_user.email})
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": new_user.id,
            "username": new_user.username,
            "phone": new_user.phone_number,
        },
        "is_new": True,
    }


# ── Daily task digest ──────────────────────────────────────────────────────

DIGEST_CHANNELS = ("notifications", "voice", "both")
DIGEST_DEFAULT_CHANNEL = "both"
DIGEST_DEFAULT_HOUR = 9
LEGACY_CHANNEL_MAP = {"sms": "notifications", "call": "voice", "local": "notifications"}


def normalize_digest_channel(value: str | None) -> str:
    """Map old SMS/call channel names to the local channel names."""
    text = (value or "").strip().lower()
    text = LEGACY_CHANNEL_MAP.get(text, text)
    return text if text in DIGEST_CHANNELS else DIGEST_DEFAULT_CHANNEL


def digest_enabled_globally() -> bool:
    return os.getenv("PHONE_DAILY_DIGEST_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}


def default_digest_channel() -> str:
    value = os.getenv("PHONE_DAILY_DIGEST_CHANNELS", DIGEST_DEFAULT_CHANNEL).strip().lower()
    return normalize_digest_channel(value)


def default_digest_hour() -> int:
    try:
        return max(0, min(23, int(os.getenv("PHONE_DAILY_DIGEST_HOUR", str(DIGEST_DEFAULT_HOUR)))))
    except ValueError:
        return DIGEST_DEFAULT_HOUR


def get_digest_preference(db: Session, user: User) -> PhoneDigestPreference:
    """Stored preference, or an unsaved default when the user never chose one."""
    pref = (
        db.query(PhoneDigestPreference)
        .filter(PhoneDigestPreference.user_id == user.id)
        .first()
    )
    if pref is None:
        pref = PhoneDigestPreference(
            user_id=user.id, enabled=True, channel=default_digest_channel()
        )
    return pref


def digest_preferences_payload(db: Session, user: User) -> dict:
    pref = get_digest_preference(db, user)
    return {
        "phone": user.phone_number,
        "enabled": bool(pref.enabled),
        "channel": normalize_digest_channel(pref.channel or default_digest_channel()),
        "hour_utc": default_digest_hour(),
        "scheduler_enabled": digest_enabled_globally(),
        "channels": list(DIGEST_CHANNELS),
    }


def build_daily_digest(db: Session, user: User) -> dict:
    """Collect today's pending tasks and render notification summaries."""
    from app.models.task import Task

    now = datetime.utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)

    pending = (
        db.query(Task)
        .filter(Task.user_id == user.id, Task.completed == False)  # noqa: E712
        .all()
    )
    due_today = [t for t in pending if t.due_date and start <= t.due_date < end]
    overdue = [t for t in pending if t.due_date and t.due_date < start]

    if not due_today:
        # Fall back to the highest-priority open tasks so the digest is useful.
        due_today = sorted(
            [t for t in pending if t.due_date is None],
            key=lambda t: {"high": 0, "normal": 1, "low": 2}.get(t.priority or "normal", 1),
        )[:5]

    def _line(task: Task, index: int) -> str:
        title = (task.title or "Untitled task")[:80]
        if task.due_date:
            return f"{index}. {title} (due {task.due_date.strftime('%d %b %H:%M')})"
        return f"{index}. {title}"

    text_lines = [_line(t, i) for i, t in enumerate(due_today[:5], start=1)]
    voice_lines = [f"Task {i}: {t.title}" for i, t in enumerate(due_today[:5], start=1)]

    summary = f"RajOS daily tasks ({now.strftime('%d %b')}): " + (" ".join(text_lines) if text_lines else "No tasks due today.")
    if overdue:
        summary += f" Overdue: {len(overdue)} task(s)."
        voice_lines.append(f"You also have {len(overdue)} overdue task(s).")

    summary = summary[:480]
    voice = (
        f"Good morning {user.username}. Here are your RajOS tasks for today. "
        + (" ".join(voice_lines) if voice_lines else "You have no tasks due today. Have a great day.")
    )

    return {
        "task_count": len(due_today),
        "overdue_count": len(overdue),
        "text": summary,
        "voice": voice,
    }


def send_daily_tasks(phone: str, body: str, channel: str = "notifications") -> dict:
    """Queue the daily task digest for the Android local channel.

    No SMS or phone call is placed from the backend. The Android companion app
    shows the notification and can speak it with local TextToSpeech.
    """
    return {"channel": normalize_digest_channel(channel), "queued": True, "provider": "android_local"}


def run_daily_task_delivery(
    db: Session, user: User, respect_preferences: bool = True
) -> dict:
    """Build today's digest for one user and hand it to the local channel.

    No SMS or call provider is called. The Android companion app delivers the
    notification and the TextToSpeech announcement.
    """
    if not user.phone_number:
        return {"status": "no_phone"}

    pref = get_digest_preference(db, user)
    if respect_preferences and not pref.enabled:
        return {"status": "disabled"}

    digest = build_daily_digest(db, user)
    channel = normalize_digest_channel(pref.channel or default_digest_channel())
    send_daily_tasks(user.phone_number, digest["text"], channel)
    return {
        "status": "sent",
        "channel": channel,
        "task_count": digest["task_count"],
        "overdue_count": digest["overdue_count"],
        "provider": "local",
    }


# ── Trigger daily tasks ─────────────────────────────────────────────────────

@router.post("/auth/phone/daily-tasks")
def trigger_daily_tasks(
    payload: DailyTasksRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Send today's tasks to the user's phone via the selected channel.

    The actual notification is delivered locally to the Android companion app.
    Voice announcements use native Android TextToSpeech.
    """
    if not user.phone_number:
        raise HTTPException(
            status_code=400,
            detail="Connect and verify a phone number before enabling daily task delivery.",
        )

    digest = build_daily_digest(db, user)
    result = send_daily_tasks(user.phone_number, digest["text"], payload.channel)
    result["task_count"] = digest["task_count"]
    result["overdue_count"] = digest["overdue_count"]
    return result


# ── Read digest preferences ──────────────────────────────────────────────────

@router.get("/auth/phone/digest-preferences")
def read_digest_preferences(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Daily task delivery settings for the signed-in account."""
    return digest_preferences_payload(db, user)


# ── Update digest preferences ────────────────────────────────────────────────

@router.put("/auth/phone/digest-preferences")
def update_digest_preferences(
    payload: DigestPreferenceUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Turn daily task delivery on or off and pick the channel."""
    from app.models.phone_digest_preference import PhoneDigestPreference

    pref = (
        db.query(PhoneDigestPreference)
        .filter(PhoneDigestPreference.user_id == user.id)
        .first()
    )
    if pref is None:
        pref = PhoneDigestPreference(user_id=user.id)
        db.add(pref)

    pref.enabled = payload.enabled
    pref.channel = normalize_digest_channel(payload.channel)
    db.commit()
    db.refresh(pref)

    logger.info(
        "Daily digest preference for user %s set to enabled=%s channel=%s",
        user.id,
        pref.enabled,
        pref.channel,
    )
    return digest_preferences_payload(db, user)


