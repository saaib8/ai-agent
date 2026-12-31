"""Building the fit form and reading its answers back (docs/fit-form-plan.md).

The form asks what a fit check needs and the session does not hold: which room
the product is for (only while that is not known) and the room's length and
width, with a box for anything else about the room. Its room chips are the
rooms this store furnishes. Answers come back as a key the form offered, two
sizes in metres, or the shopper's own words: a key it did not offer is
ignored, and nothing is guessed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.schemas.card_labels import CardLabels
from app.schemas.fit_form import FitForm, FitFormAction, FitFormRecord
from app.schemas.geometry import RoomGeometry
from app.schemas.language import ReplyLanguage
from app.schemas.room_form import RoomFormChoice, RoomFormDimensions
from app.services.room_cart import display_name
from app.services.room_form import rectangle
from app.taxonomy.rooms import room_words_key


def build_fit_form(
    *,
    number: int,
    product_id: int,
    product_name: str,
    labels: CardLabels,
    language: ReplyLanguage,
    rooms: Sequence[str],
    room_known: str | None,
) -> tuple[FitForm, FitFormRecord]:
    """The form for one product, and its record. `rooms` are the rooms to offer,
    in words; none are offered when `room_known` names the room already."""
    offered = {} if room_known else {_key(room): room for room in rooms}
    form = FitForm(
        number=number,
        title=labels.fit_form_title.replace("{name}", product_name),
        room_label=labels.fit_form_room if offered else None,
        room_choices=tuple(
            RoomFormChoice(key=key, label=display_name(key, words, language))
            for key, words in offered.items()
        ),
        size_label=labels.fit_form_size,
        dimensions=RoomFormDimensions(
            length_label=labels.room_form_length,
            width_label=labels.room_form_width,
            unit=labels.room_form_metres,
        ),
        note_label=labels.fit_form_note,
        note_placeholder=labels.fit_form_note_box,
        submit_label=labels.fit_form_submit,
        skip_label=labels.fit_form_skip,
        size_needed=labels.fit_form_size_needed,
    )
    record = FitFormRecord(number=number, product_id=product_id, rooms=offered, room=room_known)
    return form, record


@dataclass(frozen=True, slots=True)
class FitFormAnswers:
    """What the answers say, read only as far as they can be without guessing."""

    product_id: int
    skipped: bool
    room: str | None
    """The room in words - tapped, or known when the form was shown; None when
    it was asked and not answered."""
    geometry: RoomGeometry | None
    """The room's length and width, when both were given."""
    note: str | None


def read_fit_form(record: FitFormRecord, action: FitFormAction) -> FitFormAnswers | None:
    """The answers to the form on record, or None when they answer another
    (an old form). A room key the form did not offer is ignored."""
    if action.form != record.number:
        return None
    if action.skip:
        return FitFormAnswers(record.product_id, True, None, None, None)
    length, width = action.length_m, action.width_m
    return FitFormAnswers(
        product_id=record.product_id,
        skipped=False,
        room=(record.rooms.get(action.room) if action.room is not None else None) or record.room,
        geometry=(
            rectangle(length * 100, width * 100)
            if length is not None and width is not None
            else None
        ),
        note=action.note,
    )


def _key(room: str) -> str:
    """A room's chip key: its words as rooms compare them, spaced with "_"
    ("living_room"), which a room's name in Arabic is read from."""
    return room_words_key(room).replace(" ", "_")
