"""This store's last read of a shopper's cross-store preferences from Zory.

Kept beside the shopper's record (`PREFERENCES_READ_KEY_TEMPLATE`) and as long
(`session.shopper_cart_ttl_s`), and read on every turn of theirs in this store:

* `read_at` - when, on Zory's clock, so it compares with Zory's `forgotten_at`:
  a record last read before they asked to be forgotten, in any store, may hold
  what they asked us to forget, and is cleared;
* `person_ref` - the person Zory named, which the turn's changes are kept
  under until they are saved (`repositories/preferences_pending.py`);
* `known` - each section's value as Zory held it, so a change back to what
  Zory already holds is never sent.

Zory is asked only when a chat starts; later turns use this.

A read that cannot be read or written is not an outage: read as never, which
clears a record that may be stale rather than keeping it, and saves nothing.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.logging import get_logger
from app.repositories.sessions import preferences_read_key, session_key, shopper_of

logger = get_logger(__name__)


class PreferencesRead(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    read_at: str
    person_ref: str | None = None
    known: dict[str, Any] = Field(default_factory=dict)

    @property
    def read_time(self) -> datetime | None:
        try:
            parsed = datetime.fromisoformat(self.read_at)
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else None


class PreferencesReads:
    def __init__(self, client: Redis, ttl_s: int, timeout_s: float) -> None:
        self._client = client
        self._ttl_s = ttl_s
        self._timeout_s = timeout_s

    async def chat_is_new(self, store_id: int, session_id: str) -> bool:
        """Whether this conversation has never been saved: Zory is read only
        then. A conversation that cannot be checked counts as not new."""
        try:
            async with asyncio.timeout(self._timeout_s):
                return not await self._client.exists(session_key(store_id, session_id))
        except (TimeoutError, RedisError) as exc:
            logger.warning(
                "preferences_chat_check_unavailable",
                store_id=store_id,
                error_type=type(exc).__name__,
            )
            return False

    async def last(self, store_id: int, session_id: str) -> PreferencesRead | None:
        """This store's last read of the shopper; None when never, when the id
        names no shopper, or when it cannot be read."""
        key = self._key(store_id, session_id)
        if key is None:
            return None
        try:
            async with asyncio.timeout(self._timeout_s):
                raw = await self._client.get(key)
        except (TimeoutError, RedisError) as exc:
            logger.warning(
                "preferences_read_unavailable", store_id=store_id, error_type=type(exc).__name__
            )
            return None
        if raw is None:
            return None
        try:
            return PreferencesRead.model_validate_json(raw)
        except ValidationError:
            return None

    async def keep(self, store_id: int, session_id: str, read: PreferencesRead) -> None:
        """Keep `read` as this store's last read of the shopper."""
        key = self._key(store_id, session_id)
        if key is None:
            return
        try:
            async with asyncio.timeout(self._timeout_s):
                await self._client.set(key, read.model_dump_json(), ex=self._ttl_s)
        except (TimeoutError, RedisError) as exc:
            logger.warning(
                "preferences_read_not_saved", store_id=store_id, error_type=type(exc).__name__
            )

    def _key(self, store_id: int, session_id: str) -> str | None:
        shopper = shopper_of(session_id)
        if shopper is None or self._ttl_s == 0:
            return None
        return preferences_read_key(store_id, shopper)
