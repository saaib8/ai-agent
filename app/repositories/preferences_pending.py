"""Changes to shoppers' cross-store preferences, waiting to be saved to Zory.

A chat turn never writes to Zory's database. What it changed is kept here, one
entry per person (`PREFERENCES_PENDING_KEY_TEMPLATE`, by the `person_ref` Zory
gave), and a set of who is waiting (`PREFERENCES_PENDING_SET_KEY`). Every few
minutes one process sends them all in one request
(`services/preferences_flush.py`).

An entry holds each changed section's newest value and time, and what Zory
held for it when the chat read it (`base`), so a section changed back to
Zory's own value is not sent. Changes from several stores for one person meet
in one entry, newest per section. Its `read_at` is the earliest read it is
based on: if they asked to be forgotten after any of them, Zory refuses it all,
since what it holds may come from before.

An entry is removed only once Zory has answered for it, and only if nothing
was added since it was sent, so a change made during a save waits for the
next. Redis failures are logged; a turn never fails because of them.
"""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError, WatchError

from app.core.logging import get_logger
from app.repositories.sessions import (
    PREFERENCES_FLUSH_LOCK_KEY,
    PREFERENCES_PENDING_SET_KEY,
    preferences_pending_key,
)

logger = get_logger(__name__)

WRITE_ATTEMPTS = 8


class PendingSection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    value: Any
    at: str
    base: Any = None
    has_base: bool = False
    """Whether Zory held this section when it was read, as `base`."""

    @property
    def same_as_zory(self) -> bool:
        return self.has_base and self.value == self.base


class PendingSave(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    read_at: str
    sections: dict[str, PendingSection]

    def to_send(self) -> dict[str, dict[str, Any]]:
        """The sections that differ from what Zory held, as Zory takes them."""
        return {
            name: {"value": section.value, "at": section.at}
            for name, section in self.sections.items()
            if not section.same_as_zory
        }


class PendingPreferences:
    def __init__(self, client: Redis, ttl_s: int, timeout_s: float) -> None:
        self._client = client
        self._ttl_s = ttl_s
        self._timeout_s = timeout_s

    async def add(self, person_ref: str, read_at: str, sections: dict[str, PendingSection]) -> None:
        """Keep these changed sections for `person_ref`, newest per section."""
        key = preferences_pending_key(person_ref)
        try:
            async with asyncio.timeout(self._timeout_s):
                for attempt in range(WRITE_ATTEMPTS):
                    if attempt:
                        # Jitter only, not security: spreads racing writers apart.
                        await asyncio.sleep(random.uniform(0, 0.01 * attempt))  # noqa: S311
                    try:
                        async with self._client.pipeline() as pipe:
                            await pipe.watch(key)
                            held = entry_of(await pipe.get(key))
                            entry = _merged(held, read_at, sections)
                            pipe.multi()  # type: ignore[no-untyped-call]
                            await pipe.set(key, entry.model_dump_json(), ex=self._ttl_s)
                            await pipe.sadd(PREFERENCES_PENDING_SET_KEY, person_ref)  # type: ignore[misc]  # redis-py stubs: sync|async union
                            await pipe.execute()
                            return
                    except WatchError:
                        continue
        except (TimeoutError, RedisError) as exc:
            logger.warning("preferences_pending_not_saved", error_type=type(exc).__name__)
            return
        logger.warning("preferences_pending_not_saved", error_type="raced")

    async def drop(self, person_ref: str) -> None:
        """Forget what waits for `person_ref` (they asked to be forgotten)."""
        try:
            async with asyncio.timeout(self._timeout_s):
                await self._client.delete(preferences_pending_key(person_ref))
                await self._client.srem(PREFERENCES_PENDING_SET_KEY, person_ref)  # type: ignore[misc]  # redis-py stubs: sync|async union
        except (TimeoutError, RedisError) as exc:
            logger.warning("preferences_pending_not_dropped", error_type=type(exc).__name__)

    async def count(self) -> int:
        try:
            async with asyncio.timeout(self._timeout_s):
                return int(await self._client.scard(PREFERENCES_PENDING_SET_KEY))  # type: ignore[misc]  # redis-py stubs: sync|async union
        except (TimeoutError, RedisError) as exc:
            logger.warning("preferences_pending_unavailable", error_type=type(exc).__name__)
            return 0

    async def waiting(self, limit: int) -> list[tuple[str, str | None]]:
        """Up to `limit` people waiting, each with their entry as stored (None
        when it is gone - expired, or never written)."""
        try:
            async with asyncio.timeout(self._timeout_s):
                refs = await self._client.srandmember(PREFERENCES_PENDING_SET_KEY, limit)  # type: ignore[misc]  # redis-py stubs: sync|async union
                out: list[tuple[str, str | None]] = []
                for ref in refs or ():
                    ref_text = ref if isinstance(ref, str) else ref.decode()
                    raw = await self._client.get(preferences_pending_key(ref_text))
                    out.append(
                        (ref_text, raw if raw is None or isinstance(raw, str) else raw.decode())
                    )
                return out
        except (TimeoutError, RedisError) as exc:
            logger.warning("preferences_pending_unavailable", error_type=type(exc).__name__)
            return []

    async def settle(self, person_ref: str, sent: str | None) -> None:
        """Remove `person_ref`'s entry once Zory answered for it - only if it
        is still the one that was sent; a newer change waits for the next."""
        key = preferences_pending_key(person_ref)
        try:
            async with asyncio.timeout(self._timeout_s), self._client.pipeline() as pipe:
                await pipe.watch(key)
                now = await pipe.get(key)
                now_text = now if now is None or isinstance(now, str) else now.decode()
                if now_text is not None and now_text != sent:
                    await pipe.reset()  # type: ignore[no-untyped-call]
                    return
                pipe.multi()  # type: ignore[no-untyped-call]
                await pipe.delete(key)
                await pipe.srem(PREFERENCES_PENDING_SET_KEY, person_ref)  # type: ignore[misc]  # redis-py stubs: sync|async union
                await pipe.execute()
        except (TimeoutError, RedisError, WatchError) as exc:
            # Left waiting: sent again next time, and Zory keeps only what is
            # newer or different, so a second send changes nothing.
            logger.warning("preferences_pending_not_settled", error_type=type(exc).__name__)

    async def lock(self, token: str, ttl_s: int) -> bool:
        """Whether this process now holds the flush lock."""
        try:
            async with asyncio.timeout(self._timeout_s):
                return bool(
                    await self._client.set(PREFERENCES_FLUSH_LOCK_KEY, token, nx=True, ex=ttl_s)
                )
        except (TimeoutError, RedisError) as exc:
            logger.warning("preferences_flush_lock_unavailable", error_type=type(exc).__name__)
            return False

    async def unlock(self, token: str) -> None:
        """Release the flush lock if this process still holds it."""
        try:
            async with asyncio.timeout(self._timeout_s), self._client.pipeline() as pipe:
                await pipe.watch(PREFERENCES_FLUSH_LOCK_KEY)
                held = await pipe.get(PREFERENCES_FLUSH_LOCK_KEY)
                held_text = held if held is None or isinstance(held, str) else held.decode()
                if held_text != token:
                    await pipe.reset()  # type: ignore[no-untyped-call]
                    return
                pipe.multi()  # type: ignore[no-untyped-call]
                await pipe.delete(PREFERENCES_FLUSH_LOCK_KEY)
                await pipe.execute()
        except (TimeoutError, RedisError, WatchError) as exc:
            # It expires on its own.
            logger.warning("preferences_flush_unlock_failed", error_type=type(exc).__name__)


def entry_of(raw: Any) -> PendingSave | None:
    """An entry as stored, or None when absent or unreadable."""
    if raw is None:
        return None
    text = raw if isinstance(raw, str) else raw.decode()
    try:
        return PendingSave.model_validate_json(text)
    except ValidationError:
        return None


def _merged(
    held: PendingSave | None, read_at: str, sections: dict[str, PendingSection]
) -> PendingSave:
    if held is None:
        return PendingSave(read_at=read_at, sections=sections)
    merged = dict(held.sections)
    for name, section in sections.items():
        before = merged.get(name)
        if before is None:
            merged[name] = section
        elif _time(section.at) >= _time(before.at):
            # What Zory held stays the first one seen: that is what it holds.
            merged[name] = section.model_copy(
                update={"base": before.base, "has_base": before.has_base}
            )
    earliest = min(held.read_at, read_at, key=_time)
    return PendingSave(read_at=earliest, sections=merged)


def _time(raw: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
