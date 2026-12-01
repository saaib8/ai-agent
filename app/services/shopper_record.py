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

`merged_memory` joins a guest's record to their account's when they sign in.
Only what they said or did is ever kept: a room's palette is Nora's design for
that room, never their taste.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.schemas.acquisition import BundleAcquisition
from app.schemas.agent_state import (
    MAX_NOTES,
    MAX_REMEMBERED_DESIGN,
    MAX_REMEMBERED_ROOMS,
    MAX_REMEMBERED_SIZES,
    MAX_REMEMBERED_TASTE,
    AgentStateV1,
    ChatSignal,
    CustomerPreferenceState,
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
            or self.rooms
            or self.notes_added
            or self.notes_gone
            or self.first_name is not None
            or self.events
        )


def turn_changes(before: AgentStateV1, after: AgentStateV1) -> MemoryChanges:
    """What this turn changed of what a shopper's record keeps."""
    sizes_given, sizes_dropped = _size_changes(before, after)
    was, now = before.customer_preferences, after.customer_preferences
    had = {n.key() for n in was.notes}
    has = {n.key() for n in now.notes}
    return MemoryChanges(
        forgets=max(0, after.memory_forgotten - before.memory_forgotten),
        chat_forgets=after.forgets_seen,
        taste=_taste_changes(was, now),
        sizes_given=sizes_given,
        sizes_dropped=sizes_dropped,
        rooms=_room_changes(before, after),
        notes_added=tuple(n for n in now.notes if n.key() not in had),
        notes_gone=frozenset(had - has),
        first_name=(now.first_name,) if now.first_name != was.first_name else None,
        events=tuple(_as_event(s) for s in after.signals if s not in before.signals),
    )


def applied(
    record: ShopperMemory | None, changes: MemoryChanges, *, events_kept: int = 50
) -> ShopperMemory:
    """`record` with `changes` written in: newest wins, each list capped to
    its newest values so the record never grows with use."""
    counted = record.forgets if record is not None else 0
    if changes.forgets or changes.chat_forgets > counted:
        # Everything goes but the count of forgets, which tells their other
        # chats to forget their own copies too - counted as this chat counts
        # them, so the two never drift apart.
        base = ShopperMemory(forgets=max(counted + changes.forgets, changes.chat_forgets))
    else:
        base = record or ShopperMemory()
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
                *(s for s in record.sizes if s.commerce_subcategory not in kinds),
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
            "from_before": record.model_copy(update={"events": ()}),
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
    """The account's record with the guest's filling its gaps: the account's
    own values win, a guest value it has no word on joins it."""
    base = account or ShopperMemory()
    fields: dict[str, Any] = {}
    for liked, avoided, _ in TASTE_LISTS:
        known = {*getattr(base, liked), *getattr(base, avoided)}
        for name in (liked, avoided):
            extra = tuple(v for v in getattr(guest, name) if v not in known)
            fields[name] = _newest((*getattr(base, name), *extra), MAX_REMEMBERED_TASTE)
    kinds = {s.commerce_subcategory for s in base.sizes}
    fields["sizes"] = (
        *base.sizes,
        *(s for s in guest.sizes if s.commerce_subcategory not in kinds),
    )[-MAX_REMEMBERED_SIZES:]
    rooms = {room_key(r.room) for r in base.rooms}
    fields["rooms"] = (*(r for r in guest.rooms if room_key(r.room) not in rooms), *base.rooms)[
        -MAX_REMEMBERED_ROOMS:
    ]
    noted = {n.key() for n in base.notes}
    fields["notes"] = (*(n for n in guest.notes if n.key() not in noted), *base.notes)[-MAX_NOTES:]
    fields["first_name"] = base.first_name or guest.first_name
    # The same person's signals, in the order they happened.
    fields["events"] = tuple(
        sorted({*base.events, *guest.events}, key=lambda e: e.at)[-events_kept:]
    )
    return base.model_copy(update=fields)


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


def _size_changes(
    before: AgentStateV1, after: AgentStateV1
) -> tuple[tuple[SavedMeasurements, ...], tuple[str, ...]]:
    """Sizes given or changed for a kind, and kinds whose sizes they dropped
    ("any size is fine" sticks)."""
    was = {s.commerce_subcategory: s for s in before.customer_preferences.measurements_by_type}
    now = {s.commerce_subcategory: s for s in after.customer_preferences.measurements_by_type}
    given = tuple(s for kind, s in now.items() if was.get(kind) != s)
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
