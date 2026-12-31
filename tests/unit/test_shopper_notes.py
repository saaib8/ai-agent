"""What a shopper tells us about their home and life (docs/same-store-memory-plan.md,
Part B): notes and their first name, kept for their next chat in this store;
materials put last for one search; and a message about their home kept from
ranking the cards."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from app.agents.views import session_brief
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.repositories.sessions import SessionStore
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import MAX_NOTES, AgentStateV1, ShopperMemory, ShopperNote
from app.schemas.query import RankingLean
from app.services.agent_state import forget_shopper, remember_about_them
from app.services.cross_sell import plain_shopper
from app.services.session_turns import commit_state, load_for_turn
from app.services.shopper_record import applied, merged_memory, starting_chat, turn_changes

from tests.unit.agents.fakes import (
    FakeHydration,
    FakePipeline,
    agent_services,
    real_loop,
    tool_context,
)
from tests.unit.test_chat_api import FakeSessionStore

STORE = 50
SHOPPER = "fedcba9876543210"
CHAT = f"{SHOPPER}.web-one"
LOOP = real_loop()
CATS = ShopperNote(topic="household", words="two cats that scratch")
RENTED = ShopperNote(topic="home", words="rented, no drilling")


async def _note(args: dict[str, Any], state: AgentStateV1) -> Any:
    tool = LOOP._registry.get("note_about_them")
    assert tool is not None and tool.handler is not None
    return await tool.handler(
        tool.args.model_validate(args), tool_context(agent_services()), TurnWork.starting(state)
    )


def _typed(sessions: FakeSessionStore) -> SessionStore:
    return cast(SessionStore, sessions)


# ── the tool ────────────────────────────────────────────────────────────────


def test_every_agent_keeps_notes_beside_its_reply() -> None:
    tool = LOOP._registry.get("note_about_them")

    assert tool is not None and tool.beside_reply
    assert {p.value for p in tool.owners} == {"sara", "nora", "salman", "faysal"}


async def test_notes_and_a_first_name_are_kept_in_their_words() -> None:
    outcome = await _note(
        {
            "add": [
                {"topic": "household", "words": "two cats that scratch"},
                {"topic": "home", "words": "rented, no drilling"},
            ],
            "first_name": "Huda",
        },
        AgentStateV1(),
    )

    said = outcome.state.customer_preferences
    assert said.notes == (CATS, RENTED)
    assert said.first_name == "Huda"


async def test_a_note_said_again_is_not_doubled_and_one_is_forgotten_by_place() -> None:
    state = remember_about_them(AgentStateV1(), add=(CATS, RENTED))

    again = remember_about_them(
        state, add=(ShopperNote(topic="household", words="Two  cats that SCRATCH"),)
    )
    # Said again, it is the newest: it moves to the end, never doubled.
    assert [n.topic for n in again.customer_preferences.notes] == ["home", "household"]

    forgot = remember_about_them(again, forget=(1,))
    assert [n.words for n in forgot.customer_preferences.notes] == ["Two  cats that SCRATCH"]


def test_only_the_newest_notes_are_kept() -> None:
    notes = tuple(
        ShopperNote(topic="likes", words=f"likes number {chr(97 + n)}") for n in range(13)
    )

    state = remember_about_them(AgentStateV1(), add=notes[:3])
    for note in notes[3:]:
        state = remember_about_them(state, add=(note,))

    kept = state.customer_preferences.notes
    assert len(kept) == MAX_NOTES
    assert kept[-1] == notes[-1]


async def test_a_note_with_figures_is_sent_back_to_be_said_in_words() -> None:
    outcome = await _note(
        {"add": [{"topic": "home", "words": "3rd floor, no lift"}]}, AgentStateV1()
    )

    assert (outcome.status, outcome.code) == (ToolStatus.INVALID, "say_it_in_words")


async def test_only_a_first_name_is_kept_as_a_name() -> None:
    outcome = await _note({"first_name": "huda@example.com"}, AgentStateV1())

    assert (outcome.status, outcome.code) == (ToolStatus.INVALID, "not_a_first_name")


async def test_their_name_can_be_forgotten() -> None:
    named = remember_about_them(AgentStateV1(), first_name="Huda")

    outcome = await _note({"forget_first_name": True}, named)

    assert outcome.state.customer_preferences.first_name is None


# ── memory ──────────────────────────────────────────────────────────────────


def test_notes_and_their_name_go_into_the_record_as_changes() -> None:
    before = remember_about_them(AgentStateV1(), add=(CATS,), first_name="Huda")
    record = applied(None, turn_changes(AgentStateV1(), before))
    assert (record.notes, record.first_name) == ((CATS,), "Huda")

    after = remember_about_them(before, add=(RENTED,), forget=(1,))
    record = applied(record, turn_changes(before, after))
    assert record.notes == (RENTED,)
    assert record.first_name == "Huda"


def test_an_old_chat_cannot_bring_back_a_forgotten_note() -> None:
    record = ShopperMemory(notes=(RENTED,))
    old_chat = remember_about_them(AgentStateV1(), add=(CATS, RENTED))
    a_later_turn = old_chat.model_copy(update={"memory_forgotten": 0})

    assert applied(record, turn_changes(old_chat, a_later_turn)) == record


def test_a_new_chat_starts_knowing_them() -> None:
    record = ShopperMemory(notes=(CATS,), first_name="Huda")

    state = starting_chat(AgentStateV1(), record)

    said = state.customer_preferences
    assert (said.notes, said.first_name) == ((CATS,), "Huda")


def test_forgetting_everything_takes_notes_and_name_too() -> None:
    state = starting_chat(AgentStateV1(), ShopperMemory(notes=(CATS,), first_name="Huda"))

    forgotten = forget_shopper(state)

    assert forgotten.customer_preferences.notes == ()
    assert forgotten.customer_preferences.first_name is None
    record = applied(state.from_before, turn_changes(state, forgotten))
    assert (record.notes, record.first_name, record.forgets) == ((), None, 1)
    assert record.remembers_nothing


def test_a_guest_who_signs_in_brings_their_notes_and_the_newer_name_wins() -> None:
    earlier, later = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 2, tzinfo=UTC)
    account = ShopperMemory(notes=(RENTED,), first_name="Huda", said_at={"first_name": later})
    guest = ShopperMemory(notes=(CATS, RENTED), first_name="H", said_at={"first_name": earlier})

    merged = merged_memory(account, guest)

    assert {n.key() for n in merged.notes} == {CATS.key(), RENTED.key()}
    assert merged.first_name == "Huda"
    renamed = guest.model_copy(update={"said_at": {"first_name": later + timedelta(days=1)}})
    assert merged_memory(account, renamed).first_name == "H"


async def test_a_committed_note_reaches_their_next_chat() -> None:
    sessions = FakeSessionStore()
    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=CHAT, expected_revision=None
    )

    await commit_state(
        _typed(sessions),
        store_id=STORE,
        session_id=CHAT,
        loaded=loaded,
        state=remember_about_them(loaded.envelope.state, add=(CATS,), first_name="Huda"),
    )
    nxt = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=f"{SHOPPER}.web-two", expected_revision=None
    )

    said = nxt.envelope.state.customer_preferences
    assert (said.notes, said.first_name) == ((CATS,), "Huda")


def test_a_shopper_with_notes_gets_a_plan_of_their_own() -> None:
    assert plain_shopper(remember_about_them(AgentStateV1(), add=(CATS,))) is False


# ── what the agents read ────────────────────────────────────────────────────


async def test_every_agent_reads_about_them_in_their_words() -> None:
    services = agent_services()
    state = remember_about_them(AgentStateV1(), add=(CATS, RENTED), first_name="Huda")

    brief = (await session_brief(services, state, tool_context(services))).context()

    assert brief["about_them"] == {
        "first_name": "Huda",
        "notes": [
            {"topic": "household", "said": "two cats that scratch"},
            {"topic": "home", "said": "rented, no drilling"},
        ],
    }


async def test_nothing_about_them_shows_nothing() -> None:
    services = agent_services()

    brief = (await session_brief(services, AgentStateV1(), tool_context(services))).context()

    assert "about_them" not in brief


# ── the search ──────────────────────────────────────────────────────────────


SOFAS = {"commerce_category": "seating", "commerce_subcategory": "sofa"}


async def _search(args: dict[str, Any], work: TurnWork, pipeline: FakePipeline) -> Any:
    tool = LOOP._registry.get("search_products")
    assert tool is not None and tool.handler is not None
    services = agent_services(pipeline=pipeline, hydration=FakeHydration(available=(10, 11)))
    context = tool_context(services, customer_said="I have two cats. Show me sofas")
    return await tool.handler(tool.args.model_validate(args), context, work)


async def test_materials_to_avoid_go_last_in_this_search_and_its_pages() -> None:
    pipeline = FakePipeline(ids=(10, 11))
    work = TurnWork.starting(AgentStateV1())

    outcome = await _search(
        {"search": SOFAS, "materials_to_avoid": ["Velvet", "Silk"]}, work, pipeline
    )

    assert pipeline.calls[-1].lean.avoid_materials == ("Silk", "Velvet")
    assert outcome.state.active_search.lean.avoid_materials == ("Silk", "Velvet")
    assert outcome.facts["put_last_materials"] == ["Silk", "Velvet"]


async def test_their_message_ranks_the_search_by_default() -> None:
    pipeline = FakePipeline(ids=(10,))

    await _search({"search": SOFAS}, TurnWork.starting(AgentStateV1()), pipeline)

    assert pipeline.calls[-1].customer_words == "I have two cats. Show me sofas"


async def test_a_message_about_their_home_does_not_rank_the_search() -> None:
    pipeline = FakePipeline(ids=(10,))

    await _search(
        {"search": SOFAS, "rank_by_their_words": False}, TurnWork.starting(AgentStateV1()), pipeline
    )

    assert pipeline.calls[-1].customer_words is None


async def test_a_note_made_earlier_this_turn_keeps_their_words_out_too() -> None:
    pipeline = FakePipeline(ids=(10,))
    work = TurnWork.starting(AgentStateV1())
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA,
            tool="note_about_them",
            status=ToolStatus.OK,
            facts={"added": ["household"]},
        )
    )

    await _search({"search": SOFAS}, work, pipeline)

    assert pipeline.calls[-1].customer_words is None


# ── what the step 2 review found ────────────────────────────────────────────


def test_empty_new_fields_are_left_out_of_what_is_saved() -> None:
    saved = json.loads(ShopperMemory(colours=("Beige",)).model_dump_json())
    lean = json.loads(RankingLean().model_dump_json())

    assert {"notes", "first_name", "forgets"}.isdisjoint(saved)
    assert {"said_avoid_materials", "avoid_materials"}.isdisjoint(lean)


async def test_a_name_or_a_city_leaves_their_words_ranking_the_search() -> None:
    pipeline = FakePipeline(ids=(10,))
    work = TurnWork.starting(AgentStateV1())
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA,
            tool="note_about_them",
            status=ToolStatus.OK,
            facts={"added": ["delivery"], "first_name": "Huda"},
        )
    )

    await _search({"search": SOFAS}, work, pipeline)

    assert pipeline.calls[-1].customer_words == "I have two cats. Show me sofas"


def test_what_they_said_is_recorded_before_the_search_beside_it() -> None:
    names = ("search_products", "note_about_them", "remember_taste", "set_pick_room", "respond")
    order = {name: LOOP._step_order({"name": name}) for name in names}

    assert order["note_about_them"] == order["remember_taste"] == 0
    # A room tag still follows the add it tags, in the order the model wrote.
    assert order["search_products"] == order["set_pick_room"] == 1
    assert order["respond"] == 2


async def test_materials_to_avoid_never_override_an_order_they_asked_for() -> None:
    pipeline = FakePipeline(ids=(10, 11))

    outcome = await _search(
        {"search": {**SOFAS, "sort": "price_asc"}, "materials_to_avoid": ["Velvet"]},
        TurnWork.starting(AgentStateV1()),
        pipeline,
    )

    lean = pipeline.calls[-1].lean
    assert lean is None or not lean.avoid_materials
    assert "materials_not_put_last" in outcome.facts


async def test_the_same_materials_in_another_order_are_the_same_search() -> None:
    first, second = FakePipeline(ids=(10,)), FakePipeline(ids=(10,))
    await _search(
        {"search": SOFAS, "materials_to_avoid": ["Velvet", "Silk"]},
        TurnWork.starting(AgentStateV1()),
        first,
    )
    await _search(
        {"search": SOFAS, "materials_to_avoid": ["Silk", "Velvet"]},
        TurnWork.starting(AgentStateV1()),
        second,
    )

    assert first.calls[-1].lean == second.calls[-1].lean


async def test_forgetting_in_one_chat_reaches_a_chat_already_open() -> None:
    sessions = FakeSessionStore()
    sessions.memories[(STORE, SHOPPER)] = ShopperMemory(colours=("Beige",), notes=(CATS,))
    old = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=CHAT, expected_revision=None
    )
    await commit_state(
        _typed(sessions), store_id=STORE, session_id=CHAT, loaded=old, state=old.envelope.state
    )
    other = f"{SHOPPER}.web-two"
    asked = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=other, expected_revision=None
    )
    forgot = remember_about_them(forget_shopper(asked.envelope.state), first_name="Huda")
    await commit_state(
        _typed(sessions), store_id=STORE, session_id=other, loaded=asked, state=forgot
    )

    reopened = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=CHAT, expected_revision=1
    )
    state = reopened.envelope.state
    assert state.customer_preferences == AgentStateV1().customer_preferences
    assert state.from_before is None
    await commit_state(
        _typed(sessions), store_id=STORE, session_id=CHAT, loaded=reopened, state=state
    )
    record = sessions.memories[(STORE, SHOPPER)]
    assert (record.first_name, record.forgets) == ("Huda", 1)
    assert record.forgotten_at is not None

    again = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=other, expected_revision=1
    )
    # The chat that asked keeps what was said after the ask.
    assert again.envelope.state.customer_preferences.first_name == "Huda"
