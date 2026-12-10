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

When a chat starts - or a guest brings one into their account at sign-in - its
turn reads what Zory keeps with the shopper's forwarded widget token and joins
it into this store's record, the newest word winning thing by thing: each
section counts as said when Zory's copy of it was saved, and a thing this store
said or took back since wins (`with_newest`); the chat then starts from the
record as before. The read (`PreferencesReads`: when, the person and what Zory
held) serves the chat's later turns, which never ask Zory - unless it failed,
when a later turn asks again and nothing is saved until it is answered. After
every turn, each section the turn changed, stamped now, waits in Redis
(`PendingPreferences`) - unless it is back to what Zory holds - and is saved
for many shoppers at once (`services/preferences_flush.py`); so does a section
where the read found this store ahead. Zory keeps a section only when it is
newer than and different from its own, so stores saving at once lose nothing
and the latest word wins.

"Forget everything" in any store deletes Zory's copy - at once, or on their
next turn that carries their sign-in when it could not be told then
(`ShopperMemory.forget_to_share`): a guest who forgot and then signs in
forgets their account's copy too, this store's record keeping only what came
after. Zory keeps when they asked (`forgotten_at`) for a little longer than a
store's record lives. A store whose last read is older than that drops what
its record holds from before the ask when it next reads, and Zory refuses any
waiting save read before the ask, so nothing from before comes back. Every
step is a convenience: a failure is logged and the turn goes on with this
store's own memory.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError

from app.core.logging import get_logger
from app.integrations.zory_preferences import KeptPreferences, ZoryPreferencesClient
from app.repositories.preferences_pending import PendingPreferences, PendingSection
from app.repositories.preferences_read import PreferencesRead, PreferencesReads
from app.repositories.sessions import SessionStore
from app.schemas.agent_state import MAX_NOTES, RememberedRoom, ShopperMemory, ShopperNote
from app.schemas.furniture_finder import ShopperCredentials
from app.services.shopper_record import (
    FIRST_NAME_KEY,
    Told,
    forgotten_before,
    newest_of,
    record_with,
    taken_back_of,
    told_of,
)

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


def with_newest(
    record: ShopperMemory | None,
    sections: Sections,
    times: Mapping[str, datetime],
) -> tuple[ShopperMemory | None, dict[str, datetime]]:
    """`record` with what Zory keeps, the newest word winning thing by thing,
    and the sections where this store is ahead, each with its newest time.

    A section's things count as said when Zory's copy of it was saved
    (`times`) - or, where this store holds the same, when this store says - so
    what this store said or took back since wins, and the rest is as Zory has
    it. A thing this store has no time for counts as the older. A room keeps
    this store's design for it, and delivery notes stay as they are. A section
    that does not read is left as this store has it, alone. None when there is
    no record and nothing to put in one.
    """
    base = record or ShopperMemory()
    told, gone = told_of(base), taken_back_of(base)
    ahead: dict[str, datetime] = {}
    for name, value in sections.items():
        apply = _APPLY.get(name)
        if apply is None:
            continue
        try:
            theirs_record = ShopperMemory.model_validate(apply(base.model_dump(mode="json"), value))
        except (ValidationError, TypeError, ValueError, AttributeError):
            logger.warning("shopper_preferences_section_unreadable", section=name)
            continue
        at = times.get(name)
        mine = {k: t for k, t in told.items() if _section(k) == name}
        mine_gone = {k: when for k, when in gone.items() if _section(k) == name}
        theirs = {}
        for key, thing in told_of(theirs_record).items():
            if _section(key) != name:
                continue
            same = mine.get(key)
            if same is not None and _alike(same.value, thing.value):
                theirs[key] = Told(thing.value, same.at, thing.place)
            else:
                theirs[key] = Told(thing.value, at, thing.place)
        # What Zory's copy lacks was not held when it was saved.
        theirs_gone = {k: at for k in mine if k not in theirs} if at is not None else {}
        merged, merged_gone = newest_of((mine, mine_gone), (theirs, theirs_gone))
        # This store is ahead where what it holds, or took back, won over a
        # different word in Zory's copy.
        newer = [
            t.at for k, t in merged.items() if k in mine and t is mine[k] and t.at is not None
        ] + [when for k, when in mine_gone.items() if k in theirs and merged_gone.get(k) == when]
        if at is not None and any(when > at for when in newer):
            ahead[name] = max(newer)
        told = {k: t for k, t in told.items() if _section(k) != name} | merged
        gone = {k: when for k, when in gone.items() if _section(k) != name} | merged_gone
    joined = record_with(base, told, gone)
    if record is None and joined.empty:
        return None, ahead
    return joined, ahead


class CrossStorePreferences:
    """One chat turn's read and save. Built per request: it keeps what the
    record carried before the turn, to know what the turn changed."""

    def __init__(
        self,
        client: ZoryPreferencesClient,
        reads: PreferencesReads,
        pending: PendingPreferences,
        *,
        retry_read_after_s: int = 60,
    ) -> None:
        self._client = client
        self._reads = reads
        self._pending = pending
        self._retry_after = timedelta(seconds=retry_read_after_s)
        self._read: PreferencesRead | None = None
        """This store's last good read of the shopper; None when Zory was not
        read, does not keep this shopper, or did not answer - nothing is saved
        then."""
        self._before: Sections = {}

    async def before_turn(
        self,
        sessions: SessionStore,
        *,
        store_id: int,
        session_id: str,
        shopper: ShopperCredentials | None,
        chat_is_new: bool = False,
        handed_over: bool = False,
    ) -> None:
        """When a chat starts or a guest brings it into their account - and on
        a later turn after Zory did not answer, or while a forget waits to be
        told - bring what Zory keeps into this store's record; on every turn,
        note what the record carried before it."""
        if shopper is None or not self._reads.kept_for(session_id):
            return
        last = await self._reads.last(store_id, session_id)
        record = await sessions.shopper_memory(store_id, session_id)
        if chat_is_new or handed_over or self._due_again(last, record):
            await self._read_zory(sessions, store_id, session_id, shopper, last)
        else:
            self._read = last if last is not None and last.saves else None
        if self._read is None:
            return
        record = await sessions.shopper_memory(store_id, session_id)
        self._before = carried(record)

    def _due_again(self, last: PreferencesRead | None, record: ShopperMemory | None) -> bool:
        """Whether a turn that is not a chat's first asks Zory: never asked, or
        a forget waits to be told - at most every `retry_read_after_s` after
        Zory did not answer."""
        if last is None:
            return True
        failed = last.failed_time
        if failed is not None:
            return datetime.now(UTC) - failed >= self._retry_after
        return last.eligible and record is not None and record.forget_to_share is not None

    async def _read_zory(
        self,
        sessions: SessionStore,
        store_id: int,
        session_id: str,
        shopper: ShopperCredentials,
        last: PreferencesRead | None,
    ) -> None:
        self._read = None
        kept = await self._client.read(shopper)
        read_time = _zory_time(kept.read_at) if kept is not None else None
        if kept is not None and not kept.eligible:
            await self._not_kept(sessions, store_id, session_id)
            return
        if kept is None or kept.read_at is None or read_time is None or kept.person_ref is None:
            await self._failed(store_id, session_id, last)
            return
        read_at, person_ref = kept.read_at, kept.person_ref
        # When they asked Zory to forget is compared with when this store's
        # record says each thing was said: both servers keep their clocks by
        # the network time service, closer than a round trip could tell.
        if kept.forgotten_at is not None:
            last_time = last.read_time if last is not None and last.eligible else None
            if last_time is None or last_time < kept.forgotten_at:
                await _forget_here(sessions, store_id, session_id, kept.forgotten_at)
        record = await sessions.shopper_memory(store_id, session_id)
        waiting = record.forget_to_share if record is not None else None
        if waiting is not None and not (
            kept.forgotten_at is not None and kept.forgotten_at >= waiting
        ):
            # Their forget here came after Zory's copy last heard of one: it
            # forgets too, and this store's record - holding only what came
            # after - is saved afresh on the next save.
            await self._share_forget(
                sessions, store_id, session_id, shopper, person_ref, waiting, last
            )
            return
        if waiting is not None:
            await _forget_shared(sessions, store_id, session_id, waiting)
        await self._join(sessions, store_id, session_id, kept, read_at, person_ref)

    async def _join(
        self,
        sessions: SessionStore,
        store_id: int,
        session_id: str,
        kept: KeptPreferences,
        read_at: str,
        person_ref: str,
    ) -> None:
        """Bring what Zory keeps into this store's record, newest winning, and
        keep for saving the sections where this store is ahead."""
        record = await sessions.shopper_memory(store_id, session_id)
        joined, ahead = with_newest(record, kept.sections, kept.section_times)
        if kept.sections and joined is not None and joined != record:
            await sessions.change_shopper_memory(
                store_id,
                session_id,
                lambda current: with_newest(current, kept.sections, kept.section_times)[0]
                or ShopperMemory(),
            )
            logger.info(
                "shopper_preferences_applied", store_id=store_id, sections=sorted(kept.sections)
            )
        known = dict(kept.sections)
        if ahead:
            now = carried(await sessions.shopper_memory(store_id, session_id))
            sections = {
                name: PendingSection(
                    value=now[name], at=at.isoformat(), base=kept.sections[name], has_base=True
                )
                for name, at in ahead.items()
                if now.get(name) != kept.sections[name]
            }
            if sections:
                await self._pending.add(person_ref, read_at, sections)
                known |= {name: section.value for name, section in sections.items()}
                logger.info(
                    "shopper_preferences_waiting", store_id=store_id, sections=sorted(sections)
                )
        self._read = PreferencesRead(read_at=read_at, person_ref=person_ref, known=known)
        await self._reads.keep(store_id, session_id, self._read)

    async def _not_kept(self, sessions: SessionStore, store_id: int, session_id: str) -> None:
        """Zory keeps nothing for this shopper - nor is there anything of
        theirs for it to forget."""
        await self._reads.keep(store_id, session_id, PreferencesRead(eligible=False))
        record = await sessions.shopper_memory(store_id, session_id)
        if record is not None and record.forget_to_share is not None:
            await _forget_shared(sessions, store_id, session_id, record.forget_to_share)

    async def _failed(self, store_id: int, session_id: str, last: PreferencesRead | None) -> None:
        """Zory did not answer: nothing is saved until it does, and a later
        turn asks again. The last good read is kept for when it last was."""
        failed_at = datetime.now(UTC).isoformat()
        marked = (
            last.model_copy(update={"failed_at": failed_at})
            if last is not None
            else PreferencesRead(failed_at=failed_at)
        )
        await self._reads.keep(store_id, session_id, marked)
        logger.info("shopper_preferences_retry_later", store_id=store_id)

    async def _share_forget(
        self,
        sessions: SessionStore,
        store_id: int,
        session_id: str,
        shopper: ShopperCredentials,
        person_ref: str,
        waiting: datetime,
        last: PreferencesRead | None,
    ) -> bool:
        """Tell Zory to forget them, dropping what waits to be saved. Read as
        of the ask, with nothing held, the next save starts their copy afresh
        from this store's record. Not answered, it is asked again later."""
        await self._pending.drop(person_ref)
        forgotten_at = await self._client.forget(shopper)
        if forgotten_at is None:
            self._read = None
            await self._failed(store_id, session_id, last)
            return False
        await _forget_shared(sessions, store_id, session_id, waiting)
        self._read = PreferencesRead(read_at=forgotten_at.isoformat(), person_ref=person_ref)
        await self._reads.keep(store_id, session_id, self._read)
        logger.info("shopper_preferences_forgotten", store_id=store_id)
        return True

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
        if record is not None and record.forget_to_share is not None:
            await self._share_forget(
                sessions,
                store_id,
                session_id,
                shopper,
                read.person_ref,
                record.forget_to_share,
                read,
            )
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
        if not sections or read.read_at is None:
            return
        await self._pending.add(read.person_ref, read.read_at, sections)
        # From now on these are what Zory will hold: the next turn sends only
        # what changes again, and seeds nothing twice.
        self._read = read.model_copy(
            update={"known": {**read.known, **{n: s.value for n, s in sections.items()}}}
        )
        await self._reads.keep(store_id, session_id, self._read)
        logger.info("shopper_preferences_waiting", store_id=store_id, sections=sorted(sections))


async def _forget_here(
    sessions: SessionStore, store_id: int, session_id: str, forgotten_at: datetime
) -> None:
    """Drop from this store's record what it holds from before they asked, in
    another store, to forget everything - and count one more forget when
    anything went, so every chat of theirs here clears its own copy as it next
    loads (`AgentStateV1.forgets_seen`). When they asked is kept, so nothing
    from before it - a guest's words at sign-in - is brought in later."""
    went = False

    def forgotten(current: ShopperMemory | None) -> ShopperMemory:
        nonlocal went
        cut, went = forgotten_before(current, forgotten_at)
        if cut is None:
            return ShopperMemory(forgotten_at=forgotten_at)
        return cut.model_copy(update={"forgets": cut.forgets + 1}) if went else cut

    await sessions.change_shopper_memory(store_id, session_id, forgotten)
    logger.info("shopper_preferences_forgotten_elsewhere", store_id=store_id, dropped=went)


async def _forget_shared(
    sessions: SessionStore, store_id: int, session_id: str, waiting: datetime
) -> None:
    """The forget that waited is told (or had nothing to tell): no longer
    waiting - unless a newer one has come since."""

    def shared(current: ShopperMemory | None) -> ShopperMemory:
        current = current or ShopperMemory()
        if current.forget_to_share is not None and current.forget_to_share <= waiting:
            return current.model_copy(update={"forget_to_share": None})
        return current

    await sessions.change_shopper_memory(store_id, session_id, shared)


def _zory_time(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _section(key: str) -> str | None:
    """The section Zory keeps a thing in; None for a thing kept here alone (a
    delivery note)."""
    if key == FIRST_NAME_KEY:
        return "first_name"
    head, _, rest = key.partition(":")
    if head in ("color", "style", "material"):
        return "taste"
    if head == "note":
        return None if rest.partition(":")[0] in NOTE_TOPICS_KEPT_HERE else "notes"
    return {"size": "sizes", "room": "rooms"}.get(head)


def _alike(mine: Any, theirs: Any) -> bool:
    """The same thing in both: a room by what travels of it, a note by its
    words, anything else by value."""
    if isinstance(mine, RememberedRoom) and isinstance(theirs, RememberedRoom):
        fields = set(ROOM_FIELDS_KEPT_HERE)
        return mine.model_dump(exclude=fields) == theirs.model_dump(exclude=fields)
    if isinstance(mine, ShopperNote) and isinstance(theirs, ShopperNote):
        return mine.key() == theirs.key()
    return bool(mine == theirs)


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
