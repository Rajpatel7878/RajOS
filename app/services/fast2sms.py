"""Fast2SMS SMS service for RajOS OTP and phone verification.

Provides a clean interface to the Fast2SMS bulkV2 endpoint:
  POST https://www.fast2sms.com/dev/bulkV2
with {"variables_values": <content>, "route": "otp", "numbers": <digits>}

Success is indicated by {"return": True} in the JSON response.
"""

import json
import logging
import os
import re

logger = logging.getLogger(__name__)


def send_otp(phone: str, otp: str) -> bool:
    """Send an OTP via Fast2SMS.

    Args:
        phone: E.164 formatted phone number (e.g. +919876543210)
        otp: The 6-digit OTP code to send

    Returns:
        True if Fast2SMS accepted the message (return=true in JSON reply),
        False otherwise (missing API key, invalid response, network error,
        insufficient balance, invalid number, etc.)
    """
    api_key = os.getenv("FAST2SMS_API_KEY")
    if not api_key:
        logger.warning("Fast2SMS send skipped: FAST2SMS_API_KEY not configured")
        return False

    try:
        # Normalise to digits only; Fast2SMS expects the raw digit string.
        digits = re.sub(r"[^\\d]", "", phone)

        # Indian numbers: strip leading +91 so the payload carries the 10-digit
        # mobile portion (the SDK / docs show sending just the 10 digits after
        # country code).  A 12-digit string that starts with 91 is treated as
        # +91 + 10 digits, so we strip the 91 prefix.
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]

        url = "https://www.fast2sms.com/dev/bulkV2"
        payload = json.dumps(
            {"variables_values": otp, "route": "otp", "numbers": digits}
        ).encode("utf-8")

        import urllib.request

        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("authorization", api_key)
        req.add_header("Content-Type", "application/json")

        with urllib.request.urlopen(req, timeout=10) as response:
            res_data = json.loads(response.read().decode("utf-8"))
            if res_data.get("return") is True:
                logger.info("Fast2SMS OTP sent to %s", phone)
                return True
            # Provider rejected the request – log the reason but do not fake success.
            logger.warning(
                "Fast2SMS rejected dispatch for %s: %s", phone, res_data.get("message", "unknown")
            )
    except Exception as exc:  # noqa: BLE001
        # Network error, timeout, invalid API key, insufficient balance, etc.
        logger.warning("Fast2SMS dispatch failed for %s: %s", phone, exc)

    return False


def send_digest_sms(phone: str) -> dict:
    """Send the daily task digest SMS via Fast2SMS.

    Args:
        phone: E.164 formatted phone number

    Returns:
        dict with keys "channel": "sms", "sent": bool, "provider": "fast2sms"
    """
    sent = send_otp(phone, "DIGEST")
    return {"channel": "sms", "sent": sent, "provider": "fast2sms"}