"""
Process-wide Yahoo Finance rate-limit cooldown for option-chain fetches.

Yahoo does not publish request limits; when it throttles it answers HTTP 429 ("Too Many
Requests"), which yfinance raises as YFRateLimitError. The GEX worker and the vanna scheduler
share this cooldown: after a 429 both stop fetching option chains for 60 s, doubling on each
consecutive 429 up to 15 min, and reset after a successful fetch. While cooling down they keep
their last results (and keep recomputing them from cached chains against the live spot price).
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable, Optional

BASE_COOLDOWN_SECONDS = 60.0
MAX_COOLDOWN_SECONDS = 900.0
_HTTP_429 = re.compile(r"(?:http|status|error|code)[^0-9a-z]{0,3}429\b|\b429 (?:client error|too many)")


class YahooRateLimited(RuntimeError):
    """Raised instead of calling Yahoo while the shared cooldown is active."""


def is_rate_limit_error(exc: BaseException) -> bool:
    """True for yfinance's YFRateLimitError or an error reporting HTTP 429 / Too Many Requests.

    Deliberately narrow: generic failures that merely mention a "rate limit" must not trip the
    process-wide cooldown.
    """
    if type(exc).__name__ in ("YFRateLimitError", "YahooRateLimited"):
        return True
    text = str(exc).lower()
    return "too many requests" in text or bool(_HTTP_429.search(text))


class YahooThrottle:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._cooldown_until = 0.0
        self._strikes = 0
        self._last_reason: Optional[str] = None

    def cooling_down(self) -> bool:
        with self._lock:
            return self._clock() < self._cooldown_until

    def remaining_seconds(self) -> float:
        with self._lock:
            return max(0.0, self._cooldown_until - self._clock())

    def check(self, what: str = "option chains") -> None:
        """Raise YahooRateLimited if the cooldown is active."""
        remaining = self.remaining_seconds()
        if remaining > 0:
            raise YahooRateLimited(f"Yahoo rate-limit cooldown active ({int(remaining)}s left); skipped {what}")

    def record_rate_limited(self, reason: str = "") -> float:
        """Start/extend the cooldown; returns its length in seconds."""
        with self._lock:
            self._strikes += 1
            length = min(MAX_COOLDOWN_SECONDS, BASE_COOLDOWN_SECONDS * (2 ** (self._strikes - 1)))
            self._cooldown_until = max(self._cooldown_until, self._clock() + length)
            self._last_reason = (reason or "")[:200] or None
            return length

    def record_success(self) -> None:
        with self._lock:
            self._strikes = 0

    def reset(self) -> None:
        """Clear any cooldown (used by tests and on process start)."""
        with self._lock:
            self._cooldown_until = 0.0
            self._strikes = 0
            self._last_reason = None

    def status(self) -> dict:
        with self._lock:
            return {
                "cooling_down": self._clock() < self._cooldown_until,
                "remaining_seconds": round(max(0.0, self._cooldown_until - self._clock()), 1),
                "consecutive_rate_limits": self._strikes,
                "last_reason": self._last_reason,
            }


YAHOO_THROTTLE = YahooThrottle()
