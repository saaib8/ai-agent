"""The fit form: what a fit check needs, asked together (docs/fit-form-plan.md).

When a customer asks whether a product fits and their room's size is not on
record, Nora shows one small form beneath her one-line reply - which room it
is for, the room's length and width, and a box for anything else about the
room - with Check fit and Skip for now, in place of asking it in chat
(the behaviour simulator's scenario 01, agreed 2026-12-29).

What the client draws (`FitForm`), what the session remembers so its answers
can be read back (`FitFormRecord`), and the answers the client sends
(`FitFormAction`). A client names a room by its key and never invents one: a
key the form did not offer is ignored.
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.room_form import (
    MAX_FORM_TEXT,
    MAX_ROOM_SIDE_M,
    MIN_ROOM_SIDE_M,
    RoomFormChoice,
    RoomFormDimensions,
)


class FitForm(BaseModel):
    """The form, as a client draws it, every word in the reply's language."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int = Field(ge=1)
    """Which fit form this is in the session. The answers name it, so an old
    form cannot answer a newer one."""
    title: str = Field(min_length=1, max_length=200)
    """"Check if <the product> fits"."""
    room_label: str | None = Field(default=None, min_length=1, max_length=120)
    """Which room it is for - only while the room is not known."""
    room_choices: tuple[RoomFormChoice, ...] = ()
    """The rooms this store furnishes, one to tap; empty when the room is known."""
    size_label: str = Field(min_length=1, max_length=120)
    dimensions: RoomFormDimensions
    """The room's length and width, in metres - both needed to check a fit."""
    note_label: str = Field(min_length=1, max_length=120)
    note_placeholder: str = Field(min_length=1, max_length=120)
    """The box for anything else about the room, in their own words."""
    submit_label: str = Field(min_length=1, max_length=40)
    skip_label: str = Field(min_length=1, max_length=40)
    size_needed: str = Field(min_length=1, max_length=120)
    """Shown under the size when Check fit is tapped without both sides."""


class FitFormRecord(BaseModel):
    """The fit form the session last showed, so its answers can be read back."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int = Field(ge=1)
    product_id: int = Field(ge=1)
    """The product whose fit is checked - kept on the session, never shown to
    a model or a client."""
    rooms: dict[str, str] = Field(default_factory=dict)
    """Each room chip's key and the room in words ("living room")."""
    room: str | None = None
    """The room in words, when it was known and not asked."""


class FitFormAction(BaseModel):
    """The answers to the fit form: Check fit with the room and its size, or
    Skip for now."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    form: int = Field(ge=1)
    skip: bool = False
    """Skip for now: no fit check, and nothing on the form is read."""
    room: str | None = Field(default=None, min_length=1, max_length=64)
    length_m: Decimal | None = Field(default=None, ge=MIN_ROOM_SIDE_M, le=MAX_ROOM_SIDE_M)
    width_m: Decimal | None = Field(default=None, ge=MIN_ROOM_SIDE_M, le=MAX_ROOM_SIDE_M)
    """The size boxes, in metres. Both, or the size is not given."""
    note: str | None = Field(default=None, min_length=1, max_length=MAX_FORM_TEXT)
