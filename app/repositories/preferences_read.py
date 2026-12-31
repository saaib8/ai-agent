"""This store's last read of a shopper's cross-store preferences from Zory.

Kept beside the shopper's record (`PREFERENCES_READ_KEY_TEMPLATE`) and as long
(`session.shopper_cart_ttl_s`), and read on every turn of theirs in this store:

* `read_at` - when, on Zory's clock, so it compares with Zory's `forgotten_at`:
  a record last read before they asked to be forgotten, in any store, may hold
  what they asked us to forget, and is cleared;
* `person_ref` - the person Zory named, which the turn's changes are kept
  under until they are saved (`repositories/preferences_pending.py`);
* `known` - each section's value as Zory held it, so a change back to what
  Zory already holds is never sent;
* `eligible` - whether Zory keeps anything for this shopper at all;
* `failed_at` - when, on this service's clock, the last read or forget was not
  answered: nothing is saved until one is, and it is asked again on a later
  turn (`shopper_preferences.retry_read_after_s`), the last good read kept.

Zory is asked when a chat starts, when a guest brings a chat into their
account at sign-in, and again after a failure; other turns use this.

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
from app.repositories.sessions import preferences_read_key, shopper_of

logger = get_logger(__name__)


class PreferencesRead(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    read_at: str | None = None
    person_ref: str | None = None
    known: dict[str, Any] = Field(default_factory=dict)
    eligible: bool = True
    failed_at: str | None = None

    @property
    def read_time(self) -> datetime | None:
        """When Zory was last read, on its clock; None when never."""
        return _aware(self.read_at)

    @property
    def failed_time(self) -> datetime | None:
        return _aware(self.failed_at)

    @property
    def saves(self) -> bool:
        """Whether what a turn changes may be kept for saving: Zory keeps this
        shopper, named them, and was last read without a failure since."""
        return (
            self.eligible
            and self.person_ref is not None
            and self.read_time is not None
            and self.failed_at is None
        )


def _aware(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


class PreferencesReads:
    def __init__(self, client: Redis, ttl_s: int, timeout_s: float) -> None:
        self._client = client
        self._ttl_s = ttl_s
        self._timeout_s = timeout_s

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

    def kept_for(self, session_id: str) -> bool:
        """Whether a read can be kept for this conversation's shopper: the id
        names one, and reads are kept at all. Without, Zory is never asked -
        every turn would ask again, and nothing could be saved."""
        return self._key(0, session_id) is not None

    def _key(self, store_id: int, session_id: str) -> str | None:
        shopper = shopper_of(session_id)
        if shopper is None or self._ttl_s == 0:
            return None
        return preferences_read_key(store_id, shopper)
