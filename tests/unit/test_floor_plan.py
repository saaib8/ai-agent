"""A floor plan sent in the chat: recognised, read once, used by Nora
(app/schemas/floor_plan.py)."""

from __future__ import annotations

import base64
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from app.agents.tools.floor_plan import plan_walls
from app.agents.views import session_brief
from app.agents.work import ToolStatus, TurnWork
from app.core.config import SessionSettings
from app.core.exceptions import LLMUnavailableError
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1, RoomProjectState
from app.schemas.chat import ChatRequest
from app.schemas.chat_photo import ChatPhoto, ChatPhotoState
from app.schemas.floor_plan import (
    FloorPlanImage,
    FloorPlanReading,
    FloorPlanRoom,
    FloorPlanState,
    PlanAnswer,
    PlanRoomReading,
    PlanSide,
    PlanSize,
    PlanSizeSeen,
)
from app.schemas.geometry import RoomMeasurementRole, WallFeature
from app.schemas.retailer import RetailerContext
from app.schemas.session import new_session
from app.services.chat_runtime import ChatRuntime
from app.services.floor_plan import FloorPlanService, area_m2, centimetres, plan_room
from app.services.session_turns import LoadedSession

from tests.unit.agents.fakes import agent_services, real_loop, tool_context

CONTEXT = RetailerContext(store_id=50)
SESSION = "s1"
PLAN_ID = "b" * 32
OLD_PHOTO = "a" * 32
JPEG = base64.b64encode(b"jpeg").decode()

LOOP = real_loop()


def _size(value: float, unit: str = "m") -> PlanSize:
    return PlanSize(value=value, unit=cast(Any, unit))


def _reading_room(
    name: str,
    a: PlanSize | None = None,
    b: PlanSize | None = None,
    doors: tuple[PlanSide, ...] = (),
    windows: tuple[PlanSide, ...] = (),
) -> PlanRoomReading:
    return PlanRoomReading(name=name, side_a=a, side_b=b, doors=list(doors), windows=list(windows))


# ── reading sizes ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("size", "cm"),
    [
        (_size(4.2), Decimal(420)),
        (_size(3600, "mm"), Decimal(360)),
        (_size(12.5, "ft"), Decimal(381)),
        (_size(420, "cm"), Decimal(420)),
    ],
)
def test_a_written_size_is_converted_through_the_catalogs_unit_table(
    size: PlanSize, cm: Decimal
) -> None:
    assert centimetres(size) == cm


@pytest.mark.parametrize("size", [_size(4200), _size(30, "cm"), _size(0), None])
def test_a_size_no_room_has_is_a_misreading_and_dropped(size: PlanSize | None) -> None:
    assert centimetres(size) is None


def test_a_rooms_longer_side_is_its_length_and_its_sides_are_kept_once() -> None:
    room = plan_room(
        2,
        _reading_room(
            "  Master   Bedroom ",
            _size(3.6),
            _size(4.2),
            doors=(PlanSide.LEFT, PlanSide.LEFT),
            windows=(PlanSide.TOP,),
        ),
    )

    assert room == FloorPlanRoom(
        number=2,
        name="Master Bedroom",
        length_cm=Decimal(420),
        width_cm=Decimal(360),
        doors=(PlanSide.LEFT,),
        windows=(PlanSide.TOP,),
    )


def test_a_room_with_no_size_written_has_none() -> None:
    room = plan_room(1, _reading_room("Kitchen"))

    assert room.length_cm is None and room.width_cm is None


# ── the reader ─────────────────────────────────────────────────────────────


class Reader:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.asked: list[str] = []

    async def parse_images(
        self, *, instructions: str, user_input: str, images: Any, schema: Any
    ) -> Any:
        self.asked.append(user_input)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class PlanStore:
    def __init__(self) -> None:
        self.saved: dict[str, FloorPlanImage] = {}

    async def save(self, store_id: int, session_id: str, plan: FloorPlanImage) -> None:
        self.saved[session_id] = plan

    async def load(self, store_id: int, session_id: str, plan_id: str) -> FloorPlanImage | None:
        plan = self.saved.get(session_id)
        return plan if plan is not None and plan.plan_id == plan_id else None


def _photo(photo_id: str = PLAN_ID) -> ChatPhoto:
    return ChatPhoto(photo_id=photo_id, width=800, height=600, jpeg_b64=JPEG)


A_PLAN = FloorPlanReading(
    is_floor_plan=True,
    rooms=[
        _reading_room("Living", _size(5), _size(4), doors=(PlanSide.BOTTOM,)),
        _reading_room("Bedroom", _size(4.2), _size(3.6), windows=(PlanSide.TOP,)),
    ],
)


async def test_a_plan_is_read_into_its_rooms_and_its_picture_kept() -> None:
    store = PlanStore()

    plan = await FloorPlanService(Reader(A_PLAN), cast(Any, store)).read(
        _photo(), session_id=SESSION, context=CONTEXT
    )

    assert plan is not None and plan.plan_id == PLAN_ID and plan.sent_last
    assert [(r.number, r.name, r.length_cm) for r in plan.rooms] == [
        (1, "Living", Decimal(500)),
        (2, "Bedroom", Decimal(420)),
    ]
    assert store.saved[SESSION].plan_id == PLAN_ID


@pytest.mark.parametrize(
    "answer",
    [FloorPlanReading(is_floor_plan=False, rooms=[]), LLMUnavailableError()],
)
async def test_not_a_plan_or_no_reading_keeps_nothing(answer: Any) -> None:
    store = PlanStore()

    plan = await FloorPlanService(Reader(answer), cast(Any, store)).read(
        _photo(), session_id=SESSION, context=CONTEXT
    )

    assert plan is None and store.saved == {}


async def test_a_question_is_answered_from_the_plan_with_its_written_sizes() -> None:
    store = PlanStore()
    await store.save(50, SESSION, FloorPlanImage(plan_id=PLAN_ID, jpeg_b64=JPEG))
    reader = Reader(
        PlanAnswer(
            answer="The window is on the wall opposite the door.",
            sizes=[
                PlanSizeSeen(what="the window wall", size=_size(4.2)),
                PlanSizeSeen(what="a misread", size=_size(9000)),
            ],
            can_tell=True,
        )
    )

    look = await FloorPlanService(reader, cast(Any, store)).look(
        FloorPlanState(plan_id=PLAN_ID), "where is the window?", session_id=SESSION, context=CONTEXT
    )

    assert look is not None and look.can_tell
    assert [(s.what, s.centimetres) for s in look.sizes] == [("the window wall", Decimal(420))]
    assert "where is the window?" in reader.asked[0]


async def test_an_expired_plan_answers_nothing() -> None:
    look = await FloorPlanService(Reader(None), cast(Any, PlanStore())).look(
        FloorPlanState(plan_id=PLAN_ID), "where is the door?", session_id=SESSION, context=CONTEXT
    )

    assert look is None


# ── when a photo arrives ───────────────────────────────────────────────────


class Photos:
    def __init__(self, is_room: bool | None, photo_id: str = PLAN_ID) -> None:
        self.record = ChatPhotoState(photo_id=photo_id, is_room=is_room)

    async def receive(self, photo: str, *, session_id: str, context: Any) -> ChatPhotoState:
        return self.record

    async def load(self, state: ChatPhotoState, *, session_id: str, context: Any) -> ChatPhoto:
        return _photo(state.photo_id)


class Plans:
    def __init__(self, plan: FloorPlanState | None) -> None:
        self.plan = plan
        self.read_count = 0

    async def read(self, photo: ChatPhoto, *, session_id: str, context: Any) -> Any:
        self.read_count += 1
        return self.plan


async def _received(state: AgentStateV1, photos: Photos, plans: Plans | None) -> AgentStateV1:
    services = SimpleNamespace(chat_photos=photos, floor_plans=plans)
    runtime = ChatRuntime(cast(Any, None), cast(Any, services), cast(Any, None), SessionSettings())
    envelope = new_session().model_copy(update={"state": state})
    loaded = LoadedSession(envelope=envelope, loaded_revision=0, existed=True)
    request = ChatRequest(session_id=SESSION, store_id=50, photo=JPEG)
    after = await runtime._with_photo(request, CONTEXT, loaded)
    return after.envelope.state


EARLIER = AgentStateV1(chat_photo=ChatPhotoState(photo_id=OLD_PHOTO, is_room=True))


async def test_a_plan_is_kept_apart_and_the_room_photo_before_it_stays() -> None:
    plans = Plans(FloorPlanState(plan_id=PLAN_ID))

    state = await _received(EARLIER, Photos(is_room=False), plans)

    assert state.floor_plan is not None and state.floor_plan.plan_id == PLAN_ID
    assert state.chat_photo == EARLIER.chat_photo


@pytest.mark.parametrize("is_room", [True, None])
async def test_a_room_photo_is_never_read_as_a_plan(is_room: bool | None) -> None:
    plans = Plans(FloorPlanState(plan_id=PLAN_ID))

    state = await _received(AgentStateV1(), Photos(is_room=is_room), plans)

    assert plans.read_count == 0 and state.floor_plan is None
    assert state.chat_photo is not None and state.chat_photo.photo_id == PLAN_ID


async def test_a_photo_that_is_not_a_plan_is_an_ordinary_photo() -> None:
    state = await _received(AgentStateV1(), Photos(is_room=False), Plans(None))

    assert state.floor_plan is None and state.chat_photo is not None


async def test_without_floor_plans_a_plan_is_an_ordinary_photo() -> None:
    state = await _received(AgentStateV1(), Photos(is_room=False), None)

    assert state.floor_plan is None and state.chat_photo is not None


async def test_a_photo_after_the_plan_is_what_this_means() -> None:
    before = AgentStateV1(floor_plan=FloorPlanState(plan_id=PLAN_ID))

    state = await _received(before, Photos(is_room=True, photo_id=OLD_PHOTO), Plans(None))

    assert state.floor_plan is not None and not state.floor_plan.sent_last
    assert state.chat_photo is not None and state.chat_photo.photo_id == OLD_PHOTO


# ── Nora's tools ───────────────────────────────────────────────────────────


PLAN = FloorPlanState(
    plan_id=PLAN_ID,
    rooms=(
        FloorPlanRoom(
            number=1,
            name="Living",
            length_cm=Decimal(500),
            width_cm=Decimal(400),
            doors=(PlanSide.BOTTOM,),
            windows=(PlanSide.TOP, PlanSide.BOTTOM),
        ),
        FloorPlanRoom(number=2, name="Bedroom"),
    ),
)


async def _call(name: str, args: dict[str, Any], state: AgentStateV1, services: Any) -> Any:
    tool = LOOP._registry.get(name)
    assert tool is not None and tool.handler is not None
    return await tool.handler(
        tool.args.model_validate(args),
        tool_context(services, session_id=SESSION),
        TurnWork.starting(state),
    )


def test_the_plan_is_noras_alone() -> None:
    for name in ("use_plan_room", "look_at_floor_plan"):
        tool = LOOP._registry.get(name)
        assert tool is not None and tool.owners == frozenset({AgentPersona.NORA})


def test_a_walls_door_and_window_are_one_wall() -> None:
    walls = plan_walls(PLAN.rooms[0])

    assert [(w.name, w.has) for w in walls] == [
        ("top wall on the plan", [WallFeature.WINDOW]),
        ("bottom wall on the plan", [WallFeature.DOOR, WallFeature.WINDOW]),
    ]


async def test_a_plan_room_becomes_the_room_on_record_at_its_written_size() -> None:
    services = agent_services()

    used = await _call(
        "use_plan_room",
        {"number": 1, "room_kind": "living_room"},
        AgentStateV1(floor_plan=PLAN),
        services,
    )

    assert used.status is ToolStatus.OK
    room = used.state.room_project
    assert room.room_type == "Living" and room.room_kind == "living_room"
    length = room.geometry.one(RoomMeasurementRole.ROOM_LENGTH)
    width = room.geometry.one(RoomMeasurementRole.ROOM_WIDTH)
    assert (length.centimetres, width.centimetres) == (Decimal(500), Decimal(400))
    assert [w.wall for w in room.layout] == ["top wall on the plan", "bottom wall on the plan"]
    assert used.state.floor_plan.room_in_use == 1
    assert used.facts["length_cm"] == Decimal(500)


async def test_a_plan_room_with_no_size_written_is_noted_without_one() -> None:
    used = await _call(
        "use_plan_room", {"number": 2}, AgentStateV1(floor_plan=PLAN), agent_services()
    )

    assert used.status is ToolStatus.OK
    assert used.state.room_project.geometry is None
    assert "sizes_on_plan" in used.facts


async def test_a_room_not_on_the_plan_is_refused_with_its_rooms() -> None:
    used = await _call(
        "use_plan_room", {"number": 7}, AgentStateV1(floor_plan=PLAN), agent_services()
    )

    assert used.status is ToolStatus.INVALID and used.code == "no_such_plan_room"
    assert used.facts["plan_rooms"] == ["1: Living", "2: Bedroom"]


async def test_no_plan_no_plan_room() -> None:
    used = await _call("use_plan_room", {"number": 1}, AgentStateV1(), agent_services())

    assert used.status is ToolStatus.REFUSED and used.code == "no_floor_plan"


async def test_a_room_being_designed_is_never_given_up_for_a_plan_room() -> None:
    designing = AgentStateV1(
        floor_plan=PLAN,
        room_project=RoomProjectState(room_kind="bedroom", pieces=("bed",)),
    )

    used = await _call(
        "use_plan_room", {"number": 1, "room_kind": "living_room"}, designing, agent_services()
    )

    assert used.status is ToolStatus.REFUSED and used.code == "another_room_in_progress"


class LookingPlans:
    def __init__(self, look: Any) -> None:
        self._look = look

    async def look(self, plan: Any, question: str, *, session_id: str, context: Any) -> Any:
        return self._look


async def test_a_question_about_the_plan_comes_back_in_words_and_written_sizes() -> None:
    from app.services.floor_plan import PlanLook, SizeSeen

    services = agent_services(
        floor_plans=LookingPlans(
            PlanLook(
                answer="The window faces the door.",
                can_tell=True,
                sizes=(SizeSeen(what="the window wall", centimetres=Decimal(420)),),
            )
        )
    )

    looked = await _call(
        "look_at_floor_plan",
        {"question": "where is the living room window?"},
        AgentStateV1(floor_plan=PLAN),
        services,
    )

    assert looked.facts == {
        "the_plan_shows": "The window faces the door.",
        "can_tell": True,
        "sizes_written": [{"label": "the window wall", "cm": Decimal(420)}],
    }


async def test_a_plan_that_cannot_be_looked_at_is_said_so() -> None:
    looked = await _call(
        "look_at_floor_plan",
        {"question": "where is the door?"},
        AgentStateV1(floor_plan=PLAN),
        agent_services(floor_plans=LookingPlans(None)),
    )

    assert looked.status is ToolStatus.REFUSED and looked.code == "floor_plan_unreadable"


# ── what every agent is told ───────────────────────────────────────────────


async def test_every_agent_is_told_the_plans_rooms_and_which_is_in_use() -> None:
    services = agent_services(floor_plans=LookingPlans(None))
    state = AgentStateV1(
        floor_plan=PLAN.model_copy(update={"room_in_use": 1}),
        chat_photo=ChatPhotoState(photo_id=OLD_PHOTO, is_room=True),
    )

    brief = (
        await session_brief(
            services,
            state,
            tool_context(services, photo_sent_now=False, floor_plan_sent_now=True),
        )
    ).context()

    plan = brief["floor_plan"]
    assert plan["sent_now"] is True and plan["can_look"] is True
    assert plan["rooms"][0] == {
        "number": 1,
        "label": "Living",
        "length_cm": "500",
        "width_cm": "400",
        "area_m2": "20",
        "doors_on": ["bottom"],
        "windows_on": ["top", "bottom"],
        "in_use": True,
    }
    assert plan["rooms"][1] == {"number": 2, "label": "Bedroom"}
    # The whole plan's area is added up in code, and says what it leaves out.
    assert plan["rooms_area_m2"] == "20" and plan["rooms_without_size"] == 1
    # The photo sent before the plan is not "this".
    assert brief["photo_on_record"]["sent_now"] is False


def test_a_plan_rooms_area_is_worked_out_in_square_metres() -> None:
    room = plan_room(
        1,
        PlanRoomReading(
            name="Living",
            side_a=PlanSize(value=13.5, unit="ft"),
            side_b=PlanSize(value=12.5, unit="ft"),
            doors=[],
            windows=[],
        ),
    )

    assert area_m2(room) == Decimal("15.66")  # 411 x 381 cm
    assert area_m2(plan_room(2, _reading_room("Kitchen"))) is None
