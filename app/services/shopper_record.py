"""What a shopper told us in this store, carried into their next chat
(docs/same-store-memory-plan.md, step 1).

Three pure steps, deterministic and never fatal:

- `turn_changes`: what one committed turn changed of what is remembered - the
  taste they said, the sizes they gave per kind, their rooms. Only changes,
  never the whole state, so an old chat reopened cannot put back a taste the
  shopper has since changed in another.
- `applied`: a record with those changes written in, newest winning field by
  field.
- `starting_chat`: a new chat holding the record - their taste, sizes, notes
  about their home and first name in its own state, so searches lean on them
  from the first message, and the whole record as `from_before` for every
  agent to read.

Every thing a record holds carries when it was last said (`ShopperMemory.
said_at`), and a thing taken back keeps when it was. So when two records meet
- a guest's and their account's when they sign in (`merged_memory`), the
account's and the chat they brought (`joined_chat`), this store's and the copy
Zory keeps for every store (`services/cross_store_preferences.py`) - the
newest word wins, thing by thing, and anything said before a forget on the
other side stays out (`forgotten_before`). Only what they said or did is ever
kept: a room's palette is Nora's design for that room, never their taste.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.schemas.acquisition import BundleAcquisition
from app.schemas.agent_state import (
    MAX_NOTES,
    MAX_REMEMBERED_BUDGETS,
    MAX_REMEMBERED_DESIGN,
    MAX_REMEMBERED_ROOMS,
    MAX_REMEMBERED_SIZES,
    MAX_REMEMBERED_TASTE,
    MAX_TAKEN_BACK,
    AgentStateV1,
    ChatSignal,
    CustomerPreferenceState,
    RememberedKindBudget,
    RememberedRoom,
    RoomProjectState,
    SavedMeasurements,
    ShopperMemory,
    ShopperNote,
)
from app.schemas.query import ConstraintStrength, SemanticPreference
from app.services.agent_state import forgotten_elsewhere, room_key
from app.services.room_cart import room_words
from app.taxonomy.attributes import AttributeFamily

TASTE_LISTS: tuple[tuple[str, str, AttributeFamily], ...] = (
    ("colours", "avoid_colours", AttributeFamily.COLOR),
    ("styles", "avoid_styles", AttributeFamily.STYLE),
    ("materials", "avoid_materials", AttributeFamily.MATERIAL),
)
"""Each taste family: the record's liked list, its avoided list, and the
family its likes are stored under in the chat's preferences."""

_ROOM_FIELDS = tuple(name for name in RememberedRoom.model_fields if name != "room")

MAX_ROOM_WORDS_KEPT = 60
"""A room's words as the record names it - a room is named, never described."""


@dataclass(frozen=True, slots=True)
class TasteChange:
    liked: str
    avoided: str
    newly_liked: tuple[str, ...]
    newly_avoided: tuple[str, ...]
    gone: frozenset[str]
    """Values no longer liked or avoided in this chat - forgotten, or moved
    to the other list."""


@dataclass(frozen=True, slots=True)
class RoomChange:
    room: str
    fields: dict[str, Any]
    """Only the fields this turn changed, as `RememberedRoom` holds them."""


@dataclass(frozen=True, slots=True)
class MemoryChanges:
    forgets: int = 0
    """How many times they asked, this turn, that we forget what we know of
    them: the record starts over, holding only what this turn said after."""
    chat_forgets: int = 0
    """The forgets this chat has seen. A record that counts fewer missed one -
    its write failed, or it expired - and is forgotten now, so "forgotten" is
    never only said."""
    taste: tuple[TasteChange, ...] = ()
    sizes_given: tuple[SavedMeasurements, ...] = ()
    sizes_dropped: tuple[str, ...] = ()
    budgets_given: tuple[RememberedKindBudget, ...] = ()
    budgets_dropped: tuple[str, ...] = ()
    """Budgets given or changed for a kind, and kinds whose budget they
    dropped - kept to be said back, never applied in a later chat."""
    rooms: tuple[RoomChange, ...] = ()
    notes_added: tuple[ShopperNote, ...] = ()
    notes_gone: frozenset[tuple[str, str]] = frozenset()
    first_name: tuple[str | None] | None = None
    """Set when their first name changed this turn: the new one, or None when
    they asked us to forget it."""
    events: tuple[ChatSignal, ...] = ()
    """Signals this turn added - kept with their memory for phase 2."""

    @property
    def forget_all(self) -> bool:
        return self.forgets > 0

    @property
    def empty(self) -> bool:
        """Nothing to write. A chat that ever forgot always checks its record
        caught up."""
        return not (
            self.forgets
            or self.chat_forgets
            or self.taste
            or self.sizes_given
            or self.sizes_dropped
            or self.budgets_given
            or self.budgets_dropped
            or self.rooms
            or self.notes_added
            or self.notes_gone
            or self.first_name is not None
            or self.events
        )


def turn_changes(before: AgentStateV1, after: AgentStateV1) -> MemoryChanges:
    """What this turn changed of what a shopper's record keeps."""
    sizes_given, sizes_dropped = _size_changes(before, after)
    budgets_given, budgets_dropped = _budget_changes(before, after)
    was, now = before.customer_preferences, after.customer_preferences
    had = {n.key() for n in was.notes}
    has = {n.key() for n in now.notes}
    return MemoryChanges(
        forgets=max(0, after.memory_forgotten - before.memory_forgotten),
        chat_forgets=after.forgets_seen,
        taste=_taste_changes(was, now),
        sizes_given=sizes_given,
        sizes_dropped=sizes_dropped,
        budgets_given=budgets_given,
        budgets_dropped=budgets_dropped,
        rooms=_room_changes(before, after),
        notes_added=tuple(n for n in now.notes if n.key() not in had),
        notes_gone=frozenset(had - has),
        first_name=(now.first_name,) if now.first_name != was.first_name else None,
        events=tuple(_as_event(s) for s in after.signals if s not in before.signals),
    )


def applied(
    record: ShopperMemory | None,
    changes: MemoryChanges,
    *,
    events_kept: int = 50,
    now: datetime | None = None,
) -> ShopperMemory:
    """`record` with `changes` written in: newest wins, each list capped to
    its newest values so the record never grows with use. Each thing the turn
    said or took back is stamped `now`."""
    now = now or datetime.now(UTC)
    counted = record.forgets if record is not None else 0
    forgot = bool(changes.forgets or changes.chat_forgets > counted)
    if forgot:
        # Everything goes but the count of forgets, which tells their other
        # chats to forget their own copies too - counted as this chat counts
        # them, so the two never drift apart - and when, which keeps anything
        # from before it out of this record, and is told to Zory's copy.
        base = ShopperMemory(
            forgets=max(counted + changes.forgets, changes.chat_forgets),
            forgotten_at=now,
            forget_to_share=now,
        )
    else:
        base = record or ShopperMemory()
    written = _written(base, changes, events_kept)
    return _stamped(base, written, changes, now, forgot=forgot)


def _written(base: ShopperMemory, changes: MemoryChanges, events_kept: int) -> ShopperMemory:
    fields: dict[str, Any] = {}
    for taste in changes.taste:
        drop = taste.gone | set(taste.newly_liked) | set(taste.newly_avoided)
        liked = [v for v in getattr(base, taste.liked) if v not in drop]
        avoided = [v for v in getattr(base, taste.avoided) if v not in drop]
        fields[taste.liked] = _newest((*liked, *taste.newly_liked), MAX_REMEMBERED_TASTE)
        fields[taste.avoided] = _newest((*avoided, *taste.newly_avoided), MAX_REMEMBERED_TASTE)
    if changes.sizes_given or changes.sizes_dropped:
        replaced = {s.commerce_subcategory for s in changes.sizes_given} | set(
            changes.sizes_dropped
        )
        kept = tuple(s for s in base.sizes if s.commerce_subcategory not in replaced)
        fields["sizes"] = (*kept, *changes.sizes_given)[-MAX_REMEMBERED_SIZES:]
    if changes.budgets_given or changes.budgets_dropped:
        replaced = {b.kind for b in changes.budgets_given} | set(changes.budgets_dropped)
        kept_budgets = tuple(b for b in base.budgets if b.kind not in replaced)
        fields["budgets"] = (*kept_budgets, *changes.budgets_given)[-MAX_REMEMBERED_BUDGETS:]
    if changes.rooms:
        rooms = list(base.rooms)
        for change in changes.rooms:
            key = room_key(change.room)
            earlier = next((r for r in rooms if room_key(r.room) == key), None)
            rooms = [r for r in rooms if room_key(r.room) != key]
            kept_fields = earlier.model_dump() if earlier is not None else {}
            rooms.append(RememberedRoom(**{**kept_fields, **change.fields, "room": change.room}))
        fields["rooms"] = tuple(rooms[-MAX_REMEMBERED_ROOMS:])
    if changes.notes_added or changes.notes_gone:
        added = {n.key() for n in changes.notes_added}
        notes = [n for n in base.notes if n.key() not in changes.notes_gone | added]
        fields["notes"] = tuple([*notes, *changes.notes_added][-MAX_NOTES:])
    if changes.first_name is not None:
        fields["first_name"] = changes.first_name[0]
    if changes.events:
        fields["events"] = (*base.events, *changes.events)[-events_kept:]
    return base.model_copy(update=fields) if fields else base


def _stamped(
    base: ShopperMemory,
    written: ShopperMemory,
    changes: MemoryChanges,
    now: datetime,
    *,
    forgot: bool,
) -> ShopperMemory:
    """`written` with the time of each thing this turn said or took back. What
    a forget took is covered by its own time (`forgotten_at`)."""
    said: set[str] = set()
    taken_back: set[str] = set()
    families = {liked: family for liked, _, family in TASTE_LISTS}
    for taste in changes.taste:
        family = families[taste.liked]
        said |= {taste_key(family, v) for v in (*taste.newly_liked, *taste.newly_avoided)}
        taken_back |= {taste_key(family, v) for v in taste.gone}
    said |= {size_key(s.commerce_subcategory) for s in changes.sizes_given}
    taken_back |= {size_key(kind) for kind in changes.sizes_dropped}
    said |= {budget_key(b.kind) for b in changes.budgets_given}
    taken_back |= {budget_key(kind) for kind in changes.budgets_dropped}
    said |= {room_told_key(change.room) for change in changes.rooms}
    said |= {note_key(n) for n in changes.notes_added}
    taken_back |= {_note_key_of(topic, words) for topic, words in changes.notes_gone}
    if changes.first_name is not None:
        (said if changes.first_name[0] else taken_back).add(FIRST_NAME_KEY)
    if forgot:
        taken_back = set()
    if not (said or taken_back):
        return written
    held = told_of(written)
    times = {key: at for key, at in base.said_at.items() if key in held}
    times |= {key: now for key in said if key in held}
    gone = {**taken_back_of(base), **dict.fromkeys(taken_back, now)}
    return written.model_copy(update={"said_at": _times_kept(times, gone, held)})


def _times_kept(
    held_times: Mapping[str, datetime],
    gone: Mapping[str, datetime],
    held: Mapping[str, Told],
) -> dict[str, datetime]:
    """The times worth keeping: of each thing held, and of the newest things
    taken back. A thing that only fell off a full list keeps no time."""
    kept = {key: at for key, at in held_times.items() if key in held}
    taken = sorted(
        ((at, key) for key, at in gone.items() if key not in held), key=lambda pair: pair[0]
    )
    return kept | {key: at for at, key in taken[-MAX_TAKEN_BACK:]}


def starting_chat(state: AgentStateV1, record: ShopperMemory | None) -> AgentStateV1:
    """A new chat holding what its shopper told us before: their taste and
    sizes in its own state, the whole record as `from_before`. Unchanged when
    there is nothing remembered."""
    if record is None:
        return state
    if record.remembers_nothing:
        # Only a count of forgets: nothing to start with, but the count is
        # this chat's, so an older forget is never applied to it later.
        return (
            state.model_copy(update={"forgets_seen": record.forgets}) if record.forgets else state
        )
    own = state.customer_preferences
    present = {(p.family, p.canonical_value or p.raw_value) for p in own.semantic_preferences}
    likes = tuple(
        SemanticPreference(
            family=family,
            raw_value=value,
            canonical_value=value,
            strength=ConstraintStrength.PREFERRED,
        )
        for liked, _, family in TASTE_LISTS
        for value in getattr(record, liked)
        if (family, value) not in present
    )
    kinds = {s.commerce_subcategory for s in own.measurements_by_type}

    def avoided(
        family: AttributeFamily, own_values: tuple[str, ...], remembered: tuple[str, ...]
    ) -> tuple[str, ...]:
        # Within one family only: Gold the colour liked says nothing of Gold
        # the material avoided.
        liked = {
            p.canonical_value or p.raw_value
            for p in (*own.semantic_preferences, *likes)
            if p.family is family
        }
        return tuple(v for v in dict.fromkeys((*own_values, *remembered)) if v not in liked)

    noted = {n.key() for n in own.notes}
    preferences = CustomerPreferenceState.model_validate(
        {
            **dict(own),
            "semantic_preferences": (*own.semantic_preferences, *likes),
            "measurements_by_type": (
                *own.measurements_by_type,
                *(
                    sized
                    for s in record.sizes
                    if s.commerce_subcategory not in kinds and (sized := sizes_only(s)) is not None
                ),
            ),
            "avoid_colours": avoided(
                AttributeFamily.COLOR, own.avoid_colours, record.avoid_colours
            ),
            "avoid_styles": avoided(AttributeFamily.STYLE, own.avoid_styles, record.avoid_styles),
            "avoid_materials": avoided(
                AttributeFamily.MATERIAL, own.avoid_materials, record.avoid_materials
            ),
            "notes": (*(n for n in record.notes if n.key() not in noted), *own.notes)[-MAX_NOTES:],
            "first_name": own.first_name or record.first_name,
        }
    )
    return state.model_copy(
        update={
            "customer_preferences": preferences,
            # The signals kept for analytics are never read by a later chat.
            "from_before": as_known(record),
            "forgets_seen": record.forgets,
        }
    )


def with_forgets_applied(
    state: AgentStateV1, record: ShopperMemory | None, shopper: str | None = None
) -> AgentStateV1:
    """A chat that is not new, having forgotten its own copy of what they told
    us when they asked another chat to forget everything since it last saw
    their record. A chat that now belongs to another shopper - a guest's,
    brought into an account at sign-in - counts from that shopper's record
    instead, wiping nothing. Unchanged otherwise."""
    counted = record.forgets if record is not None else 0
    moved = state.forgets_seen_by is not None and state.forgets_seen_by != shopper
    if moved or (shopper is not None and state.forgets_seen_by is None and not counted):
        return state.model_copy(update={"forgets_seen": counted, "forgets_seen_by": shopper})
    if counted <= state.forgets_seen:
        return state
    return forgotten_elsewhere(state, counted).model_copy(update={"forgets_seen_by": shopper})


def merged_memory(
    account: ShopperMemory | None, guest: ShopperMemory, *, events_kept: int = 50
) -> ShopperMemory:
    """The account's record and the guest's, joined when they sign in.

    The newest word wins, thing by thing - a tie to the guest, whose words are
    the chat they bring; a thing with no time counts as the older. Anything
    one side said before the other side's last forget stays out. A guest's
    forget newer than the account's forgets the account's own copy too: here,
    in its other chats (`forgets`, counted once more when anything went) and,
    on their next turn that carries their sign-in, in Zory's (`forget_to_share`).
    """
    base = account or ShopperMemory()
    account_forgot, guest_forgot = base.forgotten_at, guest.forgotten_at
    account_side = _after(told_of(base), taken_back_of(base), guest_forgot)
    guest_side = _after(told_of(guest), taken_back_of(guest), account_forgot)
    went = len(account_side[0]) < len(told_of(base))
    told, gone = newest_of(account_side, guest_side)
    guest_forgot_last = guest_forgot is not None and (
        account_forgot is None or guest_forgot > account_forgot
    )
    events = {
        *(e for e in base.events if not _before(e.at, guest_forgot)),
        *(e for e in guest.events if not _before(e.at, account_forgot)),
    }
    return record_with(
        base,
        told,
        gone,
        # The same person's signals, in the order they happened.
        events=tuple(sorted(events, key=lambda e: e.at)[-events_kept:]),
        forgets=base.forgets + 1 if went else base.forgets,
        forgotten_at=_latest(account_forgot, guest_forgot),
        forget_to_share=(
            _latest(base.forget_to_share, guest_forgot)
            if guest_forgot_last
            else base.forget_to_share
        ),
    )


def forgotten_before(
    record: ShopperMemory | None, cutoff: datetime, *, untimed: bool = True
) -> tuple[ShopperMemory | None, bool]:
    """`record` without anything said before `cutoff` - a forget asked where
    it had not heard of it - and whether anything it held went. A thing with
    no time counts as said before it, unless `untimed` is False. The forget's
    time is kept, so nothing from before it is brought in later."""
    if record is None:
        return None, False
    told = told_of(record)
    kept, gone = _after(told, taken_back_of(record), cutoff, untimed=untimed)
    forgotten = record_with(
        record,
        kept,
        gone,
        events=tuple(e for e in record.events if not _before(e.at, cutoff, untimed=untimed)),
        forgotten_at=_latest(record.forgotten_at, cutoff),
    )
    return forgotten, len(kept) < len(told)


def joined_chat(
    state: AgentStateV1,
    record: ShopperMemory | None,
    guest: ShopperMemory | None,
    *,
    shopper: str,
    guest_shopper: str,
) -> AgentStateV1:
    """A chat a guest brought into their account at sign-in, joined with what
    the account knows - as a new chat starts holding it.

    The newest word wins between this chat's taste, sizes, notes and name and
    the account's record, thing by thing (a tie to this chat); when this chat
    said each comes from the guest's record. Anything it said before the
    account's last forget goes, with its signals. Raw words never mapped onto
    the vocabulary, and the room it is working on, stay as they are. What the
    account knew from before becomes `from_before`, and when it brought
    anything this chat did not know, the next reply welcomes them back. Their
    forgets are counted from the account's record from now on: one asked
    before this chat came is never applied to it whole."""
    record = record or ShopperMemory()
    cutoff = record.forgotten_at
    own = _chat_told(state, guest)
    kept_own = {k: t for k, t in own.items() if not _before(t.at, cutoff)}
    told, _ = newest_of((told_of(record), taken_back_of(record)), (kept_own, {}))
    from_before, brought = _known_from_before(state, record, own)
    return state.model_copy(
        update={
            "customer_preferences": _preferences_holding(state.customer_preferences, told),
            "signals": tuple(s for s in state.signals if not _before(s.at, cutoff)),
            "from_before": from_before,
            "forgets_seen": record.forgets,
            "forgets_seen_by": shopper,
            "signed_in_from": guest_shopper,
            "welcome_back": state.welcome_back or brought,
        }
    )


def as_known(record: ShopperMemory) -> ShopperMemory:
    """A record as a chat keeps it in `from_before`: what they told us, without
    the signals kept for analytics or the times of each thing."""
    return record.model_copy(
        update={"events": (), "said_at": {}, "forgotten_at": None, "forget_to_share": None}
    )


# ── each thing a record holds, and when it was said ────────────────────────

FIRST_NAME_KEY = "first_name"
_TASTE_FAMILIES = frozenset(family.value for _, _, family in TASTE_LISTS)
_EARLIEST = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Told:
    """One thing a record holds: what it is now - ("liked" | "avoided", value)
    for a taste, the size, room or note, the name - when it was said (None:
    kept before times were), and its place in its list."""

    value: Any
    at: datetime | None
    place: int = 0


Side = tuple[Mapping[str, Told], Mapping[str, datetime]]
"""A record's things, and what it took back, each by `told_key`."""


def taste_key(family: AttributeFamily, value: str) -> str:
    return f"{family.value}:{value}"


def size_key(kind: str) -> str:
    return f"size:{kind}"


def budget_key(kind: str) -> str:
    return f"budget:{kind}"


def room_told_key(words: str) -> str:
    return f"room:{room_key(words)}"


def note_key(note: ShopperNote) -> str:
    return _note_key_of(*note.key())


def _note_key_of(topic: str, words: str) -> str:
    return f"note:{topic}:{words}"


def told_of(record: ShopperMemory | None) -> dict[str, Told]:
    """Each thing `record` holds, by what it is about."""
    if record is None:
        return {}
    said = record.said_at
    told: dict[str, Told] = {}

    def put(key: str, value: Any, place: int) -> None:
        told[key] = Told(value, said.get(key), place)

    for liked, avoided, family in TASTE_LISTS:
        for side, name in (("liked", liked), ("avoided", avoided)):
            for place, value in enumerate(getattr(record, name)):
                put(taste_key(family, value), (side, value), place)
    for place, size in enumerate(record.sizes):
        put(size_key(size.commerce_subcategory), size, place)
    for place, budget in enumerate(record.budgets):
        put(budget_key(budget.kind), budget, place)
    for place, room in enumerate(record.rooms):
        put(room_told_key(room.room), room, place)
    for place, note in enumerate(record.notes):
        put(note_key(note), note, place)
    if record.first_name:
        put(FIRST_NAME_KEY, record.first_name, 0)
    return told


def taken_back_of(record: ShopperMemory | None) -> dict[str, datetime]:
    """When each thing `record` no longer holds was taken back."""
    if record is None:
        return {}
    held = told_of(record)
    return {key: at for key, at in record.said_at.items() if key not in held}


def record_with(
    base: ShopperMemory,
    told: Mapping[str, Told],
    gone: Mapping[str, datetime],
    **update: Any,
) -> ShopperMemory:
    """`base` holding exactly `told` - each list in the order things were said,
    newest last, capped to its newest - and the newest of `gone` as taken
    back. Times are kept only for what is held and what was taken back."""
    ordered = sorted(told.items(), key=lambda item: _order(item[1]))
    fields: dict[str, Any] = {}
    held: dict[str, Told] = {}
    for liked, avoided, family in TASTE_LISTS:
        prefix = f"{family.value}:"
        for side, name in (("liked", liked), ("avoided", avoided)):
            chosen = [
                (key, t) for key, t in ordered if key.startswith(prefix) and t.value[0] == side
            ][-MAX_REMEMBERED_TASTE:]
            fields[name] = tuple(t.value[1] for _, t in chosen)
            held.update(chosen)
    for prefix, name, limit in (
        ("size:", "sizes", MAX_REMEMBERED_SIZES),
        ("budget:", "budgets", MAX_REMEMBERED_BUDGETS),
        ("room:", "rooms", MAX_REMEMBERED_ROOMS),
        ("note:", "notes", MAX_NOTES),
    ):
        chosen = [(key, t) for key, t in ordered if key.startswith(prefix)][-limit:]
        fields[name] = tuple(t.value for _, t in chosen)
        held.update(chosen)
    first_name = told.get(FIRST_NAME_KEY)
    fields["first_name"] = first_name.value if first_name is not None else None
    if first_name is not None:
        held[FIRST_NAME_KEY] = first_name
    times = {key: t.at for key, t in held.items() if t.at is not None}
    fields["said_at"] = _times_kept(times, gone, held)
    return base.model_copy(update={**fields, **update})


def newest_of(first: Side, second: Side) -> tuple[dict[str, Told], dict[str, datetime]]:
    """Two records' things, the newest word winning thing by thing: a thing one
    side holds and the other took back later stays out, and the other way
    round. A tie goes to `second`; a thing with no time loses to one with."""
    told_a, gone_a = first
    told_b, gone_b = second
    told: dict[str, Told] = {}
    gone: dict[str, datetime] = {}
    for key in dict.fromkeys((*told_a, *gone_a, *told_b, *gone_b)):
        in_a = key in told_a or key in gone_a
        in_b = key in told_b or key in gone_b
        a_at = told_a[key].at if key in told_a else gone_a.get(key)
        b_at = told_b[key].at if key in told_b else gone_b.get(key)
        a_wins = in_a and (not in_b or _later(a_at, b_at))
        held, taken = (told_a, gone_a) if a_wins else (told_b, gone_b)
        if key in held:
            told[key] = held[key]
        else:
            gone[key] = taken[key]
    return told, gone


def _after(
    told: Mapping[str, Told],
    gone: Mapping[str, datetime],
    cutoff: datetime | None,
    *,
    untimed: bool = True,
) -> tuple[dict[str, Told], dict[str, datetime]]:
    """A side without what it said, or took back, before `cutoff`."""
    if cutoff is None:
        return dict(told), dict(gone)
    return (
        {key: t for key, t in told.items() if not _before(t.at, cutoff, untimed=untimed)},
        {key: at for key, at in gone.items() if at >= cutoff},
    )


def _before(at: datetime | None, cutoff: datetime | None, *, untimed: bool = True) -> bool:
    """Whether something said at `at` came before `cutoff`: never without a
    cutoff; always, when it has no time and `untimed`."""
    if cutoff is None:
        return False
    if at is None:
        return untimed
    return at < cutoff


def _later(at: datetime | None, other: datetime | None) -> bool:
    return at is not None and (other is None or at > other)


def _latest(*times: datetime | None) -> datetime | None:
    known = [t for t in times if t is not None]
    return max(known) if known else None


def _order(told: Told) -> tuple[bool, datetime, int]:
    """Untimed things first, in their places; then by when they were said."""
    return (told.at is not None, told.at or _EARLIEST, told.place)


def _same(a: Any, b: Any) -> bool:
    """The same thing said: a note by its words, anything else by value."""
    if isinstance(a, ShopperNote) and isinstance(b, ShopperNote):
        return a.key() == b.key()
    return bool(a == b)


def _chat_told(state: AgentStateV1, guest: ShopperMemory | None) -> dict[str, Told]:
    """What this chat holds of what a record keeps, each with when the guest's
    record says it was said - only where it holds the same."""
    preferences = state.customer_preferences
    from_guest = told_of(guest)
    told: dict[str, Told] = {}

    def put(key: str, value: Any, place: int) -> None:
        theirs = from_guest.get(key)
        at = theirs.at if theirs is not None and _same(theirs.value, value) else None
        told[key] = Told(value, at, place)

    for _, avoided, family in TASTE_LISTS:
        for place, value in enumerate(_liked(preferences, family)):
            put(taste_key(family, value), ("liked", value), place)
        for place, value in enumerate(getattr(preferences, avoided)):
            put(taste_key(family, value), ("avoided", value), place)
    for place, size in enumerate(_sizes_by_kind(preferences).values()):
        put(size_key(size.commerce_subcategory), size, place)
    for place, budget in enumerate(_budgets_by_kind(preferences).values()):
        put(budget_key(budget.kind), budget, place)
    for place, note in enumerate(preferences.notes):
        put(note_key(note), note, place)
    if preferences.first_name:
        put(FIRST_NAME_KEY, preferences.first_name, 0)
    return told


def _preferences_holding(
    own: CustomerPreferenceState, told: Mapping[str, Told]
) -> CustomerPreferenceState:
    """This chat's preferences holding exactly the taste, sizes, notes and name
    in `told`: what it keeps stays where it was, what joins comes after. Raw
    words never mapped onto the vocabulary stay."""
    ordered = [(key, t) for key, t in sorted(told.items(), key=lambda item: _order(item[1]))]
    liked = {
        key
        for key, t in ordered
        if key.split(":", 1)[0] in _TASTE_FAMILIES and t.value[0] == "liked"
    }
    kept = [
        p
        for p in own.semantic_preferences
        if not (
            p.canonical_value
            and p.family.value in _TASTE_FAMILIES
            and taste_key(p.family, p.canonical_value) not in liked
        )
    ]
    present = {taste_key(p.family, p.canonical_value) for p in kept if p.canonical_value}
    families = {family.value: family for _, _, family in TASTE_LISTS}
    joining = tuple(
        SemanticPreference(
            family=families[key.split(":", 1)[0]],
            raw_value=t.value[1],
            canonical_value=t.value[1],
            strength=ConstraintStrength.PREFERRED,
        )
        for key, t in ordered
        if key in liked and key not in present
    )
    fields: dict[str, Any] = {"semantic_preferences": (*kept, *joining)}
    for _, avoided, family in TASTE_LISTS:
        now = [
            t.value[1]
            for key, t in ordered
            if key.startswith(f"{family.value}:") and t.value[0] == "avoided"
        ]
        fields[avoided] = (
            *(v for v in getattr(own, avoided) if v in now),
            *(v for v in now if v not in getattr(own, avoided)),
        )
    sizes = {key: t.value for key, t in ordered if key.startswith("size:")}
    own_kinds = [size_key(s.commerce_subcategory) for s in own.measurements_by_type]
    fields["measurements_by_type"] = _with_chat_budgets(
        (
            *(sizes[key] for key in own_kinds if key in sizes),
            *(size for key, size in sizes.items() if key not in own_kinds),
        ),
        own,
        told,
    )
    notes = {key: t.value for key, t in ordered if key.startswith("note:")}
    own_notes = [note_key(n) for n in own.notes]
    fields["notes"] = (
        *(notes[key] for key in own_notes if key in notes),
        *(note for key, note in notes.items() if key not in own_notes),
    )[-MAX_NOTES:]
    first_name = told.get(FIRST_NAME_KEY)
    fields["first_name"] = first_name.value if first_name is not None else None
    return CustomerPreferenceState.model_validate({**dict(own), **fields})


def _with_chat_budgets(
    sizes: tuple[SavedMeasurements, ...],
    own: CustomerPreferenceState,
    told: Mapping[str, Told],
) -> tuple[SavedMeasurements, ...]:
    """The sizes joined at sign-in, each kind keeping the budget this chat gave
    it - only where that budget survived the join (`told`: the newest word
    wins, nothing from before a forget) - and never a size of this chat's that
    did not."""
    budgets = {
        kind: budget
        for kind, budget in _budgets_by_kind(own).items()
        if (kept := told.get(budget_key(kind))) is not None and _same(kept.value, budget)
    }
    strengths = {s.commerce_subcategory: s for s in own.measurements_by_type}

    def priced(kind: str) -> dict[str, Any]:
        return {
            "price": budgets[kind].budget,
            "price_min_strength": strengths[kind].price_min_strength,
            "price_max_strength": strengths[kind].price_max_strength,
        }

    kept_sizes = tuple(
        size.model_copy(update=priced(size.commerce_subcategory))
        if size.commerce_subcategory in budgets
        else size
        for size in sizes
    )
    sized = {s.commerce_subcategory for s in sizes}
    return (
        *kept_sizes,
        *(
            SavedMeasurements(commerce_subcategory=kind, **priced(kind))
            for kind in budgets
            if kind not in sized
        ),
    )


def _known_from_before(
    state: AgentStateV1, record: ShopperMemory, own: Mapping[str, Told]
) -> tuple[ShopperMemory | None, bool]:
    """What the account knew from before this chat, as `from_before` - its
    record without what is only this chat's own - and whether it holds
    anything this chat did not know from before."""
    earlier = told_of(state.from_before)
    this_chats = {
        key: t.value
        for key, t in own.items()
        if not (key in earlier and _same(earlier[key].value, t.value))
    }
    room = state.room_project
    if room is not None and (room.room_kind or room.room_type):
        chat_room = room_told_key(room_name(room))
        if chat_room not in earlier:
            this_chats[chat_room] = None
    known = {
        key: t
        for key, t in told_of(record).items()
        if not (key in this_chats and (key.startswith("room:") or _same(this_chats[key], t.value)))
    }
    brought = any(
        key not in earlier or not (key.startswith("room:") or _same(earlier[key].value, t.value))
        for key, t in known.items()
    )
    from_before = as_known(record_with(record, known, {}))
    return (None if from_before.remembers_nothing else from_before), brought


def room_name(room: RoomProjectState) -> str:
    """A room as the record names it: in the shopper's own words ("the kids'
    room") when they gave some, else its kind's ("bedroom") - so two rooms of
    one kind stay two rooms."""
    return (room.room_type or room_words(room))[:MAX_ROOM_WORDS_KEPT]


def remembered_room(record: ShopperMemory | None, words: str) -> RememberedRoom | None:
    """The room of the record these words name, if any."""
    if record is None:
        return None
    key = room_key(words)
    return next((r for r in record.rooms if room_key(r.room) == key), None)


# ── what a turn changed ─────────────────────────────────────────────────────


def _liked(preferences: CustomerPreferenceState, family: AttributeFamily) -> tuple[str, ...]:
    """Approved values only: a raw word nobody mapped onto the vocabulary is
    this chat's, never the shopper's record."""
    return tuple(
        dict.fromkeys(
            p.canonical_value
            for p in preferences.semantic_preferences
            if p.family is family and p.canonical_value
        )
    )


def _taste_changes(
    before: CustomerPreferenceState, after: CustomerPreferenceState
) -> tuple[TasteChange, ...]:
    changes = []
    for liked, avoided, family in TASTE_LISTS:
        liked_before, liked_after = _liked(before, family), _liked(after, family)
        avoided_before, avoided_after = getattr(before, avoided), getattr(after, avoided)
        newly_liked = tuple(v for v in liked_after if v not in liked_before)
        newly_avoided = tuple(v for v in avoided_after if v not in avoided_before)
        gone = (set(liked_before) - set(liked_after)) | (set(avoided_before) - set(avoided_after))
        if newly_liked or newly_avoided or gone:
            changes.append(
                TasteChange(
                    liked=liked,
                    avoided=avoided,
                    newly_liked=newly_liked,
                    newly_avoided=newly_avoided,
                    gone=frozenset(gone),
                )
            )
    return tuple(changes)


def sizes_only(saved: SavedMeasurements) -> SavedMeasurements | None:
    """A kind's saved sizes without its budget: a budget is kept for this chat
    only and never carried into the next (CLAUDE.md 13.5). None when the kind
    has a budget and no sizes."""
    if not saved.has_sizes:
        return None
    return saved.model_copy(
        update={"price": None, "price_min_strength": None, "price_max_strength": None}
    )


def _sizes_by_kind(preferences: CustomerPreferenceState) -> dict[str, SavedMeasurements]:
    return {
        sized.commerce_subcategory: sized
        for saved in preferences.measurements_by_type
        if (sized := sizes_only(saved)) is not None
    }


def _size_changes(
    before: AgentStateV1, after: AgentStateV1
) -> tuple[tuple[SavedMeasurements, ...], tuple[str, ...]]:
    """Sizes given or changed for a kind, and kinds whose sizes they dropped
    ("any size is fine" sticks)."""
    was = _sizes_by_kind(before.customer_preferences)
    now = _sizes_by_kind(after.customer_preferences)
    given = tuple(s for kind, s in now.items() if was.get(kind) != s)
    dropped = tuple(kind for kind in was if kind not in now)
    return given, dropped


def _budgets_by_kind(preferences: CustomerPreferenceState) -> dict[str, RememberedKindBudget]:
    return {
        saved.commerce_subcategory: RememberedKindBudget(
            kind=saved.commerce_subcategory, budget=saved.price
        )
        for saved in preferences.measurements_by_type
        if saved.price is not None
    }


def _budget_changes(
    before: AgentStateV1, after: AgentStateV1
) -> tuple[tuple[RememberedKindBudget, ...], tuple[str, ...]]:
    """Budgets given or changed for a kind this turn, and kinds whose budget
    they dropped ("price doesn't matter")."""
    was = _budgets_by_kind(before.customer_preferences)
    now = _budgets_by_kind(after.customer_preferences)
    given = tuple(b for kind, b in now.items() if was.get(kind) != b)
    dropped = tuple(kind for kind in was if kind not in now)
    return given, dropped


def _room_changes(before: AgentStateV1, after: AgentStateV1) -> tuple[RoomChange, ...]:
    changes: list[RoomChange] = []
    room = after.room_project
    if room is not None and (room.room_kind or room.room_type):
        name = room_name(room)
        was = before.room_project
        same = was is not None and room_key(room_name(was)) == room_key(name)
        earlier = _snapshot(was) if same and was is not None else _defaults()
        now = _snapshot(room)
        fields = {k: v for k, v in now.items() if earlier[k] != v}
        if fields:
            # Where the room stands is as this chat has it now, whatever an
            # earlier chat left: a finished room designed again is not finished.
            fields |= {"in_cart": now["in_cart"], "finished": False}
            changes.append(RoomChange(room=name, fields=fields))
    done_before = set(before.finished_rooms)
    for done in after.finished_rooms:
        if done in done_before:
            continue
        was = before.room_project
        # The room just finished is the one this chat had: its own name for it.
        name = (
            room_name(was)
            if was is not None and room_words(was) == done.room_words
            else done.room_words[:MAX_ROOM_WORDS_KEPT]
        )
        changes.append(
            RoomChange(
                room=name,
                fields={
                    "room_kind": done.room_kind,
                    "design": done.product_ids[:MAX_REMEMBERED_DESIGN],
                    "in_cart": True,
                    "finished": True,
                },
            )
        )
    return tuple(changes)


def _snapshot(room: RoomProjectState) -> dict[str, Any]:
    """The room as the record keeps it."""
    return {
        "room_kind": room.room_kind,
        "geometry": room.geometry,
        "layout": room.layout,
        "size_declined": room.size_declined,
        "budget": room.budget,
        "head_count": room.regular_seating_count,
        "purpose": room.purpose,
        "already_own": room.already_own,
        "palette": room.palette,
        "palette_styles": room.palette_styles,
        "design": _design(room),
        "in_cart": room.in_cart,
        "finished": False,
    }


def _defaults() -> dict[str, Any]:
    return {name: RememberedRoom.model_fields[name].default for name in _ROOM_FIELDS}


def _design(room: RoomProjectState) -> tuple[int, ...]:
    """The products of the room's newest design that were to be bought."""
    return tuple(
        dict.fromkeys(
            item.product_id
            for item in room.bundle_items
            if item.acquisition is BundleAcquisition.TO_BUY
        )
    )[:MAX_REMEMBERED_DESIGN]


def _newest(values: Sequence[str], limit: int) -> tuple[str, ...]:
    """Each value once, at its newest place, the newest `limit` kept."""
    ordered = list(dict.fromkeys(reversed(values)))
    return tuple(reversed(ordered[:limit]))


def _as_event(signal: ChatSignal) -> ChatSignal:
    """A signal as it is kept for analytics: its kind, product, time and the
    fixed word of what they disliked - never their own words, which may say
    more about them than the store needs (CLAUDE.md 20). A counted signal's
    words are code's own reason, and stay."""
    return signal if signal.source == "counted" else signal.model_copy(update={"about": None})
