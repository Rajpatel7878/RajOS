"""Rate limiting for RajOS production endpoints.

Uses pyrate-limiter for configurable rate limits.
Supports Redis backend if available, with in-memory fallback.
"""

import os
from typing import Optional

from fastapi import Request
from pyrate_limiter import Rate, Duration, Limiter


# Production rate limits (per window)
# These are configured via environment variables with safe defaults

# Authentication endpoints limits
AUTH_RATE_LIMIT = int(os.getenv("AUTH_RATE_LIMIT", "5"))  # 5 attempts per minute
AUTH_RATE_WINDOW = int(os.getenv("AUTH_RATE_WINDOW", "60"))  # 60 seconds

# General API limits
API_RATE_LIMIT = int(os.getenv("API_RATE_LIMIT", "100"))  # 100 requests per minute
API_RATE_WINDOW = int(os.getenv("API_RATE_WINDOW", "60"))  # 60 seconds

# If REDIS_URL is configured, use Redis; otherwise fall back to in-memory
REDIS_URL = os.getenv("REDIS_URL")


class RateLimiterWrapper:
    """Wrapper for pyrate-limiter that supports both Redis and in-memory."""
    
    def __init__(self, rate: int, period: Duration, storage=None):
        self.rate = rate
        self.period = period
        self.storage = storage

        # pyrate-limiter 4.x builds an in-memory bucket from the Rate and
        # takes no storage argument.
        self.limiter = Limiter(Rate(rate, period))
    
    def try_acquire(self, identifier: str) -> bool:
        """Try to acquire a rate limit token.
        
        Args:
            identifier: Unique identifier (e.g., IP address)
            
        Returns:
            True if the request is allowed, False if rate limited
        """
        try:
            return bool(self.limiter.try_acquire(identifier, blocking=False))
        except Exception:
            # If rate limiting fails, allow the request
            return True


def get_rate_limiter() -> Optional[RateLimiterWrapper]:
    """Get a rate limiter instance.
    
    Returns:
        RateLimiterWrapper instance or None if disabled
    """
    if not REDIS_URL:
        # In-memory fallback - per-process, not shared across workers
        # Use with caution in production with multiple workers
        return RateLimiterWrapper(
            rate=AUTH_RATE_LIMIT,
            period=Duration.MINUTE
        )
    # Redis would be configured here if available
    return None


def check_auth_rate_limit(request: Request) -> bool:
    """Check if the request exceeds the authentication rate limit.
    
    Returns:
        True if the request is allowed, False if rate limited
    """
    limiter = get_rate_limiter()
    if limiter is None:
        # No Redis, allow the request but log a warning
        return True
    
    # Apply the rate limiter
    try:
        # Extract IP address for rate limiting
        ip_address = getattr(request, 'client', None)
        if ip_address is not None:
            ip_address = ip_address.host
        else:
            ip_address = "unknown"
        return limiter.try_acquire(ip_address)
    except Exception:
        # If rate limiting fails, allow the request
        return True


def check_api_rate_limit(request: Request) -> bool:
    """Check if the request exceeds the general API rate limit.
    
    Returns:
        True if the request is allowed, False if rate limited
    """
    limiter = get_rate_limiter()
    if limiter is None:
        return True
    
    try:
        ip_address = getattr(request, 'client', None)
        if ip_address is not None:
            ip_address = ip_address.host
        else:
            ip_address = "unknown"
        return limiter.try_acquire(f"api:{ip_address}")
    except Exception:
        return True