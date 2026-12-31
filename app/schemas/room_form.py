"""The room form: every question a room needs, asked together.

When Nora starts a room she shows one small form - the budget (required),
the room's size, how many usually sit there and what it is for where the room
asks them, its look, and a box for anything else - instead of one question a
reply; nothing is asked after it (docs/room-one-form-plan.md).

What the client draws (`RoomForm`), what the session remembers so a tapped
choice can be read back (`RoomFormRecord`), and the answers the client sends
(`RoomFormAction`). A client names a choice by its key and never invents one:
a key the form did not offer is ignored.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RoomFormQuestionKind = Literal["budget", "size", "seats", "purpose", "colours", "style"]

MAX_ROOM_SIDE_M = Decimal(30)
"""The largest room side the size boxes take, in metres."""
MIN_ROOM_SIDE_M = Decimal(1)

MAX_FORM_TEXT = 200
"""A typed answer's length: a figure, a size or a few words of a look."""

MAX_COLOURS_CHOSEN = 3
"""Their colours lead the palette; Nora completes it (up to five)."""
MAX_STYLES_CHOSEN = 2

YOU_DECIDE = "you_decide"
"""The style chip that leaves the look to Nora."""


class RoomFormChoice(BaseModel):
    """One chip: its key, sent back when tapped, and its words."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)


class RoomFormDimensions(BaseModel):
    """Two number boxes, length and width, in metres."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    length_label: str = Field(min_length=1, max_length=40)
    width_label: str = Field(min_length=1, max_length=40)
    unit: str = Field(min_length=1, max_length=10)
    """The unit's word beside the boxes ("m")."""
    step: Decimal = Decimal("0.1")
    minimum: Decimal = MIN_ROOM_SIDE_M
    maximum: Decimal = MAX_ROOM_SIDE_M


class RoomFormQuestion(BaseModel):
    """One question on the form, with its chips and the box beside them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: RoomFormQuestionKind
    label: str = Field(min_length=1, max_length=120)
    choices: tuple[RoomFormChoice, ...] = ()
    """None for the size, which is its two number boxes alone."""
    max_choices: int = Field(default=1, ge=1)
    """One for the budget, the seats and the purpose; several colours and
    styles."""
    placeholder: str | None = Field(default=None, min_length=1, max_length=80)
    """The box beside the chips, for an answer in their own words. The colours
    have none: the style's box describes the whole look."""
    dimensions: RoomFormDimensions | None = None
    """The size's two number boxes - length and width in metres, each with up
    and down - in place of chips and a text box."""
    required: bool = False
    """Only the budget: the form is not sent without it."""

    @model_validator(mode="after")
    def _something_to_answer(self) -> RoomFormQuestion:
        if not (self.choices or self.placeholder or self.dimensions):
            raise ValueError("a question needs chips, a box or the size boxes")
        return self


class RoomForm(BaseModel):
    """The form, as a client draws it, in the reply's language."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int = Field(ge=1)
    """Which form this is in the session. The answers name it, so an old form
    cannot answer a newer one."""
    questions: tuple[RoomFormQuestion, ...] = Field(min_length=1)
    note_label: str = Field(min_length=1, max_length=120)
    """The last section, a box for anything else in their own words ("Anything
    else you'd like me to keep in mind? (Optional)"). Not one of the questions."""
    note_placeholder: str = Field(min_length=1, max_length=80)
    submit_label: str = Field(min_length=1, max_length=40)
    budget_needed: str = Field(min_length=1, max_length=120)
    """Shown under the budget when Design it is tapped without one."""
    budget_missing: bool = False
    """The last answers came without a budget: the budget is marked."""


class RoomFormRecord(BaseModel):
    """The form the session last showed, so its answers can be read back."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int = Field(ge=1)
    room: str | None = Field(default=None, max_length=60)
    """The room it was for, in words ("living room"): a look answered on it is
    that room's, never the next room's."""
    currency: str | None = None
    """The store's one currency, for a typed amount said without one."""
    budgets: dict[str, Decimal] = Field(default_factory=dict)
    """Each budget chip's key and its amount."""
    sizes: dict[str, Decimal] = Field(default_factory=dict)
    """Each size chip's key and its side in centimetres (a square room). Only
    forms made before the size was its two boxes alone (2026-12-30) have any."""
    seats: dict[str, int] = Field(default_factory=dict)
    """Each seats chip's key and the head count it records."""
    purposes: dict[str, str] = Field(default_factory=dict)
    """Each purpose chip's key and the purpose it records, in words."""
    colours: tuple[str, ...] = ()
    """The colour chips' keys: the approved colour values offered."""
    styles: tuple[str, ...] = ()
    """The style chips' keys: the approved style values offered, and
    `you_decide`."""
    looks_answered: bool = False
    """They answered the look - a chip, their own words or "you decide" - so a
    later form for the same room leaves it off. A look set by a piece in their
    cart was never answered, and is not counted here."""


class RoomFormAction(BaseModel):
    """The answers to the room form, sent with one tap on Create room plan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    form: int = Field(ge=1)
    budget: str | None = Field(default=None, min_length=1, max_length=64)
    budget_text: str | None = Field(default=None, min_length=1, max_length=MAX_FORM_TEXT)
    size: str | None = Field(default=None, min_length=1, max_length=64)
    length_m: Decimal | None = Field(default=None, ge=MIN_ROOM_SIDE_M, le=MAX_ROOM_SIDE_M)
    width_m: Decimal | None = Field(default=None, ge=MIN_ROOM_SIDE_M, le=MAX_ROOM_SIDE_M)
    """The size boxes, in metres - both, or none. `size` is a chip only older
    forms offered."""
    colours: tuple[str, ...] = Field(default=(), max_length=MAX_COLOURS_CHOSEN)
    styles: tuple[str, ...] = Field(default=(), max_length=MAX_STYLES_CHOSEN)
    look_text: str | None = Field(default=None, min_length=1, max_length=MAX_FORM_TEXT)
    seats: str | None = Field(default=None, min_length=1, max_length=64)
    purpose: str | None = Field(default=None, min_length=1, max_length=64)
    note: str | None = Field(default=None, min_length=1, max_length=MAX_FORM_TEXT)
    """Anything else they typed in the form's last box."""

    @field_validator("note", mode="before")
    @classmethod
    def _blank_is_no_note(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value
