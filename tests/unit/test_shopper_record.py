"""What a shopper told us in this store, carried into their next chat
(docs/same-store-memory-plan.md, step 1).

Each committed turn writes only what it changed of the shopper's taste, sizes
and rooms into a record beside their cart; a new chat starts with that taste
and those sizes, and every agent sees the record as known from before.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, cast

import pytest
from app.agents.views import session_brief
from app.agents.work import ToolStatus, TurnWork
from app.core.config import SessionSettings
from app.repositories.sessions import (
    SHOPPER_CART_KEY_TEMPLATE,
    SHOPPER_MEMORY_KEY_TEMPLATE,
    SessionStore,
)
from app.schemas.agent_state import (
    MAX_REMEMBERED_TASTE,
    AgentStateV1,
    FinishedRoom,
    RememberedRoom,
    RoomProjectState,
    ShopperMemory,
)
from app.schemas.discovery import PriceConstraint, ProductSearchRequest
from app.schemas.geometry import RoomGeometry, RoomMeasurement, RoomMeasurementRole
from app.schemas.product import EligibleProduct
from app.schemas.query import RankingLean, ResolvedSearch
from app.schemas.relaxation import RelaxedCandidate
from app.schemas.retailer import RetailerContext
from app.schemas.session_adoption import ConversationAdoptionRequest
from app.services.agent_state import forget_shopper, remember_taste
from app.services.cross_sell import plain_shopper
from app.services.session_turns import commit_state, load_for_turn
from app.services.shopper_record import (
    applied,
    merged_memory,
    starting_chat,
    turn_changes,
    with_forgets_applied,
)
from app.taxonomy.attributes import AttributeFamily
from redis.asyncio import Redis

from tests.unit.agents.fakes import FakePipeline, agent_services, real_loop, tool_context
from tests.unit.test_chat_api import FakeSessionStore
from tests.unit.test_conversation_adoption import ACCOUNT, GUEST, MemoryRedis
from tests.unit.test_conversation_adoption import _service as adoption_service
from tests.unit.test_semantic_ranking import CONTEXT as RANKING_CONTEXT
from tests.unit.test_semantic_ranking import NAMESPACE, _service
from tests.unit.test_sizes_per_product_type import _saved, _size

STORE = 50
SHOPPER = "0123456789abcdef"
NEW_CHAT = f"{SHOPPER}.web-new"
OLD_CHAT = f"{SHOPPER}.web-old"
LOOP = real_loop()


def _typed(sessions: FakeSessionStore) -> SessionStore:
    return cast(SessionStore, sessions)


def _remember(record: ShopperMemory | None, before: AgentStateV1, after: AgentStateV1) -> Any:
    return applied(record, turn_changes(before, after))


def _plain(record: ShopperMemory | None) -> ShopperMemory | None:
    """`record` without the times it keeps - what it holds, and its forgets."""
    if record is None:
        return None
    return record.model_copy(update={"said_at": {}, "forgotten_at": None, "forget_to_share": None})


def _room(**fields: Any) -> AgentStateV1:
    return AgentStateV1(room_project=RoomProjectState(**fields))


def _sized(length: int, width: int) -> RoomGeometry:
    return RoomGeometry(
        measurements=(
            RoomMeasurement(role=RoomMeasurementRole.ROOM_LENGTH, centimetres=Decimal(length)),
            RoomMeasurement(role=RoomMeasurementRole.ROOM_WIDTH, centimetres=Decimal(width)),
        )
    )


def _budget(amount: int) -> PriceConstraint:
    return PriceConstraint(max_amount=Decimal(amount), currency="SAR")


# ── what a turn changed ─────────────────────────────────────────────────────


def test_a_turn_that_changes_nothing_remembered_writes_nothing() -> None:
    state = remember_taste(AgentStateV1(), colours=("Beige",))

    assert turn_changes(state, state).empty


def test_what_they_like_and_avoid_is_kept_in_approved_values() -> None:
    after = remember_taste(
        AgentStateV1(),
        colours=("Beige",),
        styles=("Modern",),
        materials=("Velvet",),
        avoid_colours=("Grey",),
        avoid_materials=("Glass",),
    )

    record = _remember(None, AgentStateV1(), after)

    assert (record.colours, record.styles, record.materials) == (
        ("Beige",),
        ("Modern",),
        ("Velvet",),
    )
    assert (record.avoid_colours, record.avoid_materials) == (("Grey",), ("Glass",))


def test_liking_what_they_avoided_moves_it_and_forgetting_takes_it_off() -> None:
    record = ShopperMemory(colours=("Beige",), avoid_colours=("Grey",))
    before = remember_taste(AgentStateV1(), colours=("Beige",), avoid_colours=("Grey",))

    liked_grey = remember_taste(before, colours=("Grey",))
    record = _remember(record, before, liked_grey)
    assert (record.colours, record.avoid_colours) == (("Beige", "Grey"), ())

    forgot = remember_taste(liked_grey, forget=("Beige",))
    record = _remember(record, liked_grey, forgot)
    assert record.colours == ("Grey",)


def test_an_old_chat_reopened_cannot_put_back_what_they_changed_since() -> None:
    """The old chat still likes Beige; another chat since avoided it. A turn
    in the old chat about something else leaves the record's avoid alone."""
    record = ShopperMemory(avoid_colours=("Beige",))
    old_chat = remember_taste(AgentStateV1(), colours=("Beige",))
    a_turn_about_the_room = old_chat.model_copy(
        update={"room_project": RoomProjectState(room_kind="bedroom")}
    )

    record = _remember(record, old_chat, a_turn_about_the_room)

    assert (record.colours, record.avoid_colours) == ((), ("Beige",))


def test_each_taste_list_keeps_only_its_newest_values() -> None:
    colours = [f"C{n}" for n in range(MAX_REMEMBERED_TASTE + 3)]
    record = ShopperMemory(colours=tuple(colours[:MAX_REMEMBERED_TASTE]))
    before = AgentStateV1()
    after = remember_taste(before, colours=colours[MAX_REMEMBERED_TASTE:])

    record = _remember(record, before, after)

    assert len(record.colours) == MAX_REMEMBERED_TASTE
    assert record.colours[-3:] == tuple(colours[-3:])
    assert "C0" not in record.colours


def test_sizes_are_kept_per_kind_and_any_size_drops_them() -> None:
    sofa = _saved("sofa", _size("220"))
    with_size = AgentStateV1().model_copy(
        update={
            "customer_preferences": AgentStateV1().customer_preferences.model_copy(
                update={"measurements_by_type": (sofa,)}
            )
        }
    )

    record = _remember(None, AgentStateV1(), with_size)
    assert record.sizes == (sofa,)

    record = _remember(record, with_size, AgentStateV1())
    assert record.sizes == ()


def test_a_room_said_again_changes_only_what_was_said_again() -> None:
    first = _room(room_kind="living_room", geometry=_sized(500, 400), budget=_budget(15000))
    record = _remember(None, AgentStateV1(), first)

    new_budget = first.model_copy(
        update={
            "room_project": cast(RoomProjectState, first.room_project).model_copy(
                update={"budget": _budget(12000)}
            )
        }
    )
    record = _remember(record, first, new_budget)

    (room,) = record.rooms
    assert room.room == "living room"
    assert room.geometry == _sized(500, 400)
    assert room.budget == _budget(12000)


def test_two_rooms_are_two_records_and_the_newest_comes_last() -> None:
    living = _room(room_kind="living_room", budget=_budget(15000))
    bedroom = _room(room_kind="bedroom", geometry=_sized(400, 350))

    record = _remember(None, AgentStateV1(), living)
    record = _remember(record, living, bedroom)

    assert [r.room for r in record.rooms] == ["living room", "bedroom"]
    assert record.rooms[0].budget == _budget(15000)
    assert record.rooms[1].budget is None


def test_a_room_with_no_name_is_not_remembered() -> None:
    assert turn_changes(AgentStateV1(), _room(budget=_budget(9000))).empty


def test_a_finished_room_is_remembered_with_its_products() -> None:
    before = _room(room_kind="bedroom")
    after = AgentStateV1(
        finished_rooms=(
            FinishedRoom(room_kind="bedroom", room_words="bedroom", product_ids=(4, 5)),
        )
    )

    record = _remember(None, before, after)

    (room,) = record.rooms
    assert (room.design, room.in_cart, room.finished) == ((4, 5), True, True)


# ── a new chat, and a guest who signs in ────────────────────────────────────


def test_a_new_chat_starts_with_their_taste_sizes_and_the_record() -> None:
    sofa = _saved("sofa", _size("220"))
    record = ShopperMemory(
        colours=("Beige",),
        materials=("Velvet",),
        avoid_styles=("Rustic",),
        sizes=(sofa,),
        rooms=(RememberedRoom(room="living room", budget=_budget(15000)),),
    )

    state = starting_chat(AgentStateV1(), record)

    said = state.customer_preferences
    assert {(p.family, p.canonical_value) for p in said.semantic_preferences} == {
        (AttributeFamily.COLOR, "Beige"),
        (AttributeFamily.MATERIAL, "Velvet"),
    }
    assert said.avoid_styles == ("Rustic",)
    assert said.measurements_by_type == (sofa,)
    assert state.from_before == record
    # A room is shown, never made this chat's room until they say so.
    assert state.room_project is None


def test_nothing_remembered_leaves_a_new_chat_as_it_is() -> None:
    state = AgentStateV1()

    assert starting_chat(state, None) is state
    assert starting_chat(state, ShopperMemory()) is state


def test_records_kept_before_times_join_with_the_guest_winning_a_tie() -> None:
    """Neither side knows when it was said: the guest's word is the chat they
    bring, so it wins a tie; what only one side holds is kept."""
    account = ShopperMemory(
        colours=("Beige",),
        rooms=(RememberedRoom(room="bedroom", budget=_budget(8000)),),
    )
    guest = ShopperMemory(
        colours=("Grey",),
        avoid_colours=("Beige",),
        rooms=(
            RememberedRoom(room="bedroom", budget=_budget(5000)),
            RememberedRoom(room="living room"),
        ),
    )

    merged = merged_memory(account, guest)

    assert (merged.colours, merged.avoid_colours) == (("Grey",), ("Beige",))
    assert sorted((r.room, r.budget) for r in merged.rooms) == [
        ("bedroom", _budget(5000)),
        ("living room", None),
    ]


# ── loading and saving a chat ───────────────────────────────────────────────


async def test_a_new_chat_loads_what_they_told_us_and_a_resumed_one_keeps_its_own() -> None:
    sessions = FakeSessionStore()
    sessions.memories[(STORE, SHOPPER)] = ShopperMemory(colours=("Beige",))

    new = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, expected_revision=None
    )
    assert new.envelope.state.from_before == ShopperMemory(colours=("Beige",))

    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=OLD_CHAT, expected_revision=None
    )
    await commit_state(
        _typed(sessions),
        store_id=STORE,
        session_id=OLD_CHAT,
        loaded=loaded,
        state=loaded.envelope.state,
    )
    sessions.memories[(STORE, SHOPPER)] = ShopperMemory(colours=("Grey",))
    resumed = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=OLD_CHAT, expected_revision=1
    )
    assert resumed.envelope.state.from_before == ShopperMemory(colours=("Beige",))


async def test_a_committed_turn_writes_what_it_changed_into_the_record() -> None:
    sessions = FakeSessionStore()
    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, expected_revision=None
    )

    await commit_state(
        _typed(sessions),
        store_id=STORE,
        session_id=NEW_CHAT,
        loaded=loaded,
        state=remember_taste(loaded.envelope.state, avoid_colours=("Grey",)),
    )

    assert sessions.memories[(STORE, SHOPPER)].avoid_colours == ("Grey",)


async def test_a_chat_that_names_no_shopper_keeps_nothing() -> None:
    sessions = FakeSessionStore()
    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id="web-console", expected_revision=None
    )

    await commit_state(
        _typed(sessions),
        store_id=STORE,
        session_id="web-console",
        loaded=loaded,
        state=remember_taste(loaded.envelope.state, colours=("Beige",)),
    )

    assert sessions.memories == {}


async def test_the_record_lives_beside_the_cart_and_every_turn_renews_it() -> None:
    redis = MemoryRedis()
    settings = SessionSettings()
    store = SessionStore(cast(Redis, redis), settings)
    key = SHOPPER_MEMORY_KEY_TEMPLATE.format(store_id=STORE, shopper=SHOPPER)

    await store.change_shopper_memory(STORE, NEW_CHAT, lambda _: ShopperMemory(colours=("Beige",)))
    assert await store.shopper_memory(STORE, NEW_CHAT) == ShopperMemory(colours=("Beige",))
    assert redis.ttls_ms[key] == settings.shopper_cart_ttl_s * 1000

    redis.ttls_ms[key] = 5
    await store._remember_cart(STORE, NEW_CHAT, AgentStateV1())
    cart = SHOPPER_CART_KEY_TEMPLATE.format(store_id=STORE, shopper=SHOPPER)
    assert redis.ttls_ms[key] == redis.ttls_ms[cart] == settings.shopper_cart_ttl_s * 1000


async def test_two_chats_writing_at_once_lose_nothing() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    redis.races = 1
    seen: list[ShopperMemory | None] = []

    def change(record: ShopperMemory | None) -> ShopperMemory:
        seen.append(record)
        return ShopperMemory(colours=("Beige",))

    await store.change_shopper_memory(STORE, NEW_CHAT, change)

    assert len(seen) == 2
    assert await store.shopper_memory(STORE, NEW_CHAT) == ShopperMemory(colours=("Beige",))


async def test_an_unreadable_record_is_read_as_none_and_never_overwritten() -> None:
    """A record a newer version wrote is left for that version, never replaced
    by this turn's change alone."""
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    key = SHOPPER_MEMORY_KEY_TEMPLATE.format(store_id=STORE, shopper=SHOPPER)
    newer = '{"colours": ["Beige"], "signals": [{"kind": "price_too_high"}]}'
    redis.values[key] = newer

    assert await store.shopper_memory(STORE, NEW_CHAT) is None

    await store.change_shopper_memory(STORE, NEW_CHAT, lambda _: ShopperMemory(colours=("Grey",)))
    assert redis.values[key] == newer


async def test_forgetting_everything_deletes_the_record() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    key = SHOPPER_MEMORY_KEY_TEMPLATE.format(store_id=STORE, shopper=SHOPPER)
    await store.change_shopper_memory(STORE, NEW_CHAT, lambda _: ShopperMemory(colours=("Beige",)))

    await store.change_shopper_memory(STORE, NEW_CHAT, lambda _: ShopperMemory())

    assert key not in redis.values


async def test_a_guest_who_signs_in_brings_what_they_told_us() -> None:
    redis = MemoryRedis()
    service = adoption_service(redis)
    store = SessionStore(cast(Redis, redis), SessionSettings())
    await store.change_shopper_memory(STORE, GUEST, lambda _: ShopperMemory(colours=("Grey",)))
    redis.values[f"zory:store:{STORE}:session:{GUEST}"] = '{"session_revision": 1}'

    await service.adopt(
        RetailerContext(store_id=STORE),
        ConversationAdoptionRequest(store_id=STORE, from_session_id=GUEST, to_session_id=ACCOUNT),
    )

    assert await store.shopper_memory(STORE, ACCOUNT) == ShopperMemory(colours=("Grey",))


# ── what the agents see and do with it ──────────────────────────────────────


async def test_every_agent_sees_what_they_told_us_before() -> None:
    services = agent_services()
    record = ShopperMemory(
        colours=("Beige",),
        rooms=(
            RememberedRoom(
                room="living room",
                room_kind="living_room",
                geometry=_sized(500, 400),
                budget=_budget(15000),
                head_count=5,
                design=(1, 2),
            ),
        ),
    )
    state = starting_chat(AgentStateV1(), record)

    brief = (await session_brief(services, state, tool_context(services))).context()

    known = brief["known_from_before"]
    assert known["returning"] is True
    # Their taste from before is this chat's own now, as it stands.
    assert brief["taste"]["colours"] == ["Beige"]
    (room,) = known["rooms"]
    assert room["room"] == "living room"
    assert room["head_count"] == 5
    assert room["designed_pieces"] == 2
    assert room["budget"]["currency"] == "SAR"


async def test_a_chat_with_nothing_from_before_shows_nothing() -> None:
    services = agent_services()

    brief = (await session_brief(services, AgentStateV1(), tool_context(services))).context()

    assert "known_from_before" not in brief


async def _use(args: dict[str, Any], state: AgentStateV1) -> Any:
    tool = LOOP._registry.get("use_room_from_before")
    assert tool is not None and tool.handler is not None
    services = agent_services()
    return await tool.handler(
        tool.args.model_validate(args), tool_context(services), TurnWork.starting(state)
    )


REMEMBERED = ShopperMemory(
    rooms=(
        RememberedRoom(
            room="living room",
            room_kind="living_room",
            geometry=_sized(500, 400),
            budget=_budget(15000),
            head_count=5,
        ),
    )
)


async def test_the_same_room_again_keeps_its_size_and_its_budget_only_once_confirmed() -> None:
    state = starting_chat(AgentStateV1(), REMEMBERED)

    unconfirmed = await _use({"room": "Living Room"}, state)
    room = unconfirmed.state.room_project
    assert room.geometry == _sized(500, 400)
    assert room.regular_seating_count == 5
    assert room.budget is None
    assert unconfirmed.facts["budget_used"] is False

    confirmed = await _use({"room": "living room", "with_budget": True}, state)
    assert confirmed.state.room_project.budget == _budget(15000)


async def test_a_room_not_in_the_record_is_refused_with_the_ones_that_are() -> None:
    outcome = await _use({"room": "kitchen"}, starting_chat(AgentStateV1(), REMEMBERED))

    assert outcome.status is ToolStatus.REFUSED
    assert outcome.facts == {"rooms_from_before": ["living room"]}


async def test_a_room_being_designed_is_never_given_up_for_one_from_before() -> None:
    state = starting_chat(AgentStateV1(), REMEMBERED).model_copy(
        update={"room_project": RoomProjectState(room_kind="bedroom", in_cart=True)}
    )

    outcome = await _use({"room": "living room"}, state)

    assert (outcome.status, outcome.code) == (ToolStatus.REFUSED, "another_room_in_progress")


async def test_remember_taste_keeps_main_materials() -> None:
    tool = LOOP._registry.get("remember_taste")
    assert tool is not None and tool.handler is not None
    services = agent_services()

    outcome = await tool.handler(
        tool.args.model_validate({"materials": ["Velvet"], "avoid_materials": ["Glass"]}),
        tool_context(services),
        TurnWork.starting(AgentStateV1()),
    )

    assert outcome.state is not None and outcome.facts is not None
    said = outcome.state.customer_preferences
    assert [(p.family, p.canonical_value) for p in said.semantic_preferences] == [
        (AttributeFamily.MATERIAL, "Velvet")
    ]
    assert said.avoid_materials == ("Glass",)
    assert outcome.facts["avoids"] == ["Glass"]


@pytest.mark.parametrize("material", ["Velvet", None])
async def test_a_material_they_avoid_goes_last_and_nothing_is_hidden(material: str | None) -> None:
    candidates = [
        RelaxedCandidate(
            product=EligibleProduct(product_id=1, price_amount=Decimal(900), material=material),
            relaxation_depth=0,
        ),
        RelaxedCandidate(
            product=EligibleProduct(product_id=2, price_amount=Decimal(900), material="Fabric"),
            relaxation_depth=0,
        ),
    ]
    resolved = ResolvedSearch(
        request=ProductSearchRequest(commerce_category="seating", commerce_subcategory="sofa"),
        semantic_text="cosy sofa",
        lean=RankingLean(said_avoid_materials=("Velvet",)),
    )
    service, _, _ = _service({1: 0.9, 2: 0.5})

    result = await service.rank(resolved, candidates, RANKING_CONTEXT, namespace=NAMESPACE)

    expected = [2, 1] if material == "Velvet" else [1, 2]
    assert list(result.product_ids) == expected


# ── what the review found ───────────────────────────────────────────────────


async def test_a_budget_tapped_on_the_room_form_reaches_the_record() -> None:
    """The form's answers are put into the chat as it loads, before the agents
    run: the turn is still compared with the chat as it was stored."""
    sessions = FakeSessionStore()
    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, expected_revision=None
    )
    form = _room(room_kind="living_room", geometry=_sized(500, 400), budget=_budget(15000))
    loaded = replace(loaded, envelope=loaded.envelope.model_copy(update={"state": form}))

    await commit_state(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, loaded=loaded, state=form
    )

    (room,) = sessions.memories[(STORE, SHOPPER)].rooms
    assert (room.budget, room.geometry) == (_budget(15000), _sized(500, 400))


def test_two_rooms_of_one_kind_stay_two_rooms() -> None:
    master = _room(room_kind="bedroom", room_type="master bedroom", budget=_budget(10000))
    kids = _room(room_kind="bedroom", room_type="kids room", purpose="sleep and play")

    record = _remember(None, AgentStateV1(), master)
    record = _remember(record, AgentStateV1(), kids)

    assert [(r.room, r.budget, r.purpose) for r in record.rooms] == [
        ("master bedroom", _budget(10000), None),
        ("kids room", None, "sleep and play"),
    ]


def test_a_finished_room_designed_again_is_no_longer_finished() -> None:
    record = ShopperMemory(
        rooms=(RememberedRoom(room="bedroom", design=(4, 5), in_cart=True, finished=True),)
    )
    again = _room(room_kind="bedroom", purpose="a calmer look")

    record = _remember(record, AgentStateV1(), again)

    (room,) = record.rooms
    assert (room.finished, room.in_cart, room.design) == (False, False, (4, 5))


async def test_the_room_from_before_never_overwrites_what_this_chat_said() -> None:
    said_now = RoomProjectState(
        room_kind="living_room",
        room_type="lounge",
        regular_seating_count=6,
        purpose="hosting guests",
        already_own=("tv-table",),
    )
    remembered = ShopperMemory(
        rooms=(
            RememberedRoom(
                room="living room",
                room_kind="living_room",
                geometry=_sized(500, 400),
                head_count=4,
                purpose="family evenings",
                already_own=("rug",),
            ),
        )
    )
    state = starting_chat(AgentStateV1(room_project=said_now), remembered)

    outcome = await _use({"room": "living room"}, state)

    room = outcome.state.room_project
    assert (room.room_type, room.regular_seating_count, room.purpose) == (
        "lounge",
        6,
        "hosting guests",
    )
    assert room.geometry == _sized(500, 400)
    assert set(room.already_own) == {"tv-table", "rug"}


async def test_another_room_from_before_keeps_nothing_of_the_room_on_record() -> None:
    bedroom = RoomProjectState(room_kind="bedroom", budget=_budget(8000), regular_seating_count=2)
    state = starting_chat(AgentStateV1(room_project=bedroom), REMEMBERED)

    outcome = await _use({"room": "living room"}, state)

    room = outcome.state.room_project
    assert (room.room_kind, room.budget, room.regular_seating_count) == ("living_room", None, 5)


def test_gold_the_colour_and_gold_the_material_are_kept_apart() -> None:
    state = remember_taste(AgentStateV1(), colours=("Gold",))
    state = remember_taste(state, avoid_materials=("Gold",))

    said = state.customer_preferences
    assert [(p.family, p.canonical_value) for p in said.semantic_preferences] == [
        (AttributeFamily.COLOR, "Gold")
    ]
    assert said.avoid_materials == ("Gold",)

    started = starting_chat(
        AgentStateV1(), ShopperMemory(colours=("Gold",), avoid_materials=("Gold",))
    )
    assert started.customer_preferences.avoid_materials == ("Gold",)


@pytest.mark.parametrize(
    "state",
    [
        remember_taste(AgentStateV1(), avoid_materials=("Velvet",)),
        starting_chat(AgentStateV1(), ShopperMemory(rooms=(RememberedRoom(room="bedroom"),))),
    ],
)
def test_a_shopper_with_taste_of_their_own_never_shares_a_plan(state: AgentStateV1) -> None:
    assert plain_shopper(AgentStateV1()) is True
    assert plain_shopper(state) is False


# ── forgetting, setting taste aside, and the head count ─────────────────────


async def _tool(name: str, args: dict[str, Any], state: AgentStateV1) -> Any:
    tool = LOOP._registry.get(name)
    assert tool is not None and tool.handler is not None
    services = agent_services()
    return await tool.handler(
        tool.args.model_validate(args), tool_context(services), TurnWork.starting(state)
    )


def test_every_agent_can_forget_a_shopper() -> None:
    tool = LOOP._registry.get("forget_me")

    assert tool is not None
    assert {p.value for p in tool.owners} == {"sara", "nora", "salman", "faysal"}


async def test_forget_me_clears_this_chat_and_says_what_stays() -> None:
    record = ShopperMemory(colours=("Beige",), sizes=(_saved("sofa", _size("220")),))
    state = starting_chat(AgentStateV1(), record)
    state = state.model_copy(
        update={
            "product_interaction": state.product_interaction.model_copy(
                update={"turned_down_product_ids": (7,), "seen_product_ids": (8, 9)}
            )
        }
    )

    outcome = await _tool("forget_me", {}, state)

    forgotten = outcome.state
    assert forgotten.customer_preferences == AgentStateV1().customer_preferences
    assert forgotten.from_before is None
    assert forgotten.product_interaction.turned_down_product_ids == ()
    assert forgotten.product_interaction.seen_product_ids == ()
    assert outcome.facts["kept"] == ["their cart", "their liked items"]


async def test_forgetting_deletes_the_record_and_keeps_only_what_came_after() -> None:
    sessions = FakeSessionStore()
    sessions.memories[(STORE, SHOPPER)] = REMEMBERED.model_copy(update={"colours": ("Beige",)})
    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, expected_revision=None
    )
    forgotten = (await _tool("forget_me", {}, loaded.envelope.state)).state
    then_white = remember_taste(forgotten, colours=("White",))

    await commit_state(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, loaded=loaded, state=then_white
    )

    record = sessions.memories[(STORE, SHOPPER)]
    assert _plain(record) == ShopperMemory(colours=("White",), forgets=1)
    assert record.forgotten_at is not None
    assert record.forget_to_share == record.forgotten_at
    assert record.said_at == {"color:White": record.forgotten_at}
    nothing = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=f"{SHOPPER}.web-next", expected_revision=None
    )
    assert nothing.envelope.state.from_before == ShopperMemory(colours=("White",), forgets=1)


def test_a_second_forget_in_the_same_chat_counts_too() -> None:
    once = AgentStateV1(memory_forgotten=1)
    liked = remember_taste(once, colours=("Beige",))
    twice = liked.model_copy(update={"memory_forgotten": 2})

    assert _plain(applied(ShopperMemory(colours=("Beige",)), turn_changes(liked, twice))) == (
        ShopperMemory(forgets=1)
    )


async def test_setting_taste_aside_for_one_search_keeps_it_saved() -> None:
    pipeline = FakePipeline(ids=(10, 11))
    services = agent_services(pipeline=pipeline)
    state = remember_taste(AgentStateV1(), colours=("Beige",), avoid_colours=("Grey",))
    resolved = ResolvedSearch(
        request=ProductSearchRequest(commerce_category="seating", commerce_subcategory="sofa"),
        semantic_text="sofa",
    )

    run = await services.search.new(
        resolved, state, RANKING_CONTEXT, alongside=False, with_taste=False
    )

    ran = pipeline.calls[-1]
    assert not [p for p in ran.semantic_preferences if p.canonical_value == "Beige"]
    assert ran.lean is None or not ran.lean.said_avoid_colours
    assert run.state is not None and run.state.active_search.without_taste is True
    assert run.state.customer_preferences.avoid_colours == ("Grey",)

    await services.search.again_excluding((10,), run.state, RANKING_CONTEXT)
    page = pipeline.calls[-1]
    assert page.lean is None or not page.lean.said_avoid_colours


async def test_a_usual_search_still_leans_to_their_taste() -> None:
    pipeline = FakePipeline(ids=(10, 11))
    services = agent_services(pipeline=pipeline)
    state = remember_taste(AgentStateV1(), colours=("Beige",), avoid_colours=("Grey",))
    resolved = ResolvedSearch(
        request=ProductSearchRequest(commerce_category="seating", commerce_subcategory="sofa"),
        semantic_text="sofa",
    )

    await services.search.new(resolved, state, RANKING_CONTEXT, alongside=False)

    ran = pipeline.calls[-1]
    assert [p.canonical_value for p in ran.semantic_preferences] == ["Beige"]
    assert ran.lean.said_avoid_colours == ("Grey",)


async def test_how_many_use_the_room_is_kept_when_said() -> None:
    outcome = await _tool(
        "note_room", {"room_kind": "living_room", "head_count": 5}, AgentStateV1()
    )

    assert outcome.state.room_project.regular_seating_count == 5
    record = _remember(None, AgentStateV1(), outcome.state)
    assert record.rooms[0].head_count == 5


async def test_many_chats_writing_at_once_keep_every_change() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    redis.races = 8

    await store.change_shopper_memory(STORE, NEW_CHAT, lambda r: ShopperMemory(colours=("Beige",)))

    assert await store.shopper_memory(STORE, NEW_CHAT) == ShopperMemory(colours=("Beige",))


# ── what the phase 1 review found ───────────────────────────────────────────


async def test_a_forget_whose_write_failed_is_finished_on_the_next_save() -> None:
    sessions = FakeSessionStore()
    sessions.memories[(STORE, SHOPPER)] = ShopperMemory(colours=("Beige",), first_name="Huda")
    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, expected_revision=None
    )
    # The chat forgot, but the memory write was lost.
    forgot = forget_shopper(loaded.envelope.state)
    sessions.saved[(STORE, NEW_CHAT)] = loaded.envelope.advanced(
        state=forgot, conversation=loaded.envelope.conversation
    )

    nxt = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, expected_revision=1
    )
    await commit_state(
        _typed(sessions), store_id=STORE, session_id=NEW_CHAT, loaded=nxt, state=nxt.envelope.state
    )

    record = sessions.memories[(STORE, SHOPPER)]
    assert _plain(record) == ShopperMemory(forgets=1)
    # Caught up late, the forget is still one to keep out and to tell Zory of.
    assert record.forgotten_at is not None
    assert record.forget_to_share == record.forgotten_at


def test_two_forgets_in_one_turn_are_counted_alike_in_chat_and_record() -> None:
    twice = forget_shopper(forget_shopper(AgentStateV1()))

    record = applied(ShopperMemory(colours=("Beige",)), turn_changes(AgentStateV1(), twice))

    assert (twice.forgets_seen, record.forgets) == (2, 2)


def test_a_chat_brought_in_at_sign_in_is_never_wiped_for_an_earlier_forget() -> None:
    guest_chat = starting_chat(AgentStateV1(), ShopperMemory(colours=("Beige",))).model_copy(
        update={"forgets_seen_by": "guest"}
    )

    moved = with_forgets_applied(guest_chat, ShopperMemory(forgets=1), "account")

    assert [p.canonical_value for p in moved.customer_preferences.semantic_preferences] == ["Beige"]
    assert (moved.forgets_seen, moved.forgets_seen_by) == (1, "account")
    # The account's next forget reaches it.
    later = with_forgets_applied(moved, ShopperMemory(forgets=2), "account")
    assert later.customer_preferences.semantic_preferences == ()


def test_a_chat_that_forgot_as_a_guest_still_hears_the_accounts_forget() -> None:
    guest = forget_shopper(AgentStateV1()).model_copy(update={"forgets_seen_by": "guest"})
    guest = remember_taste(guest, colours=("Beige",))

    moved = with_forgets_applied(guest, ShopperMemory(), "account")
    later = with_forgets_applied(moved, ShopperMemory(forgets=1), "account")

    assert later.customer_preferences.semantic_preferences == ()


async def test_a_forgotten_taste_is_never_listed_from_before() -> None:
    services = agent_services()
    started = starting_chat(AgentStateV1(), ShopperMemory(colours=("Beige",)))

    brief = (
        await session_brief(
            services, remember_taste(started, forget=("Beige",)), tool_context(services)
        )
    ).context()

    assert brief["known_from_before"] == {"returning": True}
    assert "taste" not in brief
