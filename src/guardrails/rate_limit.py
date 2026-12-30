"""Redis-backed sliding-minute rate limiter per hashed client IP."""

from __future__ import annotations

import hashlib
import time

from redis.asyncio import Redis

from src.observability.logging import get_logger
from src.observability.metrics import RATE_LIMIT_REJECTIONS

logger = get_logger(__name__)


class RedisRateLimiter:
    """Fixed-window counter with burst tolerance backed by Redis 7."""

    def __init__(
        self,
        redis: Redis,
        requests_per_minute: int = 30,
        burst: int = 10,
    ) -> None:
        self._redis = redis
        self._rpm = max(1, requests_per_minute)
        self._burst = max(0, burst)

    async def check(self, client_ip: str) -> tuple[bool, int]:
        """Return (allowed, remaining_quota)."""
        ip_hash = hashlib.sha256((client_ip or "unknown").encode("utf-8")).hexdigest()[:16]
        bucket = int(time.time() // 60)
        key = f"ratelimit:ip:{ip_hash}:{bucket}"
        limit = self._rpm + self._burst
        try:
            current = await self._redis.incr(key)
            if current == 1:
                await self._redis.expire(key, 65)
            allowed = current <= limit
            if not allowed:
                RATE_LIMIT_REJECTIONS.inc()
            return allowed, max(0, limit - int(current))
        except Exception as exc:
            logger.warning("redis_rate_limit_unavailable", error=str(exc))
            # Fail open on Redis outage for rate limiter only; core safety guardrails stay closed.
            return True, self._rpm
