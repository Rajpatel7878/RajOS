"""Region catalog and per-region daily phone-number quotas for RajOS phone auth.

The region is chosen by the user on the login screen and validated against the
E.164 number. Every region has a daily cap on how many distinct phone numbers may
start a login (OTP request). Caps are configurable through environment variables:

    PHONE_REGION_DAILY_LIMIT=100          # default cap for every region
    PHONE_REGION_LIMITS="IN:1000,US:250"  # per-region overrides

Numbers are counted per UTC day in the ``phone_region_usage`` table.
"""

import os
from typing import Optional

# Dial codes are unique here so a number can be mapped back to exactly one region.
REGION_CATALOG: list[dict] = [
    {"code": "IN", "name": "India", "dial_code": "+91", "national_length": 10, "flag": "🇮🇳"},
    {"code": "US", "name": "United States", "dial_code": "+1", "national_length": 10, "flag": "🇺🇸"},
    {"code": "GB", "name": "United Kingdom", "dial_code": "+44", "national_length": 10, "flag": "🇬🇧"},
    {"code": "AE", "name": "United Arab Emirates", "dial_code": "+971", "national_length": 9, "flag": "🇦🇪"},
    {"code": "SA", "name": "Saudi Arabia", "dial_code": "+966", "national_length": 9, "flag": "🇸🇦"},
    {"code": "AU", "name": "Australia", "dial_code": "+61", "national_length": 9, "flag": "🇦🇺"},
    {"code": "SG", "name": "Singapore", "dial_code": "+65", "national_length": 8, "flag": "🇸🇬"},
    {"code": "DE", "name": "Germany", "dial_code": "+49", "national_length": 10, "flag": "🇩🇪"},
    {"code": "FR", "name": "France", "dial_code": "+33", "national_length": 9, "flag": "🇫🇷"},
    {"code": "BR", "name": "Brazil", "dial_code": "+55", "national_length": 11, "flag": "🇧🇷"},
    {"code": "ZA", "name": "South Africa", "dial_code": "+27", "national_length": 9, "flag": "🇿🇦"},
    {"code": "NG", "name": "Nigeria", "dial_code": "+234", "national_length": 10, "flag": "🇳🇬"},
    {"code": "PK", "name": "Pakistan", "dial_code": "+92", "national_length": 10, "flag": "🇵🇰"},
    {"code": "BD", "name": "Bangladesh", "dial_code": "+880", "national_length": 10, "flag": "🇧🇩"},
    {"code": "LK", "name": "Sri Lanka", "dial_code": "+94", "national_length": 9, "flag": "🇱🇰"},
    {"code": "NP", "name": "Nepal", "dial_code": "+977", "national_length": 10, "flag": "🇳🇵"},
]

DEFAULT_REGION = "IN"

REGION_BY_CODE: dict[str, dict] = {r["code"]: r for r in REGION_CATALOG}
REGION_BY_DIAL: dict[str, dict] = {r["dial_code"]: r for r in REGION_CATALOG}


def _default_limit() -> int:
    try:
        return max(1, int(os.getenv("PHONE_REGION_DAILY_LIMIT", "100")))
    except ValueError:
        return 100


def _parse_overrides() -> dict[str, int]:
    overrides: dict[str, int] = {}
    raw = os.getenv("PHONE_REGION_LIMITS", "")
    for chunk in raw.split(","):
        part = chunk.strip()
        if not part or ":" not in part:
            continue
        code, _, value = part.partition(":")
        try:
            overrides[code.strip().upper()] = max(0, int(value.strip()))
        except ValueError:
            continue
    return overrides


def region_limit(region_code: str) -> int:
    """Daily distinct-number cap for a region."""
    code = (region_code or DEFAULT_REGION).upper()
    return _parse_overrides().get(code, _default_limit())


def get_region(region_code: Optional[str]) -> Optional[dict]:
    if not region_code:
        return None
    return REGION_BY_CODE.get(region_code.strip().upper())


def detect_region(phone_e164: str) -> Optional[dict]:
    """Map an E.164 number to a region by longest matching dial code."""
    if not phone_e164.startswith("+"):
        return None
    best: Optional[dict] = None
    for dial, region in REGION_BY_DIAL.items():
        if phone_e164.startswith(dial) and len(phone_e164) > len(dial):
            if best is None or len(dial) > len(best["dial_code"]):
                best = region
    return best


def list_regions() -> list[dict]:
    """Catalog with the configured daily cap attached (usage filled by the API)."""
    result = []
    for region in REGION_CATALOG:
        item = dict(region)
        item["limit"] = region_limit(region["code"])
        result.append(item)
    return result
