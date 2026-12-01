"""A floor plan sent in the chat: recognised, read once, asked about.

The photo a message carries is room-checked first (`ChatPhotoService`); only a
photo that is not a room is shown to this reader, so a room photo costs
nothing more. One vision call answers whether it is a floor plan and lists its
rooms; when it is, the rooms are kept on the session and the picture beside
it, for Nora's questions about the plan later.

A reading that fails is never "not a plan" said to the customer: the photo
stays the ordinary photo it arrived as, and the failure is logged.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from decimal import Decimal

from app.core.exceptions import LLMRequestError, LLMResponseInvalidError, LLMUnavailableError
from app.core.logging import get_logger
from app.prompts.floor_plan.v1 import (
    LOOK_INSTRUCTIONS,
    READ_INSTRUCTIONS,
    READ_USER,
    VERSION,
    look_user,
)
from app.repositories.floor_plans import FloorPlanStore
from app.schemas.chat_photo import ChatPhoto
from app.schemas.dimensions import CENTIMETRES_PER_UNIT, DimensionUnit
from app.schemas.floor_plan import (
    MAX_PLAN_NAME_CHARS,
    MAX_PLAN_ROOMS,
    FloorPlanImage,
    FloorPlanReading,
    FloorPlanRoom,
    FloorPlanState,
    PlanAnswer,
    PlanRoomReading,
    PlanSide,
    PlanSize,
)
from app.schemas.retailer import RetailerContext
from app.services.object_description import VisionClient

logger = get_logger(__name__)

SMALLEST_ROOM_SIDE_CM = Decimal(50)
LARGEST_ROOM_SIDE_CM = Decimal(5000)
"""A size outside these is a misreading (a millimetre plan read as metres), not
a room: it is dropped, never kept as the room's size."""

_MAX_ANSWER_CHARS = 600
_MAX_SIZES_SEEN = 8


def centimetres(size: PlanSize | None) -> Decimal | None:
    """A written size in centimetres, through the catalog's own unit table - or
    None when it is no room's size."""
    if size is None or size.value <= 0:
        return None
    cm = (Decimal(str(size.value)) * CENTIMETRES_PER_UNIT[DimensionUnit(size.unit)]).quantize(
        Decimal("1")
    )
    return cm if SMALLEST_ROOM_SIDE_CM <= cm <= LARGEST_ROOM_SIDE_CM else None


def plan_room(number: int, reading: PlanRoomReading) -> FloorPlanRoom:
    """One room as the chat keeps it: its longer side its length."""
    sides = sorted(
        (cm for cm in (centimetres(reading.side_a), centimetres(reading.side_b)) if cm is not None),
        reverse=True,
    )
    name = " ".join(reading.name.split())[:MAX_PLAN_NAME_CHARS] or f"Room {number}"
    return FloorPlanRoom(
        number=number,
        name=name,
        length_cm=sides[0] if sides else None,
        width_cm=sides[1] if len(sides) > 1 else None,
        doors=tuple(dict.fromkeys(PlanSide(s) for s in reading.doors)),
        windows=tuple(dict.fromkeys(PlanSide(s) for s in reading.windows)),
    )


@dataclass(frozen=True, slots=True)
class SizeSeen:
    what: str
    centimetres: Decimal


@dataclass(frozen=True, slots=True)
class PlanLook:
    """What the plan shows about one question: words, and the sizes written."""

    answer: str
    can_tell: bool
    sizes: tuple[SizeSeen, ...]


class FloorPlanService:
    def __init__(self, reader: VisionClient, store: FloorPlanStore) -> None:
        self._reader = reader
        self._store = store

    async def read(
        self, photo: ChatPhoto, *, session_id: str, context: RetailerContext
    ) -> FloorPlanState | None:
        """The plan's rooms, kept with its picture - or None when it is not a
        floor plan, or the reading could not be made."""
        started = time.perf_counter()
        jpeg = base64.b64decode(photo.jpeg_b64)
        try:
            reading = await self._reader.parse_images(
                instructions=READ_INSTRUCTIONS,
                user_input=READ_USER,
                images=[jpeg],
                schema=FloorPlanReading,
            )
        except (LLMUnavailableError, LLMRequestError, LLMResponseInvalidError) as exc:
            logger.warning(
                "floor_plan_read_failed", store_id=context.store_id, error_type=type(exc).__name__
            )
            return None
        if not reading.is_floor_plan:
            return None
        rooms = tuple(
            plan_room(n, room) for n, room in enumerate(reading.rooms[:MAX_PLAN_ROOMS], start=1)
        )
        await self._store.save(
            context.store_id,
            session_id,
            FloorPlanImage(plan_id=photo.photo_id, jpeg_b64=photo.jpeg_b64),
        )
        logger.info(
            "floor_plan_read",
            store_id=context.store_id,
            rooms=len(rooms),
            rooms_sized=sum(1 for r in rooms if r.length_cm is not None),
            prompt_version=VERSION,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return FloorPlanState(plan_id=photo.photo_id, rooms=rooms)

    async def has_picture(
        self, plan: FloorPlanState, *, session_id: str, context: RetailerContext
    ) -> bool:
        return await self._store.load(context.store_id, session_id, plan.plan_id) is not None

    async def look(
        self, plan: FloorPlanState, question: str, *, session_id: str, context: RetailerContext
    ) -> PlanLook | None:
        """What the plan shows about a question - None when its picture has
        expired or the vision model could not answer."""
        image = await self._store.load(context.store_id, session_id, plan.plan_id)
        if image is None:
            return None
        try:
            answer = await self._reader.parse_images(
                instructions=LOOK_INSTRUCTIONS,
                user_input=look_user(question),
                images=[base64.b64decode(image.jpeg_b64)],
                schema=PlanAnswer,
            )
        except (LLMUnavailableError, LLMRequestError, LLMResponseInvalidError) as exc:
            logger.warning(
                "floor_plan_look_failed", store_id=context.store_id, error_type=type(exc).__name__
            )
            return None
        sizes = tuple(
            SizeSeen(what=" ".join(seen.what.split())[:80], centimetres=cm)
            for seen in answer.sizes[:_MAX_SIZES_SEEN]
            if (cm := centimetres(seen.size)) is not None and seen.what.strip()
        )
        return PlanLook(
            answer=" ".join(answer.answer.split())[:_MAX_ANSWER_CHARS],
            can_tell=answer.can_tell,
            sizes=sizes,
        )


def area_m2(room: FloorPlanRoom) -> Decimal | None:
    """The room's floor area in square metres, from its written sizes - None
    when either is missing. Rounded to the hundredth, as `calculate` does."""
    if room.length_cm is None or room.width_cm is None:
        return None
    return (room.length_cm * room.width_cm / Decimal(10_000)).quantize(Decimal("0.01"))
