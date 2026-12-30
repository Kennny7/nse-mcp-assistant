"""Redis-backed per-endpoint cooldown circuit breaker and health status store."""

from __future__ import annotations

import json
import time
from typing import Any, Protocol

from redis.asyncio import Redis

from src.observability.logging import get_logger

logger = get_logger(__name__)


def cooldown_key(endpoint_id: str) -> str:
    return f"llm:cooldown:{endpoint_id}"


def health_key(endpoint_id: str) -> str:
    return f"llm:health:{endpoint_id}"


class CooldownStore(Protocol):
    """Stores LLM endpoint cooldown flags and health probe results."""

    async def is_in_cooldown(self, endpoint_id: str) -> bool: ...

    async def remaining_seconds(self, endpoint_id: str) -> int: ...

    async def set_cooldown(self, endpoint_id: str, ttl_seconds: int, reason: str) -> None: ...

    async def clear_cooldown(self, endpoint_id: str) -> None: ...

    async def set_health(self, endpoint_id: str, payload: dict[str, Any]) -> None: ...

    async def get_health(self, endpoint_id: str) -> dict[str, Any] | None: ...


class RedisCooldownStore:
    """Production cooldown store backed by Redis 7."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def is_in_cooldown(self, endpoint_id: str) -> bool:
        try:
            exists = await self._redis.exists(cooldown_key(endpoint_id))
            return bool(exists)
        except Exception as exc:
            logger.warning("redis_cooldown_read_failed", error=str(exc))
            return False

    async def remaining_seconds(self, endpoint_id: str) -> int:
        try:
            ttl = await self._redis.ttl(cooldown_key(endpoint_id))
            return max(0, int(ttl))
        except Exception:
            return 0

    async def set_cooldown(self, endpoint_id: str, ttl_seconds: int, reason: str) -> None:
        try:
            await self._redis.set(cooldown_key(endpoint_id), reason[:256], ex=max(1, ttl_seconds))
        except Exception as exc:
            logger.warning("redis_cooldown_write_failed", error=str(exc))

    async def clear_cooldown(self, endpoint_id: str) -> None:
        try:
            await self._redis.delete(cooldown_key(endpoint_id))
        except Exception as exc:
            logger.warning("redis_cooldown_clear_failed", error=str(exc))

    async def set_health(self, endpoint_id: str, payload: dict[str, Any]) -> None:
        try:
            await self._redis.set(health_key(endpoint_id), json.dumps(payload), ex=300)
        except Exception as exc:
            logger.warning("redis_health_write_failed", error=str(exc))

    async def get_health(self, endpoint_id: str) -> dict[str, Any] | None:
        try:
            raw = await self._redis.get(health_key(endpoint_id))
            if not raw:
                return None
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return None


class InMemoryCooldownStore:
    """In-memory cooldown store used exclusively in unit tests."""

    def __init__(self) -> None:
        self._cooldowns: dict[str, tuple[float, str]] = {}
        self._health: dict[str, dict[str, Any]] = {}

    async def is_in_cooldown(self, endpoint_id: str) -> bool:
        return (await self.remaining_seconds(endpoint_id)) > 0

    async def remaining_seconds(self, endpoint_id: str) -> int:
        entry = self._cooldowns.get(endpoint_id)
        if entry is None:
            return 0
        expires_at, _ = entry
        rem = int(expires_at - time.monotonic())
        if rem <= 0:
            self._cooldowns.pop(endpoint_id, None)
            return 0
        return rem

    async def set_cooldown(self, endpoint_id: str, ttl_seconds: int, reason: str) -> None:
        self._cooldowns[endpoint_id] = (time.monotonic() + ttl_seconds, reason)

    async def clear_cooldown(self, endpoint_id: str) -> None:
        self._cooldowns.pop(endpoint_id, None)

    async def set_health(self, endpoint_id: str, payload: dict[str, Any]) -> None:
        self._health[endpoint_id] = payload

    async def get_health(self, endpoint_id: str) -> dict[str, Any] | None:
        return self._health.get(endpoint_id)
