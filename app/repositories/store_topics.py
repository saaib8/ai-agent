"""Which policy topics a store's own documents speak of, kept briefly in Redis
so every worker asks the documents once per store (CLAUDE.md 38). A cache that
cannot be reached is not an outage: the documents are asked instead."""

from __future__ import annotations

import asyncio
import json

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.logging import get_logger
from app.repositories.sessions import store_topics_key

logger = get_logger(__name__)


class StoreTopicsCache:
    def __init__(self, client: Redis, ttl_s: int, timeout_s: float) -> None:
        self._client = client
        self._ttl_s = ttl_s
        self._timeout_s = timeout_s

    async def load(self, store_id: int) -> tuple[str, ...] | None:
        """The topics kept for the store, or None when absent, unreadable or
        Redis is unreachable."""
        try:
            async with asyncio.timeout(self._timeout_s):
                raw = await self._client.get(store_topics_key(store_id))
        except (TimeoutError, RedisError) as exc:
            logger.warning("store_topics_cache_read_failed", error_type=type(exc).__name__)
            return None
        if raw is None:
            return None
        try:
            topics = json.loads(raw)
        except ValueError:
            logger.warning("store_topics_cache_unreadable")
            return None
        if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):
            return None
        return tuple(topics)

    async def save(self, store_id: int, topics: tuple[str, ...]) -> None:
        try:
            async with asyncio.timeout(self._timeout_s):
                await self._client.set(
                    store_topics_key(store_id), json.dumps(list(topics)), ex=self._ttl_s
                )
        except (TimeoutError, RedisError) as exc:
            logger.warning("store_topics_cache_write_failed", error_type=type(exc).__name__)
