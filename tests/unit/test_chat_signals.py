"""How a shopper feels in a chat (docs/same-store-memory-plan.md, Part C): what
they say is noted as a signal, what they do is counted by code, every agent
reacts to it in this chat, and each is kept with their memory as an event for
phase 2 - never carried into another chat."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

from app.agents.views import session_brief
from app.agents.work import ToolStatus, TurnWork
from app.core.config import SessionSettings, SignalSettings
from app.repositories.sessions import SessionStore
from app.schemas.agent_state import (
    ActiveSearchState,
    AgentStateV1,
    ChatSignal,
    ProductInteractionState,
    RoomProjectState,
    RoomSwapState,
    ShopperMemory,
    Streaks,
)
from app.schemas.discovery import ProductSearchRequest
from app.schemas.language import ReplyLanguage
from app.schemas.resolution import ResolvedProductReference
from app.schemas.retailer import RetailerContext
from app.schemas.session_adoption import ConversationAdoptionRequest
from app.services.agent_state import forget_shopper, note_signal
from app.services.chat_signals import compared, counted
from app.services.cross_sell import plain_shopper
from app.services.session_turns import commit_state, load_for_turn, remember_turn
from app.services.shopper_record import applied, merged_memory, starting_chat, turn_changes
from redis.asyncio import Redis

from tests.unit.agents.fakes import (
    FakeHydration,
    FakeReferences,
    agent_services,
    real_loop,
    tool_context,
)
from tests.unit.test_chat_api import FakeSessionStore
from tests.unit.test_conversation_adoption import ACCOUNT, GUEST, MemoryRedis
from tests.unit.test_conversation_adoption import _service as adoption_service

STORE = 50
SHOPPER = "abcabcabcabcabc1"
CHAT = f"{SHOPPER}.web-one"
LOOP = real_loop()
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
LIMITS = SignalSettings(turned_down_in_a_row=3, searches_without_a_pick=3, compared_again=1)


def _signal(kind: str = "price_too_high", **extra: Any) -> ChatSignal:
    return ChatSignal(kind=cast(Any, kind), at=extra.pop("at", NOW), **extra)


def _with(**interaction: Any) -> AgentStateV1:
    return AgentStateV1(product_interaction=ProductInteractionState(**interaction))


async def _note(args: dict[str, Any], state: AgentStateV1, product: int | None = None) -> Any:
    tool = LOOP._registry.get("note_signal")
    assert tool is not None and tool.handler is not None
    services = agent_services(
        hydration=FakeHydration(available=(11,)),
        references=FakeReferences(default=ResolvedProductReference(product_id=product or 11)),
    )
    return await tool.handler(
        tool.args.model_validate(args), tool_context(services), TurnWork.starting(state)
    )


# ── what they say ───────────────────────────────────────────────────────────


def test_every_agent_notes_signals_beside_its_reply() -> None:
    tool = LOOP._registry.get("note_signal")

    assert tool is not None and tool.beside_reply
    assert {p.value for p in tool.owners} == {"sara", "nora", "salman", "faysal"}


async def test_a_price_too_high_is_noted_with_its_product() -> None:
    outcome = await _note(
        {
            "kind": "price_too_high",
            "which": {"kind": "presented_ordinal", "position": 2},
            "about": "for a sofa",
        },
        AgentStateV1(),
    )

    (signal,) = outcome.state.signals
    assert (signal.kind, signal.product_id, signal.about, signal.source) == (
        "price_too_high",
        11,
        "for a sofa",
        "said",
    )


async def test_a_signal_with_figures_is_sent_back_to_be_said_in_words() -> None:
    outcome = await _note({"kind": "in_a_hurry", "about": "by the 5th"}, AgentStateV1())

    assert (outcome.status, outcome.code) == (ToolStatus.INVALID, "say_it_in_words")


def test_the_same_signal_is_noted_once_and_only_the_newest_kept() -> None:
    state = note_signal(AgentStateV1(), _signal())
    assert note_signal(state, _signal(at=NOW + timedelta(minutes=1))) is state

    for n in range(15):
        state = note_signal(state, _signal("hesitating", about=f"take {chr(97 + n)}"))
    assert len(state.signals) == 12
    assert state.signals[-1].about == "take o"


# ── what they do ────────────────────────────────────────────────────────────


def test_turning_down_one_after_another_is_going_in_circles() -> None:
    before = _with(turned_down_product_ids=(1, 2))
    before = before.model_copy(update={"streaks": Streaks(turned_down_in_a_row=2)})
    after = before.model_copy(
        update={
            "product_interaction": before.product_interaction.model_copy(
                update={"turned_down_product_ids": (1, 2, 3)}
            )
        }
    )

    state = counted(before, after, LIMITS, NOW)

    assert state.streaks.turned_down_in_a_row == 3
    assert state.going_in_circles == ("turned_down_in_a_row",)
    (signal,) = state.signals
    assert (signal.kind, signal.source, signal.about) == (
        "going_in_circles",
        "counted",
        "turned_down_in_a_row",
    )
    # Still going in circles the next turn: noted once, not again.
    assert counted(state, state, LIMITS, NOW).signals == state.signals


def test_anything_liked_or_added_starts_the_counts_again() -> None:
    before = AgentStateV1(
        streaks=Streaks(turned_down_in_a_row=5, searches_without_a_pick=4),
        going_in_circles=("turned_down_in_a_row", "searches_without_a_pick"),
    )
    liked = before.model_copy(
        update={"product_interaction": ProductInteractionState(liked_product_ids=(9,))}
    )

    state = counted(before, liked, LIMITS, NOW)

    assert state.streaks == Streaks()
    assert state.going_in_circles == ()


def test_list_after_list_with_nothing_picked_is_counted() -> None:
    state = AgentStateV1()
    for list_number in range(1, 4):
        state = counted(state, _shown(state, list_number), LIMITS, NOW)

    assert state.streaks.searches_without_a_pick == 3
    assert "searches_without_a_pick" in state.going_in_circles


def test_without_limits_counts_move_and_only_a_pick_changes_the_circles() -> None:
    before = AgentStateV1(going_in_circles=("turned_down_in_a_row",))
    turned = before.model_copy(
        update={"product_interaction": ProductInteractionState(turned_down_product_ids=(4,))}
    )

    state = counted(before, turned, None, NOW)

    assert state.streaks.turned_down_in_a_row == 1
    assert state.going_in_circles == ("turned_down_in_a_row",)


# ── kept for phase 2, never carried ─────────────────────────────────────────


def test_new_signals_become_events_in_their_record() -> None:
    before = note_signal(AgentStateV1(), _signal("hesitating"))
    after = note_signal(before, _signal("price_too_high", product_id=3))

    record = applied(ShopperMemory(), turn_changes(before, after))

    assert [e.kind for e in record.events] == ["price_too_high"]


def test_only_the_newest_events_are_kept() -> None:
    events = tuple(_signal(at=NOW + timedelta(minutes=n), kind="hesitating") for n in range(5))
    record = ShopperMemory(events=events[:3])
    after = AgentStateV1(signals=events[3:])

    kept = applied(record, turn_changes(AgentStateV1(), after), events_kept=4)

    assert kept.events == events[1:]


def test_a_new_chat_never_reads_the_events() -> None:
    record = ShopperMemory(colours=("Beige",), events=(_signal(),))

    state = starting_chat(AgentStateV1(), record)

    assert state.signals == ()
    assert state.from_before is not None and state.from_before.events == ()
    assert ShopperMemory(events=(_signal(),)).remembers_nothing


def test_forgetting_everything_takes_the_signals_and_events_too() -> None:
    state = note_signal(AgentStateV1(streaks=Streaks(turned_down_in_a_row=2)), _signal())

    forgotten = forget_shopper(state)

    assert (forgotten.signals, forgotten.streaks) == ((), Streaks())
    record = applied(ShopperMemory(events=(_signal(),)), turn_changes(state, forgotten))
    assert record.events == ()


def test_a_guest_who_signs_in_brings_their_events_in_order() -> None:
    early, late = _signal(at=NOW), _signal("hesitating", at=NOW + timedelta(hours=1))

    merged = merged_memory(ShopperMemory(events=(late,)), ShopperMemory(events=(early,)))

    assert merged.events == (early, late)


async def test_a_committed_turn_keeps_its_signals_and_counts() -> None:
    sessions = FakeSessionStore()
    typed = cast(SessionStore, sessions)
    loaded = await load_for_turn(typed, store_id=STORE, session_id=CHAT, expected_revision=None)
    said = note_signal(loaded.envelope.state, _signal("wants_a_person"))

    await commit_state(typed, store_id=STORE, session_id=CHAT, loaded=loaded, state=said)

    assert [e.kind for e in sessions.memories[(STORE, SHOPPER)].events] == ["wants_a_person"]
    saved = sessions.saved[(STORE, CHAT)].state
    assert [s.kind for s in saved.signals] == ["wants_a_person"]


async def test_a_chat_with_no_shopper_keeps_its_signals_but_no_events() -> None:
    sessions = FakeSessionStore()

    await remember_turn(
        cast(SessionStore, sessions),
        store_id=STORE,
        session_id="web-console",
        before=AgentStateV1(),
        after=note_signal(AgentStateV1(), _signal()),
    )

    assert sessions.memories == {}


def test_the_limits_are_settings() -> None:
    assert SessionSettings().signals.turned_down_in_a_row == 4


# ── what the agents see ─────────────────────────────────────────────────────


async def test_every_agent_sees_what_they_said_and_never_going_in_circles() -> None:
    services = agent_services(hydration=FakeHydration(available=(11,)))
    state = note_signal(AgentStateV1(), _signal(product_id=11, about="for us"))
    state = note_signal(
        state, _signal("going_in_circles", source="counted", about="turned_down_in_a_row")
    )
    state = state.model_copy(update={"going_in_circles": ("turned_down_in_a_row",)})

    brief = (await session_brief(services, state, tool_context(services))).context()

    assert brief["signals"] == {
        "noted": [{"kind": "price_too_high", "about": "for us", "product": "Sofa 11"}]
    }


async def test_going_in_circles_alone_shows_the_agents_nothing() -> None:
    services = agent_services()
    state = AgentStateV1(
        signals=(_signal("going_in_circles", source="counted", about="compared_again"),),
        going_in_circles=("compared_again",),
    )

    brief = (await session_brief(services, state, tool_context(services))).context()

    assert "signals" not in brief


async def test_a_calm_chat_shows_no_signals() -> None:
    services = agent_services()

    brief = (await session_brief(services, AgentStateV1(), tool_context(services))).context()

    assert "signals" not in brief


def test_the_same_products_compared_again_go_in_circles() -> None:
    once = compared(AgentStateV1(), frozenset(), (1, 2))
    twice = compared(once, frozenset({1, 2}), (2, 1))
    other = compared(twice, frozenset({1, 2}), (1, 3))

    assert (once.streaks.compared_again, twice.streaks.compared_again) == (0, 1)
    assert other.streaks.compared_again == 0
    assert counted(once, twice, LIMITS, NOW).going_in_circles == ("compared_again",)


# ── what the step 3 review found ────────────────────────────────────────────


def _shown(state: AgentStateV1, product: int, **search: Any) -> AgentStateV1:
    """A new list on screen, from a search marked as `search` says."""
    active = ActiveSearchState(
        request=ProductSearchRequest(commerce_category="seating", commerce_subcategory="sofa"),
        revision=product,
        **search,
    )
    return state.model_copy(
        update={
            "active_search": active,
            "product_interaction": ProductInteractionState(
                presented_product_ids=(product,), presented_search_revision=product
            ),
        }
    )


def test_only_searches_they_asked_for_count_as_searches() -> None:
    theirs = counted(AgentStateV1(), _shown(AgentStateV1(), 1), LIMITS, NOW)
    grid = counted(AgentStateV1(), _shown(AgentStateV1(), 1, one_per_kind=True), LIMITS, NOW)
    goes_with = counted(
        AgentStateV1(), _shown(AgentStateV1(), 1, ordered_by_pick=True), LIMITS, NOW
    )
    options = _shown(AgentStateV1(), 1).model_copy(
        update={
            "room_swap": RoomSwapState(
                bundle_ordinal=1,
                role="rug",
                bundle_revision=1,
                request=ProductSearchRequest(
                    commerce_category="decor", commerce_subcategory="carpet"
                ),
            )
        }
    )

    assert theirs.streaks.searches_without_a_pick == 1
    assert grid.streaks.searches_without_a_pick == 0
    assert goes_with.streaks.searches_without_a_pick == 0
    assert counted(AgentStateV1(), options, LIMITS, NOW).streaks.searches_without_a_pick == 0


def test_comparing_the_same_pair_counts_once_a_turn_and_needs_a_third_look() -> None:
    assert SessionSettings().signals.compared_again == 2
    once = compared(AgentStateV1(), frozenset(), (1, 2))
    again = compared(once, frozenset({1, 2}), (1, 2))
    same_turn = compared(again, frozenset({1, 2}), (1, 2), already_this_turn=True)

    assert same_turn.streaks.compared_again == 1
    assert counted(once, again, SessionSettings().signals, NOW).going_in_circles == ()


async def test_a_guest_who_only_showed_how_they_feel_brings_it_on_sign_in() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    await store.change_shopper_memory(STORE, GUEST, lambda _: ShopperMemory(events=(_signal(),)))
    redis.values[f"zory:store:{STORE}:session:{GUEST}"] = '{"session_revision": 1}'

    await adoption_service(redis).adopt(
        RetailerContext(store_id=STORE),
        ConversationAdoptionRequest(store_id=STORE, from_session_id=GUEST, to_session_id=ACCOUNT),
    )

    account = await store.shopper_memory(STORE, ACCOUNT)
    assert account is not None and [e.kind for e in account.events] == ["price_too_high"]


def test_a_signal_is_recorded_before_a_forget_in_the_same_step() -> None:
    assert LOOP._step_order({"name": "note_signal"}) == 0
    assert LOOP._step_order({"name": "forget_me"}) == 1


async def test_an_arabic_chat_names_the_product_in_arabic() -> None:
    services = agent_services(hydration=FakeHydration(available=(11,)))
    state = note_signal(AgentStateV1(), _signal(product_id=11))

    brief = await session_brief(services, state, tool_context(services, language=ReplyLanguage.AR))

    assert brief.context()["signals"]["noted"][0]["product"] == "كنبة"


def test_the_saved_event_keeps_no_words_of_theirs() -> None:
    disliked = _signal("product_objection", product_id=3, what="fabric", about="before the baby")
    counted_one = _signal("going_in_circles", source="counted", about="compared_again")
    after = note_signal(note_signal(AgentStateV1(), disliked), counted_one)

    events = applied(None, turn_changes(AgentStateV1(), after)).events

    assert [(e.kind, e.what, e.about) for e in events] == [
        ("product_objection", "fabric", None),
        ("going_in_circles", None, "compared_again"),
    ]
    # In this chat, the agents still have their words.
    assert after.signals[0].about == "before the baby"


# ── what the phase 1 review found ───────────────────────────────────────────


async def test_the_signal_tool_never_tells_an_agent_of_going_in_circles() -> None:
    circling = AgentStateV1(
        signals=(_signal("going_in_circles", source="counted", about="compared_again"),)
    )

    outcome = await _note({"kind": "hesitating"}, circling)

    assert outcome.facts["this_chat"] == ["hesitating"]


def test_a_shopper_who_said_how_they_feel_never_shares_a_plan() -> None:
    disliked = note_signal(AgentStateV1(), _signal("product_objection", what="fabric"))
    counted_only = AgentStateV1(
        signals=(_signal("going_in_circles", source="counted", about="compared_again"),)
    )

    assert plain_shopper(disliked) is False
    assert plain_shopper(counted_only) is True


def test_work_on_the_room_is_progress_never_going_in_circles() -> None:
    before = AgentStateV1(
        streaks=Streaks(searches_without_a_pick=4),
        room_project=RoomProjectState(room_kind="living_room", bundle_revision=3),
    )
    shown = _shown(before, 9)
    after = shown.model_copy(
        update={"room_project": RoomProjectState(room_kind="living_room", bundle_revision=4)}
    )

    assert counted(before, after, LIMITS, NOW).streaks == Streaks()
