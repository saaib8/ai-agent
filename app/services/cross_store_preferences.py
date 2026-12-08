"""A verified shopper's preferences, carried from store to store.

What a shopper tells us is kept per store in Redis (`ShopperMemory`,
docs/same-store-memory-plan.md). For a shopper Zory knows by a verified email,
the parts that are true in any store are also kept by Zory, one copy per
person (`integrations/zory_preferences.py`):

* `first_name`;
* `taste` - colours, styles and materials, liked and avoided (approved values,
  the same in every store);
* `sizes` - the sizes they gave per kind (the shared taxonomy's kinds);
* `rooms` - each room as they described it, without its designed products,
  whether it is in the cart or finished: those are this store's;
* `notes` - about their home and life, except the delivery city, which is a
  store's to act on.

Never their cart, signals or anything else of one store's.

When a chat starts, its first turn reads what Zory keeps with the shopper's
forwarded widget token and writes it into this store's record, which the new
chat then starts from as before; the read (`PreferencesReads`: when, the person
and what Zory held) serves the chat's later turns, which never ask Zory. After
every turn, each section the turn changed, stamped now, waits in Redis
(`PendingPreferences`) - unless it is back to what Zory holds - and is saved
for many shoppers at once (`services/preferences_flush.py`). Zory keeps a
section only when it is newer than and different from its own, so stores
saving at once lose nothing and the latest word wins.

"Forget everything" in any store deletes Zory's copy at once, and Zory keeps
when they asked (`forgotten_at`) for a little longer than a store's record
lives. A store whose last read is older than that may hold what they asked to
forget: it clears its record, exactly as "forget everything" would, when its
next chat starts, and Zory refuses any waiting save read before the ask, so
nothing from before comes back. Every step is a convenience: a failure is
logged and the turn goes on with this store's own memory.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from app.core.logging import get_logger
from app.integrations.zory_preferences import ZoryPreferencesClient
from app.repositories.preferences_pending import PendingPreferences, PendingSection
from app.repositories.preferences_read import PreferencesRead, PreferencesReads
from app.repositories.sessions import SessionStore
from app.schemas.agent_state import MAX_NOTES, RememberedRoom, ShopperMemory
from app.schemas.furniture_finder import ShopperCredentials

logger = get_logger(__name__)

TASTE_FIELDS = (
    "colours",
    "styles",
    "materials",
    "avoid_colours",
    "avoid_styles",
    "avoid_materials",
)
ROOM_FIELDS_KEPT_HERE = frozenset({"design", "in_cart", "finished"})
"""A room's designed products, and whether they are in this store's cart:
this store's alone."""
NOTE_TOPICS_KEPT_HERE = frozenset({"delivery"})
"""Where they want delivery is acted on by one store, not carried."""

Sections = dict[str, Any]


def carried(record: ShopperMemory | None) -> Sections:
    """The parts of `record` that travel, as JSON values by section; every
    section present, empty where nothing is known."""
    record = record or ShopperMemory()
    return {
        "first_name": record.first_name,
        "taste": {name: list(getattr(record, name)) for name in TASTE_FIELDS},
        "sizes": [size.model_dump(mode="json") for size in record.sizes],
        "rooms": [
            room.model_dump(mode="json", exclude=set(ROOM_FIELDS_KEPT_HERE))
            for room in record.rooms
        ],
        "notes": [
            note.model_dump(mode="json")
            for note in record.notes
            if note.topic not in NOTE_TOPICS_KEPT_HERE
        ],
    }


def with_carried(record: ShopperMemory | None, sections: Sections) -> ShopperMemory | None:
    """`record` with each section Zory sent in place of this store's own.

    A section Zory does not hold is left as this store has it. A room keeps
    this store's design for it, matched by its name. A section that does not
    read (sent by a newer version) is left as it was, alone. None when there
    is no record and nothing to put in one.
    """
    data = (record or ShopperMemory()).model_dump(mode="json")
    for name, value in sections.items():
        apply = _APPLY.get(name)
        if apply is None:
            continue
        try:
            trial = apply(data, value)
            ShopperMemory.model_validate(trial)
        except (ValidationError, TypeError, ValueError, AttributeError):
            logger.warning("shopper_preferences_section_unreadable", section=name)
            continue
        data = trial
    merged = ShopperMemory.model_validate(data)
    if record is None and merged.empty:
        return None
    return merged


def changed(before: Sections, after: Sections) -> Sections:
    """The sections that differ."""
    return {name: value for name, value in after.items() if before.get(name) != value}


def worth_keeping(sections: Sections) -> Sections:
    """The sections that say something, for a first save."""
    return {name: value for name, value in sections.items() if not _empty(value)}


class CrossStorePreferences:
    """One chat turn's read and save. Built per request: it keeps what the
    record carried before the turn, to know what the turn changed."""

    def __init__(
        self,
        client: ZoryPreferencesClient,
        reads: PreferencesReads,
        pending: PendingPreferences,
    ) -> None:
        self._client = client
        self._reads = reads
        self._pending = pending
        self._read: PreferencesRead | None = None
        """This store's last read of the shopper; None when Zory was not read,
        or does not keep this shopper - nothing is saved then."""
        self._before: Sections = {}
        self._forgets_before = 0

    async def before_turn(
        self,
        sessions: SessionStore,
        *,
        store_id: int,
        session_id: str,
        shopper: ShopperCredentials | None,
    ) -> None:
        """When a chat starts, bring what Zory keeps into this store's record;
        on every turn, note what the record carried before it."""
        if shopper is None:
            return
        if await self._reads.chat_is_new(store_id, session_id):
            await self._read_zory(sessions, store_id, session_id, shopper)
        else:
            self._read = await self._reads.last(store_id, session_id)
        if self._read is None:
            return
        record = await sessions.shopper_memory(store_id, session_id)
        self._before = carried(record)
        self._forgets_before = record.forgets if record is not None else 0

    async def _read_zory(
        self, sessions: SessionStore, store_id: int, session_id: str, shopper: ShopperCredentials
    ) -> None:
        kept = await self._client.read(shopper)
        if kept is None or not kept.eligible or kept.read_at is None or kept.person_ref is None:
            return
        if kept.forgotten_at is not None:
            last = await self._reads.last(store_id, session_id)
            last_time = last.read_time if last is not None else None
            if last_time is None or last_time < kept.forgotten_at:
                await _forget_here(sessions, store_id, session_id)
                logger.info("shopper_preferences_forgotten_elsewhere", store_id=store_id)
        if kept.sections:
            record = await sessions.shopper_memory(store_id, session_id)
            merged = with_carried(record, kept.sections)
            if merged is not None and merged != record:
                await sessions.change_shopper_memory(
                    store_id, session_id, lambda current: _apply(current, kept.sections)
                )
                logger.info(
                    "shopper_preferences_applied", store_id=store_id, sections=sorted(kept.sections)
                )
        self._read = PreferencesRead(
            read_at=kept.read_at, person_ref=kept.person_ref, known=kept.sections
        )
        await self._reads.keep(store_id, session_id, self._read)

    async def after_turn(
        self,
        sessions: SessionStore,
        *,
        store_id: int,
        session_id: str,
        shopper: ShopperCredentials | None,
    ) -> None:
        """Keep what the committed turn changed for saving, or forget them
        everywhere at once."""
        read = self._read
        if shopper is None or read is None or read.person_ref is None:
            return
        record = await sessions.shopper_memory(store_id, session_id)
        if record is not None and record.forgets > self._forgets_before:
            await self._pending.drop(read.person_ref)
            forgotten_at = await self._client.forget(shopper)
            if forgotten_at is not None:
                # Read as of the ask, with nothing held: this store is clear.
                await self._reads.keep(
                    store_id,
                    session_id,
                    PreferencesRead(read_at=forgotten_at.isoformat(), person_ref=read.person_ref),
                )
                logger.info("shopper_preferences_forgotten", store_id=store_id)
            return
        now = carried(record)
        to_save = changed(self._before, now)
        # What this store knew before Zory kept anything is saved once, so the
        # first store a verified shopper uses starts their copy.
        for name, value in worth_keeping(now).items():
            if name not in read.known:
                to_save.setdefault(name, value)
        at = datetime.now(UTC).isoformat()
        sections = {
            name: PendingSection(
                value=value, at=at, base=read.known.get(name), has_base=name in read.known
            )
            for name, value in to_save.items()
        }
        # A change back to what Zory holds waits for nothing.
        sections = {name: s for name, s in sections.items() if not s.same_as_zory}
        if not sections:
            return
        await self._pending.add(read.person_ref, read.read_at, sections)
        # From now on these are what Zory will hold: the next turn sends only
        # what changes again, and seeds nothing twice.
        self._read = read.model_copy(
            update={"known": {**read.known, **{n: s.value for n, s in sections.items()}}}
        )
        await self._reads.keep(store_id, session_id, self._read)
        logger.info("shopper_preferences_waiting", store_id=store_id, sections=sorted(sections))


async def _forget_here(sessions: SessionStore, store_id: int, session_id: str) -> None:
    """Clear this store's record as "forget everything" does - counting one
    more forget, so every chat of theirs here clears its own copy as it next
    loads (`AgentStateV1.forgets_seen`). A record holding nothing they told us
    is left as it is."""

    def forgotten(current: ShopperMemory | None) -> ShopperMemory:
        if current is None:
            return ShopperMemory()
        if current.remembers_nothing:
            return current
        return ShopperMemory(forgets=current.forgets + 1)

    await sessions.change_shopper_memory(store_id, session_id, forgotten)


def _apply(current: ShopperMemory | None, sections: Sections) -> ShopperMemory:
    merged = with_carried(current, sections)
    return merged if merged is not None else ShopperMemory()


def _empty(value: Any) -> bool:
    if isinstance(value, dict):
        return all(_empty(v) for v in value.values())
    return value in (None, "", [], ())


def _set_first_name(data: dict[str, Any], value: Any) -> dict[str, Any]:
    if value is not None and not isinstance(value, str):
        raise TypeError("first_name")
    return {**data, "first_name": value}


def _set_taste(data: dict[str, Any], value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("taste")
    return {**data, **{name: list(value.get(name) or []) for name in TASTE_FIELDS}}


def _set_sizes(data: dict[str, Any], value: Any) -> dict[str, Any]:
    if not isinstance(value, list):
        raise TypeError("sizes")
    return {**data, "sizes": value}


def _set_rooms(data: dict[str, Any], value: Any) -> dict[str, Any]:
    if not isinstance(value, list):
        raise TypeError("rooms")
    here = {
        RememberedRoom.model_validate(room).room.casefold(): room
        for room in data.get("rooms") or []
    }
    rooms = []
    for room in value:
        if not isinstance(room, dict) or not isinstance(room.get("room"), str):
            raise TypeError("rooms")
        own = here.get(room["room"].casefold(), {})
        kept = {name: own[name] for name in ROOM_FIELDS_KEPT_HERE if name in own}
        portable = {k: v for k, v in room.items() if k not in ROOM_FIELDS_KEPT_HERE}
        rooms.append({**portable, **kept})
    return {**data, "rooms": rooms}


def _set_notes(data: dict[str, Any], value: Any) -> dict[str, Any]:
    if not isinstance(value, list):
        raise TypeError("notes")
    travelling = [
        n for n in value if not (isinstance(n, dict) and n.get("topic") in NOTE_TOPICS_KEPT_HERE)
    ]
    here = [n for n in data.get("notes") or [] if n.get("topic") in NOTE_TOPICS_KEPT_HERE]
    return {**data, "notes": (travelling + here)[-MAX_NOTES:]}


_APPLY: dict[str, Callable[[dict[str, Any], Any], dict[str, Any]]] = {
    "first_name": _set_first_name,
    "taste": _set_taste,
    "sizes": _set_sizes,
    "rooms": _set_rooms,
    "notes": _set_notes,
}
