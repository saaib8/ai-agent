"""Saving waiting preference changes to Zory, many shoppers at once.

Chat turns keep what they changed in Redis (`repositories/preferences_pending.py`);
this sends it to Zory's save-many route in one request - every
`flush_every_s`, or sooner once `flush_at_pending` shoppers are waiting - so
Zory's database gets one bulk write instead of one per message.

Only what differs is sent: a section changed back to the value Zory held is
dropped here, a person with nothing left is not sent at all, and Zory writes
only rows that change. One process flushes at a time (a Redis lock). An entry
leaves Redis only once Zory has answered for it; when Zory cannot be reached,
everything waits for the next round.
"""

from __future__ import annotations

import asyncio
import secrets
import time

from app.core.config import ShopperPreferencesSettings
from app.core.logging import get_logger
from app.integrations.zory_preferences import PersonSave, ZoryPreferencesClient
from app.repositories.preferences_pending import PendingPreferences, entry_of

logger = get_logger(__name__)


class PreferencesFlusher:
    def __init__(
        self,
        pending: PendingPreferences,
        client: ZoryPreferencesClient,
        settings: ShopperPreferencesSettings,
    ) -> None:
        self._pending = pending
        self._client = client
        self._settings = settings
        self._last_flush = time.monotonic()

    async def run(self) -> None:
        """Flush when it is time, or when enough are waiting, until cancelled."""
        while True:
            await asyncio.sleep(self._settings.check_every_s)
            if await self.due():
                await self.flush()

    async def due(self) -> bool:
        waiting = await self._pending.count()
        if waiting == 0:
            return False
        if waiting >= self._settings.flush_at_pending:
            return True
        return time.monotonic() - self._last_flush >= self._settings.flush_every_s

    async def flush(self) -> int:
        """One round: send up to `flush_at_pending` people. Returns how many
        Zory answered for (0 when another process holds the lock)."""
        token = secrets.token_hex(16)
        lock_ttl = int(self._settings.flush_timeout_s * 3) + 30
        if not await self._pending.lock(token, lock_ttl):
            return 0
        try:
            return await self._flush_locked()
        finally:
            self._last_flush = time.monotonic()
            await self._pending.unlock(token)

    async def _flush_locked(self) -> int:
        waiting = await self._pending.waiting(self._settings.flush_at_pending)
        people: list[PersonSave] = []
        sent: dict[str, str | None] = {}
        for ref, raw in waiting:
            entry = entry_of(raw)
            sections = entry.to_send() if entry is not None else {}
            if entry is None or not sections:
                # Nothing that differs from what Zory holds: no request for it.
                await self._pending.settle(ref, raw)
                continue
            people.append(PersonSave(person_ref=ref, read_at=entry.read_at, sections=sections))
            sent[ref] = raw
        if not people:
            return 0
        outcomes = await self._client.save_many(people)
        if outcomes is None:
            logger.warning("shopper_preferences_flush_failed", people=len(people))
            return 0
        for ref, _ in outcomes.items():
            if ref in sent:
                await self._pending.settle(ref, sent[ref])
        counts: dict[str, int] = {}
        for outcome in outcomes.values():
            counts[outcome] = counts.get(outcome, 0) + 1
        logger.info("shopper_preferences_flushed", people=len(people), **counts)
        return len(outcomes)
