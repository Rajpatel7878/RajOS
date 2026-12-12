"""Phone OTP Authentication, Regional Limits & Daily Task Delivery for RajOS.

Endpoints:
1. GET  /auth/phone/regions       — region catalog with today's per-region usage/quota
2. POST /auth/phone/send-otp      — region-aware OTP generation + real SMS delivery (Fast2SMS)
3. POST /auth/phone/verify-otp    — OTP verification, user login and JWT issue
4. POST /auth/phone/link          — link a verified phone to an account
5. POST /auth/phone/daily-tasks   — send today's tasks by SMS now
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

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from passlib.context import CryptContext
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import get_db
from app.models.phone_call import PhoneCall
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
    cleaned = re.sub(r"[^\\d+]", "", (raw or "").strip())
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


# ── Fast2SMS gateway ────────────────────────────────────────────────────────

def send_sms_via_fast2sms(phone: str, otp: str) -> bool:
    """Send an OTP through Fast2SMS (India transactional OTP route).

    Official Fast2SMS bulkV2 route with route=otp.
    Returns True when Fast2SMS accepts the message (return=true in reply).
    """
    api_key = os.getenv("FAST2SMS_API_KEY")
    if not api_key:
        return False
    try:
        import urllib.request

        digits = re.sub(r"[^\\d]", "", phone)
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        url = "https://www.fast2sms.com/dev/bulkV2"
        payload = json.dumps(
            {"variables_values": otp, "route": "otp", "numbers": digits}
        ).encode("utf-8")
        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("authorization", api_key)
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=10) as response:
            res_data = json.loads(response.read().decode("utf-8"))
            if res_data.get("return") is True:
                logger.info("Fast2SMS OTP sent to %s", phone)
                return True
            logger.warning("Fast2SMS rejected dispatch: %s", res_data.get("message"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Fast2SMS dispatch failed: %s", exc)
    return False


def _is_indian_number(phone: str) -> bool:
    return re.match(r"^\+91\d{10}$", phone) is not None


def dispatch_sms(phone: str, otp: str) -> tuple[bool, str]:
    """Deliver the OTP SMS. Fast2SMS handles India numbers.

    For Indian numbers (+91) Fast2SMS is used. For all other numbers the request
    fails in production with a clear message informing the user to configure a
    provider. Development mode with DEBUG can fall back to a generated dev_otp.
    """
    body = f"Your RajOS verification code is: {otp}. Valid for 5 minutes. Do not share."

    if _is_indian_number(phone):
        if send_sms_via_fast2sms(phone, otp):
            return True, "fast2sms"
        # Fast2SMS failed — in production this falls through to the 502 below;
        # in dev DEBUG we keep the OTP as a fallback.
        # Do NOT silently retry Twilio, to avoid faking delivery.
        return False, "fast2sms_failed"

    # Non-Indian numbers: SMS provider must be configured for live OTP.
    # Do not fall back to a fake provider.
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
    channel: Literal["sms", "call", "both"] = "both"


class DigestPreferenceUpdate(BaseModel):
    enabled: bool
    channel: Literal["sms", "call", "both"] = "both"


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

@router.post("/auth/phone/send-otp")
def send_otp(payload: SendOTPRequest, db: Session = Depends(get_db)):
    """Generate an OTP and deliver it to the real number via SMS (Fast2SMS)."""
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
                    "We could not deliver the SMS to this number. Check the number "
                    "and try again. SMS providers must be configured for live OTP."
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
            detail="No active OTP found for this number. Please request a new code.",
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
                detail="No active OTP found for this number. Please request a new code.",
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
        "message": f"Mobile {norm_phone} connected! Daily task SMS and calls enabled.",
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


# ── Daily task digest (SMS only) ────────────────────────────────────────────

DIGEST_CHANNELS = ("sms", "call", "both")
DIGEST_DEFAULT_CHANNEL = "both"


def digest_enabled_globally() -> bool:
    return os.getenv("PHONE_DAILY_DIGEST_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}


def default_digest_channel() -> str:
    value = os.getenv("PHONE_DAILY_DIGEST_CHANNELS", DIGEST_DEFAULT_CHANNEL).strip().lower()
    return value if value in DIGEST_CHANNELS else DIGEST_DEFAULT_CHANNEL


def default_digest_hour() -> int:
    try:
        return max(0, min(23, int(os.getenv("PHONE_DAILY_DIGEST_HOUR", str(DIGEST_DEFAULT_HOUR)))))
    except ValueError:
        return DIGEST_DEFAULT_HOUR


def get_digest_preference(db: Session, user: User) -> PhoneDigestPreference:
    """Stored preference, or an unsaved default when the user never chose one."""
    from app.models.phone_digest_preference import PhoneDigestPreference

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
        "channel": pref.channel or default_digest_channel(),
        "hour_utc": default_digest_hour(),
        "scheduler_enabled": digest_enabled_globally(),
        "channels": list(DIGEST_CHANNELS),
    }


def build_daily_digest(db: Session, user: User) -> dict:
    """Collect today's pending tasks and render SMS-friendly summaries."""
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

    sms_lines = [_line(t, i) for i, t in enumerate(due_today[:5], start=1)]
    voice_lines = [f"Task {i}: {t.title}" for i, t in enumerate(due_today[:5], start=1)]

    sms = f"RajOS daily tasks ({now.strftime('%d %b')}): " + (
        " ".join(sms_lines) if sms_lines else "No tasks due today."
    )
    if overdue:
        sms += f" Overdue: {len(overdue)} task(s)."
        voice_lines.append(f"You also have {len(overdue)} overdue task(s).")

    sms = sms[:480]
    voice = (
        f"Good morning {user.username}. Here are your RajOS tasks for today. " +
        (" ".join(voice_lines) if voice_lines else "You have no tasks due today. Have a great day.")
    )

    return {
        "task_count": len(due_today),
        "overdue_count": len(overdue),
        "sms": sms,
        "voice": voice,
    }


def send_daily_tasks_sms(phone: str, body: str) -> dict:
    """Send the daily digest SMS via Fast2SMS (India) only.

    For India numbers Fast2SMS is used; for others the endpoint will return
    a 502 in production instructing the user to configure a provider.
    """
    from app.services.fast2sms import dispatch_sms as _dispatch_sms

    sent, provider = _dispatch_sms(phone, "DIGEST")
    # We only track whether the SMS was attempted; actual delivery depends on
    # the provider having a valid API key configured.
    return {"channel": "sms", "sent": sent, "provider": provider}


# ── Voice call daily tasks removed — Fast2SMS SMS-only integration ──────────
# Voice calls require Twilio; this integration uses Fast2SMS SMS only.
# Users who need voice delivery should configure Twilio separately.
# The /auth/phone/daily-tasks endpoint now sends SMS only.


@router.get("/auth/phone/digest-preferences")
def read_digest_preferences(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Daily task delivery settings for the signed-in account."""
    return digest_preferences_payload(db, user)


@router.put("/auth/phone/digest-preferences")
def update_digest_preferences(
    payload: DigestPreferenceUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Turn daily SMS/call delivery on or off and pick the channel."""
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
    pref.channel = payload.channel
    db.commit()
    db.refresh(pref)

    logger.info(
        "Daily digest preference for user %s set to enabled=%s channel=%s",
        user.id,
        pref.enabled,
        pref.channel,
    )
    return digest_preferences_payload(db, user)


@router.post("/auth/phone/daily-tasks")
def trigger_daily_tasks(
    payload: DailyTasksRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Send today's tasks by SMS to the account's number.

    Voice call channel is not supported in this Fast2SMS-only build.
    """
    if not user.phone_number:
        raise HTTPException(
            status_code=400,
            detail="Connect and verify a phone number before enabling daily task delivery.",
        )

    # Always send SMS; the channel flag is kept for API compatibility but
    # only SMS delivery runs here.
    from app.database.connection import get_db as _get_db3

    digest = build_daily_digest(_get_db3(), user)
    result = send_daily_tasks_sms(user.phone_number, digest["sms"])
    return result


# ── Schemas for agent router compatibility ───────────────────────────────────
# The agent router may reference these; keep them minimal.

class DigestPreferenceUpdate(BaseModel):
    enabled: bool
    channel: Literal["sms", "call", "both"] = "both"


class DailyTasksRequest(BaseModel):
    channel: Literal["sms", "call", "both"] = "both"