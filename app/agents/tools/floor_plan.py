"""Nora's tools for the floor plan the customer sent (app/schemas/floor_plan.py).

The plan's rooms are read once when it arrives and are in every brief. Two
tools act on it:

* `use_plan_room` takes one of its rooms as the room on record - its name, the
  sizes written on it and the walls its doors and windows are on - exactly as
  `note_room` records a room the customer describes, so the room form, the
  design, fit and pictures all use its real size from then on;
* `look_at_floor_plan` asks the plan itself what the brief does not hold - the
  vision model answers in words, and any size written on the plan comes back
  as a figure.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from pydantic import Field, create_model

from app.agents.context import ToolContext
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool, one_of
from app.agents.tools.design import Measure
from app.agents.tools.room_notes import WallArgs, note_room_tool
from app.agents.tools.schemas import ToolSchemas
from app.agents.work import ToolStatus, TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.floor_plan import MAX_PLAN_ROOMS, FloorPlanRoom, PlanSide
from app.schemas.geometry import WallFeature

PLAN_READERS = frozenset({AgentPersona.NORA})

MAX_PLAN_QUESTION_CHARS = 300


def plan_walls(room: FloorPlanRoom) -> list[WallArgs]:
    """The room's walls that have a door or window, named by the side of the
    plan they are on ("the top wall"), with what is on each."""
    walls: list[WallArgs] = []
    for side in PlanSide:
        has = [
            feature
            for feature, sides in (
                (WallFeature.DOOR, room.doors),
                (WallFeature.WINDOW, room.windows),
            )
            if side in sides
        ]
        if has:
            walls.append(WallArgs(name=f"{side.value} wall on the plan", has=has))
    return walls


def _measure(cm: Decimal | None) -> Measure | None:
    return Measure(value=cm, unit="cm") if cm is not None else None


def use_plan_room_tool(schemas: ToolSchemas) -> ZoryTool[Any]:
    note = note_room_tool(schemas)
    note_args = note.args
    note_handler = note.handler
    assert note_handler is not None
    rooms = schemas.room_pieces
    kinds = tuple(rooms.kinds) if rooms is not None else ()

    kind_field: Any = (one_of(kinds) | None) if kinds else (str | None)
    use_args = cast(
        type[ToolArgs],
        create_model(
            "UsePlanRoomArgs",
            __base__=ToolArgs,
            number=(
                int,
                Field(ge=1, le=MAX_PLAN_ROOMS, description="The plan room's number."),
            ),
            room_kind=(
                kind_field,
                Field(
                    default=None,
                    description="Which kind of room it is, when it is one of these - its name "
                    "on the plan decides ('Master bedroom' is a bedroom).",
                ),
            ),
        ),
    )

    async def use(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        plan = work.staged.floor_plan
        if plan is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_floor_plan")
        room = plan.room(args.number)
        if room is None:
            return ToolOutcome(
                status=ToolStatus.INVALID,
                code="no_such_plan_room",
                facts={"plan_rooms": [f"{r.number}: {r.name}" for r in plan.rooms]},
            )
        noted = await note_handler(
            note_args(
                room_type=room.name,
                room_kind=args.room_kind,
                length=_measure(room.length_cm),
                width=_measure(room.width_cm),
                walls=plan_walls(room),
            ),
            context,
            work,
        )
        if noted.status is not ToolStatus.OK or noted.state is None:
            return noted
        state = noted.state.model_copy(
            update={"floor_plan": plan.model_copy(update={"room_in_use": room.number})}
        )
        return ToolOutcome(
            facts={
                **(noted.facts or {}),
                "plan_room": room.name,
                **(
                    {"length_cm": room.length_cm, "width_cm": room.width_cm}
                    if room.length_cm is not None and room.width_cm is not None
                    else {"sizes_on_plan": "not written - ask for its size if it decides"}
                ),
            },
            state=state,
        )

    return ZoryTool(
        name="use_plan_room",
        description=(
            "Take one room of the floor plan they sent (floor_plan.rooms, by number) as the "
            "room you design and fit: its name, the sizes written on it and the walls with "
            "a door or window are recorded as note_room would, so the room form, the design, "
            "fit and pictures use its real size. Never when another room is being designed "
            "or is in their cart."
        ),
        args=use_args,
        owners=PLAN_READERS,
        handler=use,
    )


class LookAtFloorPlanArgs(ToolArgs):
    question: str = Field(
        min_length=3,
        max_length=MAX_PLAN_QUESTION_CHARS,
        description="What you want to know from the plan, in English: 'where is the window "
        "in the living room?', 'how long is the bedroom wall opposite the door?'.",
    )


async def _look(args: LookAtFloorPlanArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
    plan = work.staged.floor_plan
    if plan is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="no_floor_plan")
    service = context.services.floor_plans
    if service is None or context.session_id is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="floor_plan_unavailable")
    look = await service.look(
        plan, args.question, session_id=context.session_id, context=context.retailer
    )
    if look is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="floor_plan_unreadable")
    return ToolOutcome(
        facts={
            "the_plan_shows": look.answer,
            "can_tell": look.can_tell,
            **(
                {"sizes_written": [{"label": s.what, "cm": s.centimetres} for s in look.sizes]}
                if look.sizes
                else {}
            ),
        }
    )


def look_at_floor_plan_tool() -> ZoryTool[LookAtFloorPlanArgs]:
    return ZoryTool(
        name="look_at_floor_plan",
        description=(
            "Ask the floor plan they sent what floor_plan does not already say - where a "
            "door, window or opening is, how rooms connect, a wall's written length. It "
            "answers only from the plan, and only sizes written on it."
        ),
        args=LookAtFloorPlanArgs,
        owners=PLAN_READERS,
        handler=_look,
    )


def floor_plan_tools(schemas: ToolSchemas) -> list[ZoryTool[Any]]:
    return [use_plan_room_tool(schemas), look_at_floor_plan_tool()]
