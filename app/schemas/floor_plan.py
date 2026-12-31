"""A floor plan the customer sent in the chat, and the rooms read from it.

A photo sent with a message that the room check says is not a room is looked
at once more: is it a floor plan? When it is, the rooms drawn on it - their
names, the sizes written on them, and the sides their doors and windows are on
- are read once and kept for the chat, so Nora can talk about the plan, take
one of its rooms as the room she designs, and check fit against its real size.

**Only what is written on the plan.** A size is read only where the plan
writes it; a room whose size is not written has none, and nothing is measured
off the drawing or a scale bar. The plan is the customer's own document, so a
room taken from it is the customer's room exactly as if they had said its size
(`RoomMeasurement` stays `user_provided`) - and Nora says the size she read, so
a misread is theirs to correct.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.chat_photo import CHAT_PHOTO_ID_PATTERN

MAX_PLAN_ROOMS: Final[int] = 20
"""A home's rooms, not a building's: more than this is not one plan."""

MAX_PLAN_NAME_CHARS: Final[int] = 40


class PlanSide(StrEnum):
    """A side of a room as the plan is drawn - never a compass direction,
    which a plan does not reliably give."""

    TOP = "top"
    BOTTOM = "bottom"
    LEFT = "left"
    RIGHT = "right"


# ── what the vision model answers ──────────────────────────────────────────
# Plain types, every field required, no bounds: the provider's strict schema
# takes nothing else. Code checks every value before it is kept.

PlanUnit = Literal["mm", "cm", "m", "in", "ft"]


class PlanSize(BaseModel):
    """One size written on the plan, in the unit it is written in. Feet and
    inches are given as feet ("12'6\"" is 12.5 ft)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: float
    unit: PlanUnit


class PlanRoomReading(BaseModel):
    """One room as the vision model read it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    """Its label on the plan ("Master bedroom", "Living"), or what it plainly
    is when it has none ("Bathroom")."""
    side_a: PlanSize | None
    side_b: PlanSize | None
    """The two sizes written on the room, in either order - None when the plan
    writes none."""
    doors: list[PlanSide]
    windows: list[PlanSide]


class FloorPlanReading(BaseModel):
    """The vision model's answer: whether it is a floor plan, and its rooms."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    is_floor_plan: bool
    rooms: list[PlanRoomReading]


class PlanSizeSeen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    what: str
    """What the size measures, in a few words ("the kitchen's long wall")."""
    size: PlanSize


class PlanAnswer(BaseModel):
    """The vision model's answer to one question about the plan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    answer: str
    """In words, with no figures: any size goes in `sizes`."""
    sizes: list[PlanSizeSeen]
    can_tell: bool
    """False when the plan does not show what was asked."""


# ── what the chat keeps ────────────────────────────────────────────────────


class FloorPlanRoom(BaseModel):
    """One room of the plan as the chat keeps it, its sizes in centimetres -
    the longer side as its length."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int = Field(ge=1, le=MAX_PLAN_ROOMS)
    """Its place in the plan's list - what Nora's `use_plan_room` names."""
    name: str = Field(min_length=1, max_length=MAX_PLAN_NAME_CHARS)
    length_cm: Decimal | None = Field(default=None, gt=0)
    width_cm: Decimal | None = Field(default=None, gt=0)
    doors: tuple[PlanSide, ...] = ()
    windows: tuple[PlanSide, ...] = ()


class FloorPlanState(BaseModel):
    """The floor plan sent in this chat - its rooms, never the picture."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_id: str = Field(pattern=CHAT_PHOTO_ID_PATTERN)
    rooms: tuple[FloorPlanRoom, ...] = Field(default=(), max_length=MAX_PLAN_ROOMS)
    room_in_use: int | None = Field(default=None, ge=1, le=MAX_PLAN_ROOMS)
    """The plan room taken as the room on record (`use_plan_room`), by number."""
    sent_last: bool = True
    """The plan is the newest picture they sent: a photo sent after it turns
    this off, so "this" in a message with a photo means the photo."""

    def room(self, number: int) -> FloorPlanRoom | None:
        return next((r for r in self.rooms if r.number == number), None)


class FloorPlanImage(BaseModel):
    """The plan's picture, kept beside the session for questions about it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_id: str = Field(pattern=CHAT_PHOTO_ID_PATTERN)
    jpeg_b64: str = Field(min_length=1)
