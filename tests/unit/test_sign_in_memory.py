"""A guest who signs in mid-chat (known issue 43).

Their chat moves to their account; what each side told us meets thing by thing,
the newest word winning; anything said before a forget on the other side stays
out; a guest's forget forgets the account too; the chat they brought joins
what the account knows as a new chat would, reads their cross-store copy, and
its next reply welcomes them back - once.

Decisions (2026-12-10): newest wins per colour, style, material, size kind,
room, note and the name, a thing with no time counting as the older; an
account forget after the guest's words drops them; a guest's forget before
sign-in forgets the account too, here and in Zory's copy, keeping only what
came after; the next reply welcomes them back once.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from app.agents.views import session_brief
from app.core.config import SessionSettings
from app.repositories.preferences_read import PreferencesReads
from app.repositories.sessions import SessionStore, session_key
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import (
    MAX_REMEMBERED_TASTE,
    MAX_TAKEN_BACK,
    AgentStateV1,
    ChatSignal,
    CustomerPreferenceState,
    RememberedRoom,
    RoomProjectState,
    ShopperMemory,
    ShopperNote,
)
from app.schemas.agent_turn import CustomerResponse
from app.schemas.chat import ChatRequest
from app.schemas.language import ReplyLanguage
from app.schemas.query import ConstraintStrength, SemanticPreference
from app.schemas.retailer import RetailerContext
from app.schemas.session import ShopperCart, new_session
from app.schemas.session_adoption import ConversationAdoptionRequest
from app.services.agent_state import forget_shopper, remember_about_them, remember_taste
from app.services.chat_runtime import AgentTurn
from app.services.conversation_adoption import forgot_last, merged_cart
from app.services.cross_store_preferences import CrossStorePreferences, with_newest
from app.services.session_turns import (
    commit_state,
    load_for_turn,
    replied,
    signed_in_guest,
)
from app.services.shopper_record import (
    applied,
    forgotten_before,
    joined_chat,
    merged_memory,
    turn_changes,
)
from app.taxonomy.attributes import AttributeFamily
from redis.asyncio import Redis

from tests.unit.agents.fakes import agent_services, tool_context
from tests.unit.test_chat_api import FakeSessionStore
from tests.unit.test_conversation_adoption import (
    ACCOUNT,
    ACCOUNT_SHOPPER,
    GUEST,
    GUEST_SHOPPER,
    MemoryRedis,
)
from tests.unit.test_conversation_adoption import _service as adoption_service
from tests.unit.test_cross_store_preferences import (
    CREDENTIALS,
    PREFERENCES_PATH,
    FakeZory,
    World,
    _runtime,
    forgotten,
)
from tests.unit.test_sizes_per_product_type import _saved, _size

STORE = 50
T0 = datetime(2026, 12, 1, 9, tzinfo=UTC)
CATS = ShopperNote(topic="household", words="two cats")
RENTED = ShopperNote(topic="home", words="rented, no drilling")


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def said(record: ShopperMemory | None, before: AgentStateV1, after: AgentStateV1, when: int) -> Any:
    """`record` after a turn that went from `before` to `after` at `when`."""
    return applied(record, turn_changes(before, after), now=at(when))


def liked(state: AgentStateV1) -> list[str]:
    return [
        p.canonical_value or p.raw_value for p in state.customer_preferences.semantic_preferences
    ]


def guest_chat(**taste: Any) -> AgentStateV1:
    """A guest's chat, saved under the guest, holding `taste`."""
    return remember_taste(AgentStateV1(forgets_seen_by=GUEST_SHOPPER), **taste)


def _typed(sessions: FakeSessionStore) -> SessionStore:
    return cast(SessionStore, sessions)


def envelope_json(state: AgentStateV1, revision: int) -> str:
    """A saved chat at `revision` holding `state`, as the store keeps it."""
    return (
        new_session()
        .model_copy(update={"session_revision": revision, "state": state})
        .model_dump_json()
    )


# ── each thing keeps when it was said ───────────────────────────────────────


def test_a_turn_stamps_everything_it_said_with_its_time() -> None:
    before = AgentStateV1()
    after = remember_about_them(
        remember_taste(before, colours=("Beige",), avoid_styles=("Industrial",)),
        add=(CATS,),
        first_name="Huda",
    )
    after = after.model_copy(
        update={
            "customer_preferences": after.customer_preferences.model_copy(
                update={"measurements_by_type": (_saved("sofa", _size("220")),)}
            ),
            "room_project": RoomProjectState(room_kind="living_room"),
        }
    )

    record = said(None, before, after, 5)

    assert record.said_at == {
        "color:Beige": at(5),
        "style:Industrial": at(5),
        "note:household:two cats": at(5),
        "first_name": at(5),
        "size:sofa": at(5),
        "room:living room": at(5),
    }


def test_taking_something_back_keeps_when_and_moving_it_is_said_anew() -> None:
    first = remember_taste(AgentStateV1(), colours=("Beige", "Grey"))
    record = said(None, AgentStateV1(), first, 1)

    second = remember_taste(first, forget=("Beige",), avoid_colours=("Grey",))
    record = said(record, first, second, 2)

    assert (record.colours, record.avoid_colours) == ((), ("Grey",))
    # Grey moved to what they avoid: said at 2. Beige is gone: taken back at 2.
    assert record.said_at == {"color:Grey": at(2), "color:Beige": at(2)}


def test_a_value_that_only_fell_off_a_full_list_keeps_no_time() -> None:
    names = [f"Colour{i}" for i in range(MAX_REMEMBERED_TASTE + 1)]
    record = ShopperMemory(
        colours=tuple(names[:MAX_REMEMBERED_TASTE]),
        said_at={name: at(i) for i, name in enumerate(f"color:{n}" for n in names)},
    )
    state = AgentStateV1(
        customer_preferences=CustomerPreferenceState(
            semantic_preferences=tuple(
                SemanticPreference(
                    family=AttributeFamily.COLOR,
                    raw_value=n,
                    canonical_value=n,
                    strength=ConstraintStrength.PREFERRED,
                )
                for n in names[:MAX_REMEMBERED_TASTE]
            )
        )
    )

    updated = said(record, state, remember_taste(state, colours=(names[-1],)), 99)

    assert "Colour0" not in updated.colours
    assert "color:Colour0" not in updated.said_at
    assert updated.said_at[f"color:{names[-1]}"] == at(99)


def test_only_the_newest_things_taken_back_keep_their_time() -> None:
    record = ShopperMemory(
        said_at={f"color:Old{i}": at(i) for i in range(MAX_TAKEN_BACK + 5)},
    )
    before = remember_taste(AgentStateV1(), colours=("Beige",))

    updated = said(record, AgentStateV1(), before, 500)

    taken_back = {k for k in updated.said_at if k.startswith("color:Old")}
    assert len(taken_back) == MAX_TAKEN_BACK
    assert "color:Old0" not in taken_back


def test_a_forget_starts_the_times_over_and_waits_to_be_told() -> None:
    start = remember_taste(AgentStateV1(), colours=("Beige",))
    record = said(None, AgentStateV1(), start, 1)

    gone = remember_taste(forget_shopper(start), colours=("Olive",))
    record = said(record, start, gone, 2)

    assert (record.colours, record.forgets) == (("Olive",), 1)
    assert (record.forgotten_at, record.forget_to_share) == (at(2), at(2))
    # What the forget took is covered by its time, not kept thing by thing.
    assert record.said_at == {"color:Olive": at(2)}


def test_a_record_kept_before_times_reads_and_writes_as_it_did() -> None:
    old = ShopperMemory(colours=("Beige",), forgets=1)

    assert ShopperMemory.model_validate_json(old.model_dump_json()) == old
    for name in ("said_at", "forgotten_at", "forget_to_share"):
        assert name not in json.loads(old.model_dump_json())
    assert ShopperMemory(said_at={"color:Beige": at(1)}).remembers_nothing
    assert ShopperMemory(forgotten_at=at(1), forget_to_share=at(1)).remembers_nothing


# ── a guest's record joins the account's at sign-in ─────────────────────────


def test_the_newer_word_wins_thing_by_thing() -> None:
    account = ShopperMemory(
        colours=("Beige",),
        avoid_styles=("Modern",),
        said_at={"color:Beige": at(5), "style:Modern": at(1)},
    )
    guest = ShopperMemory(
        avoid_colours=("Beige",),
        styles=("Modern",),
        said_at={"color:Beige": at(2), "style:Modern": at(3)},
    )

    merged = merged_memory(account, guest)

    # Beige: the account liked it later. Modern: the guest liked it later.
    assert (merged.colours, merged.avoid_colours) == (("Beige",), ())
    assert (merged.styles, merged.avoid_styles) == (("Modern",), ())
    assert merged.said_at == {"color:Beige": at(5), "style:Modern": at(3)}


def test_a_newer_take_back_on_either_side_keeps_a_thing_out() -> None:
    account = ShopperMemory(colours=("Beige",), said_at={"color:Beige": at(1), "color:Grey": at(4)})
    guest = ShopperMemory(colours=("Grey",), said_at={"color:Grey": at(2), "color:Beige": at(3)})

    merged = merged_memory(account, guest)

    assert merged.colours == ()
    assert merged.said_at == {"color:Beige": at(3), "color:Grey": at(4)}


def test_a_tie_goes_to_the_guest_and_a_thing_with_no_time_is_the_older() -> None:
    tie = merged_memory(
        ShopperMemory(colours=("Beige",), said_at={"color:Beige": at(1)}),
        ShopperMemory(avoid_colours=("Beige",), said_at={"color:Beige": at(1)}),
    )
    untimed_account = merged_memory(
        ShopperMemory(colours=("Beige",)),
        ShopperMemory(avoid_colours=("Beige",), said_at={"color:Beige": at(1)}),
    )
    untimed_guest = merged_memory(
        ShopperMemory(colours=("Beige",), said_at={"color:Beige": at(1)}),
        ShopperMemory(avoid_colours=("Beige",)),
    )

    assert tie.avoid_colours == ("Beige",)
    assert untimed_account.avoid_colours == ("Beige",)
    assert untimed_guest.colours == ("Beige",)


def test_sizes_rooms_notes_and_name_each_take_the_newer_word() -> None:
    account = ShopperMemory(
        sizes=(_saved("sofa", _size("220")), _saved("bed", _size("160"))),
        rooms=(RememberedRoom(room="Living room", head_count=4, design=(7,), in_cart=True),),
        notes=(CATS,),
        first_name="Huda",
        said_at={
            "size:sofa": at(5),
            "size:bed": at(1),
            "room:living room": at(1),
            "note:household:two cats": at(1),
            "first_name": at(1),
        },
    )
    guest = ShopperMemory(
        sizes=(_saved("sofa", _size("200")), _saved("bed", _size("180"))),
        rooms=(RememberedRoom(room="living room", head_count=6),),
        notes=(RENTED,),
        first_name="Hu",
        said_at={
            "size:sofa": at(2),
            "size:bed": at(2),
            "room:living room": at(2),
            "note:home:rented, no drilling": at(2),
            "first_name": at(2),
        },
    )

    merged = merged_memory(account, guest)

    sizes = {s.commerce_subcategory: s for s in merged.sizes}
    assert sizes == {"sofa": _saved("sofa", _size("220")), "bed": _saved("bed", _size("180"))}
    (room,) = merged.rooms
    assert (room.room, room.head_count) == ("living room", 6)
    assert set(merged.notes) == {CATS, RENTED}
    assert merged.first_name == "Hu"


def test_what_the_guest_said_before_the_accounts_forget_stays_out() -> None:
    account = ShopperMemory(forgets=1, forgotten_at=at(5), colours=("Olive",))
    account = account.model_copy(update={"said_at": {"color:Olive": at(6)}})
    guest = ShopperMemory(
        colours=("Beige",),
        styles=("Modern",),
        said_at={"color:Beige": at(3), "style:Modern": at(7)},
        events=(
            ChatSignal(kind="price_too_high", at=at(4)),
            ChatSignal(kind="hesitating", at=at(8)),
        ),
    )

    merged = merged_memory(account, guest)

    assert (merged.colours, merged.styles) == (("Olive",), ("Modern",))
    assert [e.kind for e in merged.events] == ["hesitating"]
    assert (merged.forgets, merged.forgotten_at, merged.forget_to_share) == (1, at(5), None)


def test_a_guests_forget_forgets_the_account_too_keeping_what_came_after() -> None:
    account = ShopperMemory(
        colours=("Beige", "Grey"),
        first_name="Huda",
        rooms=(RememberedRoom(room="bedroom"),),
        forgets=2,
        said_at={"color:Beige": at(1), "color:Grey": at(9), "first_name": at(2)},
        events=(ChatSignal(kind="price_too_high", at=at(1)),),
    )
    guest = ShopperMemory(
        styles=("Modern",),
        forgets=1,
        forgotten_at=at(5),
        forget_to_share=at(5),
        said_at={"style:Modern": at(6)},
    )

    merged = merged_memory(account, guest)

    # Beige, the name and the room (no time) came before the guest's forget;
    # Grey was said in another of the account's chats after it.
    assert (merged.colours, merged.styles) == (("Grey",), ("Modern",))
    assert (merged.first_name, merged.rooms, merged.events) == (None, (), ())
    # Every other chat of the account forgets its copy; Zory's copy is told.
    assert (merged.forgets, merged.forgotten_at, merged.forget_to_share) == (3, at(5), at(5))


def test_a_guests_forget_older_than_the_accounts_changes_nothing_of_the_account() -> None:
    account = ShopperMemory(
        colours=("Beige",), forgets=1, forgotten_at=at(8), said_at={"color:Beige": at(9)}
    )
    guest = ShopperMemory(forgets=1, forgotten_at=at(5), styles=("Modern",))

    merged = merged_memory(account, guest)

    # The guest's Modern has no time: from before the account's own forget.
    assert (merged.colours, merged.styles) == (("Beige",), ())
    assert (merged.forgets, merged.forgotten_at, merged.forget_to_share) == (1, at(8), None)


def test_a_guests_forget_reaches_an_account_with_nothing_to_drop() -> None:
    merged = merged_memory(None, ShopperMemory(forgets=1, forgotten_at=at(5)))

    assert merged.forgets == 0
    assert (merged.forgotten_at, merged.forget_to_share) == (at(5), at(5))


def test_joining_twice_is_joining_once() -> None:
    account = ShopperMemory(colours=("Beige",), said_at={"color:Beige": at(1)})
    guest = ShopperMemory(
        styles=("Modern",), forgets=1, forgotten_at=at(0), said_at={"style:Modern": at(2)}
    )

    once = merged_memory(account, guest)

    assert merged_memory(once, guest) == once


def test_a_joined_list_keeps_its_newest() -> None:
    account = ShopperMemory(
        colours=tuple(f"A{i}" for i in range(MAX_REMEMBERED_TASTE)),
        said_at={f"color:A{i}": at(i * 2) for i in range(MAX_REMEMBERED_TASTE)},
    )
    guest = ShopperMemory(colours=("G",), said_at={"color:G": at(5)})

    merged = merged_memory(account, guest)

    assert len(merged.colours) == MAX_REMEMBERED_TASTE
    assert "A0" not in merged.colours
    assert merged.colours[merged.colours.index("A2") + 1] == "G"


# ── a forget asked where this record had not heard of it ────────────────────


def test_a_forget_from_elsewhere_drops_only_what_came_before_it() -> None:
    record = ShopperMemory(
        colours=("Beige", "Olive"),
        styles=("Modern",),
        said_at={"color:Beige": at(1), "color:Olive": at(9), "color:Grey": at(2)},
        events=(ChatSignal(kind="hesitating", at=at(1)),),
    )

    cut, went = forgotten_before(record, at(5))
    kept_untimed, _ = forgotten_before(record, at(5), untimed=False)

    assert cut is not None and went
    assert (cut.colours, cut.styles, cut.events) == (("Olive",), (), ())
    assert cut.said_at == {"color:Olive": at(9)}
    assert cut.forgotten_at == at(5)
    assert kept_untimed is not None and kept_untimed.styles == ("Modern",)
    assert forgotten_before(cut, at(5)) == (cut, False)
    assert forgotten_before(None, at(5)) == (None, False)


# ── the chat they bring joins what the account knows ────────────────────────


def _join(state: AgentStateV1, record: ShopperMemory | None, guest: ShopperMemory | None) -> Any:
    return joined_chat(state, record, guest, shopper=ACCOUNT_SHOPPER, guest_shopper=GUEST_SHOPPER)


def test_the_accounts_taste_sizes_notes_and_name_join_the_chat() -> None:
    chat = guest_chat(colours=("Beige",))
    guest = said(None, AgentStateV1(), chat, 10)
    account = ShopperMemory(
        styles=("Modern",),
        sizes=(_saved("sofa", _size("220")),),
        notes=(CATS,),
        first_name="Huda",
        rooms=(RememberedRoom(room="bedroom", head_count=2),),
        forgets=3,
    )
    record = merged_memory(account, guest)

    joined = _join(chat, record, guest)

    assert sorted(liked(joined)) == ["Beige", "Modern"]
    prefs = joined.customer_preferences
    assert prefs.measurements_by_type == (_saved("sofa", _size("220")),)
    assert (prefs.notes, prefs.first_name) == ((CATS,), "Huda")
    assert (joined.forgets_seen, joined.forgets_seen_by) == (3, ACCOUNT_SHOPPER)
    assert (joined.signed_in_from, joined.welcome_back) == (GUEST_SHOPPER, True)
    assert joined.from_before is not None
    assert [r.room for r in joined.from_before.rooms] == ["bedroom"]
    # What this chat said itself is not "from before".
    assert "Beige" not in joined.from_before.colours
    assert joined.from_before.said_at == {}


def test_the_chats_newer_word_beats_the_accounts_older_one() -> None:
    chat = guest_chat(avoid_colours=("Beige",))
    guest = said(None, AgentStateV1(), chat, 10)
    record = ShopperMemory(colours=("Beige",), said_at={"color:Beige": at(1)})

    joined = _join(chat, record, guest)

    assert liked(joined) == []
    assert joined.customer_preferences.avoid_colours == ("Beige",)


def test_the_accounts_newer_word_beats_the_chats_older_one() -> None:
    chat = guest_chat(colours=("Beige",), styles=("Modern",))
    guest = said(None, AgentStateV1(), chat, 1)
    record = ShopperMemory(
        avoid_colours=("Beige",),
        said_at={"color:Beige": at(5), "style:Modern": at(6)},
    )

    joined = _join(chat, record, guest)

    # Beige: avoided later. Modern: taken back later.
    assert liked(joined) == []
    assert joined.customer_preferences.avoid_colours == ("Beige",)


def test_what_the_chat_said_before_the_accounts_forget_goes() -> None:
    chat = guest_chat(colours=("Beige",))
    guest = said(None, AgentStateV1(), chat, 1)
    later = remember_taste(chat, styles=("Modern",))
    guest = said(guest, chat, later, 9)
    later = later.model_copy(
        update={
            "signals": (
                ChatSignal(kind="price_too_high", at=at(2)),
                ChatSignal(kind="hesitating", at=at(9)),
            )
        }
    )
    record = ShopperMemory(forgets=1, forgotten_at=at(5))

    joined = _join(later, record, guest)

    assert liked(joined) == ["Modern"]
    assert [s.kind for s in joined.signals] == ["hesitating"]
    assert joined.forgets_seen == 1


def test_a_chat_value_the_guests_record_holds_otherwise_counts_as_older() -> None:
    chat = guest_chat(colours=("Beige",))
    # Another of the guest's chats avoided Beige later; this chat never heard.
    guest = ShopperMemory(avoid_colours=("Beige",), said_at={"color:Beige": at(9)})
    record = ShopperMemory(colours=("Grey",), said_at={"color:Beige": at(5)})

    joined = _join(chat, record, guest)

    assert "Beige" not in liked(joined)


def test_raw_words_and_the_room_being_worked_on_stay_as_they_are() -> None:
    raw = SemanticPreference(
        family=AttributeFamily.COLOR,
        raw_value="sunset",
        canonical_value=None,
        strength=ConstraintStrength.PREFERRED,
    )
    room = RoomProjectState(room_kind="bedroom", regular_seating_count=2)
    chat = AgentStateV1(
        forgets_seen_by=GUEST_SHOPPER,
        customer_preferences=CustomerPreferenceState(semantic_preferences=(raw,)),
        room_project=room,
    )
    record = ShopperMemory(
        forgets=1,
        forgotten_at=at(5),
        rooms=(RememberedRoom(room="bedroom", head_count=4),),
    )

    joined = _join(chat, record, None)

    assert joined.customer_preferences.semantic_preferences == (raw,)
    assert joined.room_project == room
    # The chat's own room is not one "from before" to ask about.
    assert joined.from_before is None


def test_a_new_account_brings_nothing_so_there_is_no_welcome_back() -> None:
    chat = guest_chat(colours=("Beige",))
    guest = said(None, AgentStateV1(), chat, 1)
    record = merged_memory(None, guest)

    joined = _join(chat, record, guest)

    assert liked(joined) == ["Beige"]
    assert (joined.welcome_back, joined.from_before) == (False, None)


def test_joining_again_changes_nothing() -> None:
    chat = guest_chat(colours=("Beige",))
    guest = said(None, AgentStateV1(), chat, 1)
    record = merged_memory(ShopperMemory(styles=("Modern",), first_name="Huda"), guest)

    once = _join(chat, record, guest)

    assert _join(once, record, guest) == once


# ── the chat, loaded after sign-in ──────────────────────────────────────────


def test_a_chat_is_signed_in_until_its_next_reply_is_saved() -> None:
    moved = AgentStateV1(forgets_seen_by=GUEST_SHOPPER)
    joined = moved.model_copy(
        update={
            "forgets_seen_by": ACCOUNT_SHOPPER,
            "signed_in_from": GUEST_SHOPPER,
            "welcome_back": True,
        }
    )

    assert signed_in_guest(moved, ACCOUNT_SHOPPER) == GUEST_SHOPPER
    assert signed_in_guest(joined, ACCOUNT_SHOPPER) == GUEST_SHOPPER
    assert signed_in_guest(replied(joined), ACCOUNT_SHOPPER) is None
    assert (replied(joined).signed_in_from, replied(joined).welcome_back) == (None, False)
    assert signed_in_guest(moved, None) is None
    assert signed_in_guest(AgentStateV1(forgets_seen_by="not-a-shopper"), ACCOUNT_SHOPPER) is None
    assert replied(AgentStateV1()) == AgentStateV1()


async def _sign_in(redis: MemoryRedis, guest_state: AgentStateV1, told: ShopperMemory) -> None:
    """The guest's chat at revision 3 and their record, then the sign-in."""
    store = SessionStore(cast(Redis, redis), SessionSettings())
    redis.values[session_key(STORE, GUEST)] = envelope_json(guest_state, 3)
    await store.change_shopper_memory(STORE, GUEST, lambda _: told)
    await adoption_service(redis).adopt(
        RetailerContext(store_id=STORE),
        ConversationAdoptionRequest(store_id=STORE, from_session_id=GUEST, to_session_id=ACCOUNT),
    )


async def test_after_sign_in_the_chat_knows_what_the_account_knows_and_says_so_once() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    await store.change_shopper_memory(
        STORE,
        ACCOUNT,
        lambda _: ShopperMemory(styles=("Modern",), first_name="Huda", said_at={}),
    )
    chat = guest_chat(colours=("Beige",))
    await _sign_in(redis, chat, said(None, AgentStateV1(), chat, 1))
    calls: list[tuple[bool, bool]] = []

    async def before(new: bool, handed_over: bool) -> None:
        calls.append((new, handed_over))

    first = await load_for_turn(
        store, store_id=STORE, session_id=ACCOUNT, expected_revision=3, before_memory=before
    )

    state = first.envelope.state
    assert calls == [(False, True)]
    assert sorted(liked(state)) == ["Beige", "Modern"]
    assert state.customer_preferences.first_name == "Huda"
    assert (state.signed_in_from, state.welcome_back) == (GUEST_SHOPPER, True)
    services = agent_services()
    brief = (await session_brief(services, state, tool_context(services))).context()
    assert brief["known_from_before"] == {"returning": True, "just_signed_in": True}

    # A tap in the tray before any reply keeps the welcome for the reply.
    await commit_state(store, store_id=STORE, session_id=ACCOUNT, loaded=first, state=state)
    second = await load_for_turn(
        store, store_id=STORE, session_id=ACCOUNT, expected_revision=4, before_memory=before
    )
    assert calls[-1] == (False, True)
    assert second.envelope.state.welcome_back

    # The reply is saved: never again.
    await commit_state(
        store,
        store_id=STORE,
        session_id=ACCOUNT,
        loaded=second,
        state=replied(second.envelope.state),
    )
    third = await load_for_turn(
        store, store_id=STORE, session_id=ACCOUNT, expected_revision=5, before_memory=before
    )
    assert calls[-1] == (False, False)
    assert not third.envelope.state.welcome_back
    brief = (await session_brief(services, third.envelope.state, tool_context(services))).context()
    assert "just_signed_in" not in brief["known_from_before"]


async def test_after_sign_in_the_accounts_later_forget_still_reaches_the_chat() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    chat = guest_chat(colours=("Beige",))
    await _sign_in(redis, chat, said(None, AgentStateV1(), chat, 1))
    joined = await load_for_turn(store, store_id=STORE, session_id=ACCOUNT, expected_revision=3)
    await commit_state(
        store,
        store_id=STORE,
        session_id=ACCOUNT,
        loaded=joined,
        state=replied(joined.envelope.state),
    )

    other = f"{ACCOUNT_SHOPPER}.web-other"
    elsewhere = await load_for_turn(store, store_id=STORE, session_id=other, expected_revision=None)
    await commit_state(
        store,
        store_id=STORE,
        session_id=other,
        loaded=elsewhere,
        state=forget_shopper(elsewhere.envelope.state),
    )
    again = await load_for_turn(store, store_id=STORE, session_id=ACCOUNT, expected_revision=4)

    assert liked(again.envelope.state) == []


async def test_a_new_chat_and_an_ordinary_one_are_told_so() -> None:
    sessions = FakeSessionStore()
    chat = "0123456789abcdef.web-1"
    calls: list[tuple[bool, bool]] = []

    async def before(new: bool, handed_over: bool) -> None:
        calls.append((new, handed_over))

    loaded = await load_for_turn(
        _typed(sessions),
        store_id=STORE,
        session_id=chat,
        expected_revision=None,
        before_memory=before,
    )
    await commit_state(
        _typed(sessions),
        store_id=STORE,
        session_id=chat,
        loaded=loaded,
        state=loaded.envelope.state,
    )
    await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=chat, expected_revision=1, before_memory=before
    )

    assert calls == [(True, False), (False, False)]


async def test_a_chat_naming_no_shopper_is_never_joined() -> None:
    sessions = FakeSessionStore()
    sessions.saved[(STORE, "console-chat")] = new_session().model_copy(
        update={"session_revision": 1, "state": AgentStateV1(forgets_seen_by=GUEST_SHOPPER)}
    )

    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id="console-chat", expected_revision=1
    )

    assert loaded.envelope.state.signed_in_from is None
    assert loaded.envelope.state.welcome_back is False


# ── the cart they bring ─────────────────────────────────────────────────────


def test_a_guests_newer_forget_takes_what_the_account_passed_on_and_saw() -> None:
    account = ShopperCart(
        selected_product_ids=(1,),
        liked_product_ids=(2,),
        turned_down_product_ids=(3,),
        seen_product_ids=(4,),
    )
    guest = ShopperCart(selected_product_ids=(5,), turned_down_product_ids=(6,))

    merged, added = merged_cart(account, guest, guest_forgot_last=True)

    assert (merged.selected_product_ids, merged.liked_product_ids) == ((1, 5), (2,))
    assert (merged.turned_down_product_ids, merged.seen_product_ids) == ((6,), ())
    assert added == 1
    unforgotten, _ = merged_cart(account, guest)
    assert unforgotten.turned_down_product_ids == (3, 6)


def test_who_forgot_last() -> None:
    assert forgot_last(None, ShopperMemory(forgotten_at=at(1)))
    assert forgot_last(ShopperMemory(forgotten_at=at(1)), ShopperMemory(forgotten_at=at(2)))
    assert not forgot_last(ShopperMemory(forgotten_at=at(2)), ShopperMemory(forgotten_at=at(1)))
    assert not forgot_last(ShopperMemory(), ShopperMemory())
    assert not forgot_last(None, None)


async def test_a_guest_who_only_forgot_still_forgets_the_account_at_sign_in() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    await store.change_shopper_memory(
        STORE, ACCOUNT, lambda _: ShopperMemory(colours=("Beige",), said_at={"color:Beige": at(1)})
    )
    await store._remember_cart(
        STORE,
        ACCOUNT,
        AgentStateV1().model_copy(
            update={
                "product_interaction": AgentStateV1().product_interaction.model_copy(
                    update={"turned_down_product_ids": (9,)}
                )
            }
        ),
    )

    await _sign_in(
        redis, forget_shopper(AgentStateV1()), ShopperMemory(forgets=1, forgotten_at=at(5))
    )

    record = await store.shopper_memory(STORE, ACCOUNT)
    assert record is not None
    assert (record.colours, record.forgets, record.forget_to_share) == ((), 1, at(5))
    cart = await store.shopper_cart(STORE, ACCOUNT)
    assert cart is not None and cart.turned_down_product_ids == ()


# ── their cross-store copy, read when the chat comes into the account ───────

SHOPPER = "0123456789abcdef"
GUEST_OF_WORLD = "fedcba9876543210"


async def _moved_chat(world: World, store_id: int, chat_id: str) -> str:
    """A guest's chat, already moved into the shopper's account: saved under
    the account, last seen by the guest."""
    session = f"{SHOPPER}.{chat_id}"
    world.redis.values[session_key(store_id, session)] = envelope_json(
        AgentStateV1(forgets_seen_by=GUEST_OF_WORLD), 2
    )
    return session


async def test_a_chat_brought_in_at_sign_in_reads_zory_and_the_newer_word_wins() -> None:
    world = World()
    world.zory.sections = {
        "taste": {
            "value": {"colours": ["Olive"], "styles": ["Modern"]},
            "at": at(5).isoformat(),
        },
        "first_name": {"value": "Huda", "at": at(5).isoformat()},
    }
    session = await _moved_chat(world, STORE, "web-9")
    # The guest's words, merged into the account at sign-in: Beige after
    # Zory's copy, Modern taken back before it.
    await world.sessions.change_shopper_memory(
        STORE,
        session,
        lambda _: ShopperMemory(
            colours=("Beige",), said_at={"color:Beige": at(9), "style:Modern": at(1)}
        ),
    )

    loaded = await _runtime(world, world.preferences()).load_session(
        ChatRequest(session_id=session, store_id=STORE, message="hi")
    )

    record = await world.record(STORE, session)
    assert record is not None
    assert (sorted(record.colours), record.styles, record.first_name) == (
        ["Beige", "Olive"],
        ("Modern",),
        "Huda",
    )
    state = loaded.envelope.state
    assert sorted(liked(state)) == ["Beige", "Modern", "Olive"]
    assert state.customer_preferences.first_name == "Huda"
    assert state.welcome_back
    # This store is ahead on taste: it waits to be saved, at Beige's time.
    await world.flush()
    taste = world.zory.sections["taste"]
    assert sorted(taste["value"]["colours"]) == ["Beige", "Olive"]
    assert taste["at"] == at(9).isoformat()
    assert world.zory.sections["first_name"]["value"] == "Huda"


async def test_zorys_newer_word_wins_over_this_stores_older_one() -> None:
    world = World()
    world.zory.sections = {
        "taste": {"value": {"avoid_colours": ["Beige"]}, "at": at(9).isoformat()},
    }
    await world.sessions.change_shopper_memory(
        STORE,
        f"{SHOPPER}.web-1",
        lambda _: ShopperMemory(
            colours=("Beige", "Grey"), said_at={"color:Beige": at(1), "color:Grey": at(10)}
        ),
    )

    await world.turn(STORE, f"{SHOPPER}.web-1")

    record = await world.record(STORE, f"{SHOPPER}.web-1")
    assert record is not None
    assert (record.colours, record.avoid_colours) == (("Grey",), ("Beige",))
    assert record.said_at["color:Beige"] == at(9)


def test_a_rooms_design_and_a_delivery_note_stay_here() -> None:
    here = ShopperMemory(
        rooms=(RememberedRoom(room="Living room", design=(7,), in_cart=True),),
        notes=(ShopperNote(topic="delivery", words="Jeddah"),),
        said_at={"room:living room": at(1)},
    )
    sections = {
        "rooms": [{"room": "Living room", "head_count": 5}],
        "notes": [{"topic": "household", "words": "two cats"}],
    }

    joined, ahead = with_newest(here, sections, {"rooms": at(5), "notes": at(5)})

    assert joined is not None and ahead == {}
    (room,) = joined.rooms
    assert (room.head_count, room.design, room.in_cart) == (5, (7,), True)
    assert {n.topic for n in joined.notes} == {"delivery", "household"}


def test_an_unreadable_section_is_left_as_this_store_has_it() -> None:
    joined, ahead = with_newest(BEIGE_RECORD, {"taste": "not a taste"}, {"taste": at(9)})

    assert joined == BEIGE_RECORD
    assert ahead == {}


BEIGE_RECORD = ShopperMemory(colours=("Beige",), said_at={"color:Beige": at(1)})


async def test_a_failed_read_is_asked_again_later_and_nothing_is_saved_meanwhile() -> None:
    world = World(FakeZory(status=503))
    session = f"{SHOPPER}.web-1"
    await world.turn(STORE, session, BEIGE_RECORD)
    await world.turn(STORE, session, BEIGE_RECORD)
    reads = len(world.zory.calls(PREFERENCES_PATH))

    assert reads == 1
    assert world.waiting() == 0

    # Past the wait, Zory answers: the next turn reads and saves.
    world.zory.status = 200
    world.preference_settings = world.preference_settings.model_copy(
        update={"retry_read_after_s": 0}
    )
    await _turn(world, session, OLIVE_RECORD)
    assert len(world.zory.calls(PREFERENCES_PATH)) == reads + 1
    assert world.waiting() == 1


OLIVE_RECORD = ShopperMemory(colours=("Olive",), said_at={"color:Olive": at(2)})


async def _turn(world: World, session: str, change: ShopperMemory | None, **kwargs: Any) -> None:
    """One turn through a reader built with the world's current settings."""
    reads = PreferencesReads(
        cast(Redis, world.redis),
        world.settings.shopper_cart_ttl_s,
        world.settings.operation_timeout_s,
    )
    preferences = CrossStorePreferences(
        world.client,
        reads,
        world.pending(),
        retry_read_after_s=world.preference_settings.retry_read_after_s,
    )
    await preferences.before_turn(
        world.sessions,
        store_id=STORE,
        session_id=session,
        shopper=CREDENTIALS,
        chat_is_new=session_key(STORE, session) not in world.redis.values,
        **kwargs,
    )
    if change is not None:
        await world.sessions.change_shopper_memory(STORE, session, lambda _: change)
    world.redis.values[session_key(STORE, session)] = '{"session_revision": 1}'
    await preferences.after_turn(
        world.sessions, store_id=STORE, session_id=session, shopper=CREDENTIALS
    )


async def test_a_shopper_zory_keeps_nothing_for_is_not_asked_every_turn() -> None:
    world = World(FakeZory(eligible=False))
    session = f"{SHOPPER}.web-1"
    await world.sessions.change_shopper_memory(STORE, session, lambda _: forgotten())

    await world.turn(STORE, session)
    await world.turn(STORE, session)

    assert len(world.zory.calls(PREFERENCES_PATH)) == 1
    record = await world.record(STORE, session)
    assert record is not None and record.forget_to_share is None


async def test_an_accounts_forget_elsewhere_drops_the_guests_earlier_words_at_sign_in() -> None:
    world = World()
    session = await _moved_chat(world, STORE, "web-9")
    world.zory.forgotten_at = at(5)
    await world.sessions.change_shopper_memory(
        STORE,
        session,
        lambda _: ShopperMemory(
            colours=("Beige",),
            styles=("Modern",),
            said_at={"color:Beige": at(3), "style:Modern": at(7)},
        ),
    )

    loaded = await _runtime(world, world.preferences()).load_session(
        ChatRequest(session_id=session, store_id=STORE, message="hi")
    )

    record = await world.record(STORE, session)
    assert record is not None
    assert (record.colours, record.styles) == ((), ("Modern",))
    assert record.forgotten_at == at(5)
    assert liked(loaded.envelope.state) == ["Modern"]


async def test_a_guests_forget_reaches_zory_at_sign_in_keeping_only_what_came_after() -> None:
    world = World()
    world.zory.sections = {
        "taste": {"value": {"colours": ["Grey"]}, "at": at(1).isoformat()},
        "first_name": {"value": "Huda", "at": at(1).isoformat()},
    }
    await world.pending().add(FakeZory.REF, at(0).isoformat(), {})
    session = await _moved_chat(world, STORE, "web-9")
    # As the sign-in left it: the guest forgot at 5, then liked Olive.
    await world.sessions.change_shopper_memory(
        STORE,
        session,
        lambda _: ShopperMemory(
            colours=("Olive",),
            forgets=1,
            forgotten_at=at(5),
            forget_to_share=at(5),
            said_at={"color:Olive": at(6)},
        ),
    )
    preferences = world.preferences()

    loaded = await _runtime(world, preferences).load_session(
        ChatRequest(session_id=session, store_id=STORE, message="hi")
    )

    assert [r.method for r in world.zory.calls(PREFERENCES_PATH)] == ["GET", "DELETE"]
    assert world.zory.sections == {}
    # What waited to be saved for them was from before: dropped.
    assert world.waiting() == 0
    record = await world.record(STORE, session)
    assert record is not None
    assert (record.colours, record.first_name, record.forget_to_share) == (("Olive",), None, None)
    assert liked(loaded.envelope.state) == ["Olive"]

    await preferences.after_turn(
        world.sessions, store_id=STORE, session_id=session, shopper=CREDENTIALS
    )
    await world.flush()
    assert world.zory.sections["taste"]["value"]["colours"] == ["Olive"]
    assert "first_name" not in world.zory.sections


async def test_a_forget_zory_did_not_take_is_told_on_a_later_turn() -> None:
    world = World()
    session = f"{SHOPPER}.web-1"
    await world.turn(STORE, session, BEIGE_RECORD)
    world.zory.status = 503

    await world.turn(STORE, session, forgotten())

    record = await world.record(STORE, session)
    assert record is not None and record.forget_to_share is not None
    world.zory.status = 200
    world.preference_settings = world.preference_settings.model_copy(
        update={"retry_read_after_s": 0}
    )
    await _turn(world, session, None)

    record = await world.record(STORE, session)
    assert record is not None and record.forget_to_share is None
    assert world.zory.forgotten_at is not None
    # One refused while Zory was down, one taken.
    assert len([r for r in world.zory.requests if r.method == "DELETE"]) == 2


async def test_a_forget_zory_already_heard_of_is_not_told_twice() -> None:
    world = World()
    session = f"{SHOPPER}.web-1"
    world.zory.forgotten_at = at(6)
    world.zory.sections = {"taste": {"value": {"colours": ["Grey"]}, "at": at(7).isoformat()}}
    await world.sessions.change_shopper_memory(
        STORE,
        session,
        lambda _: ShopperMemory(forgets=1, forgotten_at=at(5), forget_to_share=at(5)),
    )

    await world.turn(STORE, session)

    assert not [r for r in world.zory.requests if r.method == "DELETE"]
    record = await world.record(STORE, session)
    assert record is not None
    assert (record.colours, record.forget_to_share) == (("Grey",), None)


async def test_what_was_saved_after_a_shared_forget_survives_the_next_chat_elsewhere() -> None:
    world = World()
    session = f"{SHOPPER}.web-1"
    await world.turn(STORE, session, forgotten(colours=("Olive",)))
    await world.turn(STORE, session)
    await world.flush()

    await world.turn(151, f"{SHOPPER}.web-2")

    record = await world.record(151, f"{SHOPPER}.web-2")
    assert record is not None and record.colours == ("Olive",)


async def test_a_conversation_naming_no_shopper_never_asks_zory() -> None:
    world = World()

    await world.turn(STORE, "console-chat", BEIGE_RECORD)

    assert world.zory.requests == []


# ── the reply that welcomes them back clears it ─────────────────────────────


async def test_the_chat_reply_saved_after_sign_in_ends_the_welcome() -> None:
    world = World()
    session = await _moved_chat(world, STORE, "web-9")
    await world.sessions.change_shopper_memory(
        STORE, session, lambda _: ShopperMemory(first_name="Huda", styles=("Modern",))
    )
    runtime = _runtime(world, world.preferences())
    request = ChatRequest(
        session_id=session, store_id=STORE, message="hi", expected_session_revision=2
    )
    loaded = await runtime.load_session(request)
    assert loaded.envelope.state.welcome_back

    await runtime.persist(
        request,
        loaded,
        AgentTurn(
            state=loaded.envelope.state,
            response=CustomerResponse(message="Welcome back, Huda!"),
            presentation=None,
            owner=AgentPersona.SARA,
            handoffs=(AgentPersona.SARA,),
            language=ReplyLanguage.EN,
            picks=None,
            liked=None,
            cart=None,
        ),
    )

    saved = await world.sessions.load(STORE, session)
    assert saved is not None
    assert (saved.state.signed_in_from, saved.state.welcome_back) == (None, False)
    assert saved.state.forgets_seen_by == SHOPPER
    # The next turn is an ordinary one: Zory is not read again.
    reads = len(world.zory.calls(PREFERENCES_PATH))
    await runtime.load_session(
        ChatRequest(session_id=session, store_id=STORE, message="and", expected_session_revision=3)
    )
    assert len(world.zory.calls(PREFERENCES_PATH)) == reads
