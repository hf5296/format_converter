"""
Rate Limiter Service
Optional IP-based rate limiting (disabled by default for self-hosted LAN usage;
enable with RATE_LIMIT_ENABLED=true when exposing publicly).
"""

import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict

from ..config import MAX_CONVERSIONS_PER_DAY, MAX_FILES_PER_BATCH, RATE_LIMIT_ENABLED

MAX_FILES_PER_REQUEST = MAX_FILES_PER_BATCH
RATE_LIMIT_WINDOW_SECONDS = 86400  # 24 hours


@dataclass
class IPUsage:
    conversions_today: int = 0
    last_reset: float = field(default_factory=time.time)


class RateLimiter:
    """In-memory IP-based rate limiter with configurable enable/disable flag."""

    def __init__(self):
        self._usage: Dict[str, IPUsage] = defaultdict(IPUsage)
        self._lock = threading.Lock()

    def _get_client_usage(self, ip: str) -> IPUsage:
        with self._lock:
            usage = self._usage[ip]
            now = time.time()
            if now - usage.last_reset > RATE_LIMIT_WINDOW_SECONDS:
                usage.conversions_today = 0
                usage.last_reset = now
            return usage

    def check_limit(self, ip: str, file_count: int = 1) -> tuple[bool, str]:
        if file_count > MAX_FILES_PER_REQUEST:
            return False, f"Maximum {MAX_FILES_PER_REQUEST} files per batch request"

        if not RATE_LIMIT_ENABLED:
            return True, "OK"

        usage = self._get_client_usage(ip)
        if usage.conversions_today + file_count > MAX_CONVERSIONS_PER_DAY:
            remaining = MAX_CONVERSIONS_PER_DAY - usage.conversions_today
            if remaining <= 0:
                hours = self._time_until_reset(usage)
                return False, f"Daily limit reached ({MAX_CONVERSIONS_PER_DAY}). Resets in {hours}h."
            return False, f"Exceeds daily limit ({remaining} conversions remaining today)."

        return True, "OK"

    def record_usage(self, ip: str, file_count: int = 1):
        if not RATE_LIMIT_ENABLED:
            return
        with self._lock:
            usage = self._usage[ip]
            usage.conversions_today += file_count

    def get_remaining(self, ip: str) -> int:
        if not RATE_LIMIT_ENABLED:
            return MAX_CONVERSIONS_PER_DAY
        usage = self._get_client_usage(ip)
        return max(0, MAX_CONVERSIONS_PER_DAY - usage.conversions_today)

    def _time_until_reset(self, usage: IPUsage) -> int:
        elapsed = time.time() - usage.last_reset
        remaining_seconds = max(0, RATE_LIMIT_WINDOW_SECONDS - elapsed)
        return max(1, int(remaining_seconds / 3600))

    def cleanup_old_entries(self):
        with self._lock:
            now = time.time()
            stale_ips = [
                ip for ip, usage in self._usage.items()
                if now - usage.last_reset > RATE_LIMIT_WINDOW_SECONDS * 2
            ]
            for ip in stale_ips:
                del self._usage[ip]


rate_limiter = RateLimiter()
