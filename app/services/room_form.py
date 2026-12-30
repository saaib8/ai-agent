"""Building the room form and reading its answers back (docs/room-one-form-plan.md).

The form asks everything a room needs - the budget (required), the room's
size, how many usually sit there and what it is for where the room asks them
(`room_pieces_v1.yaml` `form`), its look, and a box for anything else -
leaving off what is already known. The size is the room's length and width in
two number boxes, with no chips. Its chips are fixed amounts from settings, the
reviewed seats and purposes, and the looks this store stocks for
the room's main piece; nothing is worked out from the store's prices. Answers come back as
keys the form offered, or the shopper's own words: a key it did not offer is
ignored, a figure is read only where it can be read without guessing, and
anything else is handed to Nora as their words.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.core.config import RoomFormSettings
from app.core.numbers import parse_stated_amount
from app.schemas.card_labels import CardLabels
from app.schemas.catalog_overview import CatalogOverview
from app.schemas.discovery import PriceConstraint
from app.schemas.geometry import RoomGeometry, RoomMeasurement, RoomMeasurementRole
from app.schemas.language import ReplyLanguage
from app.schemas.room_form import (
    MAX_COLOURS_CHOSEN,
    MAX_STYLES_CHOSEN,
    YOU_DECIDE,
    RoomForm,
    RoomFormAction,
    RoomFormChoice,
    RoomFormDimensions,
    RoomFormQuestion,
    RoomFormRecord,
)
from app.services.card_labels import card_labels
from app.services.product_display import ProductDisplayWords, price_words
from app.taxonomy.attributes import AttributeFamily
from app.taxonomy.rooms import RoomFormAsks

NOTHING_MORE = RoomFormAsks()
"""A room that asks neither seats nor a purpose."""

_PURPOSES = ("family", "hosting", "reading", "children")

"""The multiplication sign, as in "3 \u00d7 3 m"."""
_FIGURE = re.compile(r"\d[\d,.]*\s*[kK]?")


@dataclass(frozen=True, slots=True)
class FormKnown:
    """What the room already has on record, left off the form. The colours and
    the style are apart: "a blue bedroom" says the colours and leaves the style
    to ask."""

    budget: bool = False
    size: bool = False
    seats: bool = False
    purpose: bool = False
    colours: bool = False
    styles: bool = False
    look_from_pick: bool = False
    """A piece in their cart sets the room's look (the sofa it is designed
    around): colours and style are left off, but never counted as answered."""


def build_room_form(
    *,
    number: int,
    settings: RoomFormSettings,
    labels: CardLabels,
    words: ProductDisplayWords,
    language: ReplyLanguage,
    overview: CatalogOverview,
    main_kinds: Sequence[str],
    known: FormKnown,
    asks: RoomFormAsks = NOTHING_MORE,
    budget_missing: bool = False,
    room: str | None = None,
) -> tuple[RoomForm, RoomFormRecord] | None:
    """The form for what is still unknown, and its record - or None when
    everything it would ask is known already."""
    currency = overview.currency
    questions: list[RoomFormQuestion] = []
    budgets: dict[str, Decimal] = {}
    seats: dict[str, int] = {}
    purposes: dict[str, str] = {}
    colours: tuple[str, ...] = ()
    style_keys: tuple[str, ...] = ()
    if not known.budget:
        unit = currency or ""
        for amount in settings.budget_amounts:
            budgets[str(amount)] = Decimal(amount)
        questions.append(
            RoomFormQuestion(
                kind="budget",
                label=labels.room_form_budget,
                choices=tuple(
                    RoomFormChoice(
                        key=key,
                        label=price_words(value, unit, language) if unit else f"{value:,}",
                    )
                    for key, value in budgets.items()
                ),
                placeholder=labels.room_form_budget_box,
                required=True,
            )
        )
    if not known.size:
        # One question, the room's dimensions: length and width, no size chips.
        questions.append(
            RoomFormQuestion(
                kind="size",
                label=labels.room_form_size,
                dimensions=RoomFormDimensions(
                    length_label=labels.room_form_length,
                    width_label=labels.room_form_width,
                    unit=labels.room_form_metres,
                ),
            )
        )
    if asks.seats and not known.seats:
        seats = dict(asks.seats)
        questions.append(
            RoomFormQuestion(
                kind="seats",
                label=labels.room_form_seats,
                choices=tuple(
                    RoomFormChoice(key=key, label=key.replace("-", "\u2013")) for key in seats
                ),
            )
        )
    if asks.purpose and not known.purpose:
        english = card_labels(ReplyLanguage.EN)
        purposes = {key: _purpose(english, key) for key in _PURPOSES}
        questions.append(
            RoomFormQuestion(
                kind="purpose",
                label=labels.room_form_purpose,
                choices=tuple(
                    RoomFormChoice(key=key, label=_purpose(labels, key)) for key in _PURPOSES
                ),
            )
        )
    if not (known.colours or known.look_from_pick):
        colours = _stocked(overview, main_kinds, settings.max_looks, "colours")
        if colours:
            questions.append(
                RoomFormQuestion(
                    kind="colours",
                    label=labels.room_form_colours,
                    choices=tuple(
                        RoomFormChoice(
                            key=colour, label=words.value(AttributeFamily.COLOR, colour, language)
                        )
                        for colour in colours
                    ),
                    max_choices=min(MAX_COLOURS_CHOSEN, len(colours)),
                )
            )
    if not (known.styles or known.look_from_pick):
        styles = _stocked(overview, main_kinds, settings.max_looks, "styles")
        style_keys = (*styles, YOU_DECIDE)
        questions.append(
            RoomFormQuestion(
                kind="style",
                label=labels.room_form_style,
                choices=(
                    *(
                        RoomFormChoice(
                            key=style, label=words.value(AttributeFamily.STYLE, style, language)
                        )
                        for style in styles
                    ),
                    RoomFormChoice(key=YOU_DECIDE, label=labels.room_form_you_decide),
                ),
                max_choices=MAX_STYLES_CHOSEN,
                placeholder=labels.room_form_look_box,
            )
        )
    if not questions:
        return None
    form = RoomForm(
        number=number,
        questions=tuple(questions),
        note_label=labels.room_form_note,
        note_placeholder=labels.room_form_note_box,
        submit_label=labels.room_form_submit,
        budget_needed=labels.room_form_budget_needed,
        budget_missing=budget_missing and not known.budget,
    )
    record = RoomFormRecord(
        number=number,
        room=room,
        currency=currency,
        budgets=budgets,
        seats=seats,
        purposes=purposes,
        colours=colours,
        styles=style_keys,
        looks_answered=known.colours and known.styles,
    )
    return form, record


@dataclass(frozen=True, slots=True)
class RoomFormAnswers:
    """What the answers say, read only as far as they can be without guessing."""

    budget: PriceConstraint | None
    geometry: RoomGeometry | None
    colours: tuple[str, ...]
    """The approved colours chosen."""
    styles: tuple[str, ...]
    """The approved styles chosen; "you decide" is not one."""
    look_left_to_nora: bool
    budget_words: str | None
    """A typed budget that could not be read as one amount."""
    look_words: str | None
    head_count: int | None = None
    """How many usually sit there, from the seats chip."""
    purpose: str | None = None
    """What the room is mostly for, from the purpose chip, in words."""
    note: str | None = None
    """Anything else they typed, their own words."""

    @property
    def budget_missing(self) -> bool:
        return self.budget is None and self.budget_words is None


def read_room_form(record: RoomFormRecord, action: RoomFormAction) -> RoomFormAnswers | None:
    """The answers to the form on record, or None when they answer another
    (an old form). A key the form did not offer is ignored."""
    if action.form != record.number:
        return None
    budget: PriceConstraint | None = None
    budget_words: str | None = None
    if action.budget is not None and action.budget in record.budgets and record.currency:
        budget = PriceConstraint(currency=record.currency, max_amount=record.budgets[action.budget])
    elif action.budget_text is not None:
        amount = _amount(action.budget_text)
        if amount is not None and record.currency:
            budget = PriceConstraint(currency=record.currency, max_amount=amount)
        else:
            budget_words = action.budget_text
    geometry: RoomGeometry | None = None
    if action.size is not None and action.size in record.sizes:
        side = record.sizes[action.size]
        geometry = rectangle(side, side)
    elif action.length_m is not None and action.width_m is not None:
        geometry = rectangle(action.length_m * 100, action.width_m * 100)
    styles = tuple(key for key in action.styles if key in record.styles)
    return RoomFormAnswers(
        budget=budget,
        geometry=geometry,
        colours=tuple(key for key in action.colours if key in record.colours),
        styles=tuple(key for key in styles if key != YOU_DECIDE),
        look_left_to_nora=YOU_DECIDE in styles,
        budget_words=budget_words,
        look_words=action.look_text,
        head_count=record.seats.get(action.seats) if action.seats else None,
        purpose=record.purposes.get(action.purpose) if action.purpose else None,
        note=action.note,
    )


def _purpose(labels: CardLabels, key: str) -> str:
    return {
        "family": labels.room_form_purpose_family,
        "hosting": labels.room_form_purpose_hosting,
        "reading": labels.room_form_purpose_reading,
        "children": labels.room_form_purpose_children,
    }[key]


def _stocked(
    overview: CatalogOverview,
    main_kinds: Sequence[str],
    limit: int,
    values: Literal["colours", "styles"],
) -> tuple[str, ...]:
    """The colours or styles this store stocks for the room's main piece, most
    widely stocked kinds first; across every kind when the room's main piece is
    not reviewed."""
    shelves = [
        s
        for s in overview.shelves
        if s.commerce_subcategory is not None
        and (not main_kinds or s.commerce_subcategory in main_kinds)
    ]
    shelves.sort(key=lambda s: -s.active_count)
    stocked = list(dict.fromkeys(v for shelf in shelves for v in getattr(shelf, values)))
    return tuple(stocked[:limit])


def _amount(text: str) -> Decimal | None:
    """One amount in what they typed ("8000", "8,000 SAR", "8k"), or None."""
    figures = _FIGURE.findall(text)
    if len(figures) != 1:
        return None
    try:
        amount = parse_stated_amount(figures[0].replace(" ", ""))
    except ValueError:
        return None
    return amount if amount > 0 else None


def rectangle(length_cm: Decimal, width_cm: Decimal) -> RoomGeometry:
    return RoomGeometry(
        measurements=(
            RoomMeasurement(role=RoomMeasurementRole.ROOM_LENGTH, centimetres=length_cm),
            RoomMeasurement(role=RoomMeasurementRole.ROOM_WIDTH, centimetres=width_cm),
        )
    )
