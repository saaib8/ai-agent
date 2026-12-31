"""Building the product form and reading its answers back (docs/product-form-plan.md).

Sara chooses which questions a kind needs; code builds them from what the
store stocks for it - the options, the size boxes and the budget box, each in
the store's own range - and leaves off any it cannot fill. A form holds every
question she chose, the budget first while it is unknown; it is built only when
two or more are left. Answers come back as keys the form offered, numbers in
its boxes, or the shopper's own words: a key it did not offer is dropped, a
number is passed on as they gave it, and everything is handed to Sara, with the
kind the form was for, to search with.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from app.schemas.card_labels import CardLabels
from app.schemas.catalog_overview import SideSpread, SubcategoryShelf
from app.schemas.language import ReplyLanguage
from app.schemas.product_form import (
    ProductForm,
    ProductFormAction,
    ProductFormChoice,
    ProductFormQuestion,
    ProductFormQuestionKind,
    ProductFormRange,
    ProductFormRecord,
    SizeSide,
)
from app.services.chip_wording import currency_word
from app.services.product_display import ProductDisplayWords, seat_words
from app.taxonomy.attributes import AttributeFamily

_SIZE_STEP = Decimal(10)
"""The size boxes move by 10 cm, and the range is rounded out to it."""

_FAMILY: dict[ProductFormQuestionKind, AttributeFamily] = {
    "colours": AttributeFamily.COLOR,
    "styles": AttributeFamily.STYLE,
    "materials": AttributeFamily.MATERIAL,
}


@dataclass(frozen=True, slots=True)
class FormStock:
    """What the store carries of the kind, as the questions may offer it -
    narrowed to what the shopper already decided where that is known."""

    category: str
    subcategory: str | None
    colours: Sequence[str] = ()
    styles: Sequence[str] = ()
    materials: Sequence[str] = ()
    seat_counts: Sequence[int] = ()
    kinds: Sequence[str] = ()
    """The stocked kinds that compare with the one asked about, it among them:
    the type question offers one of them."""
    shelf: SubcategoryShelf | None = None
    """The kind's shelf: its sizes and its price range."""
    prices: tuple[Decimal, Decimal] | None = None
    """The price range of the products meeting what they decided (a 3-seater's):
    the budget box's range in place of the shelves', when it is known."""
    beside: Sequence[SubcategoryShelf] = ()
    """The shelves of the kinds a search for it shows beside it (a sofa search
    shows sets and corner sofas): the budget box covers their prices too."""
    flat: bool = False
    """A flat thing (a rug, art): its size is its face, not its floor."""
    currency: str | None = None
    shapes: Sequence[tuple[str, str]] = ()
    """A sofa's types the store stocks and the type each searches: offered when
    Sara asks the shape (or the type, which for a sofa is its shape)."""
    shapes_without_seats: Sequence[str] = ()
    """The shapes whose type the seats answer does not apply to (a single
    seater, a chaise lounge)."""


@dataclass(frozen=True, slots=True)
class FormBuilt:
    form: ProductForm
    record: ProductFormRecord


@dataclass(frozen=True, slots=True)
class FormNotBuilt:
    """Fewer than two questions could be filled: the ones left are asked in
    chat, or none and the kind is shown."""

    left: tuple[ProductFormQuestionKind, ...]
    dropped: tuple[ProductFormQuestionKind, ...]
    """Questions chosen that the store's data cannot fill for this kind."""


@dataclass(slots=True)
class _Draft:
    questions: list[ProductFormQuestion] = field(default_factory=list)
    asked: list[ProductFormQuestionKind] = field(default_factory=list)
    offered: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dropped: list[ProductFormQuestionKind] = field(default_factory=list)
    size: tuple[SizeSide, str, Decimal, Decimal] | None = None


def build_product_form(
    *,
    number: int,
    chosen: Sequence[ProductFormQuestionKind],
    budget_known: bool,
    stock: FormStock,
    labels: CardLabels,
    words: ProductDisplayWords,
    language: ReplyLanguage,
    max_options: int,
) -> FormBuilt | FormNotBuilt:
    """The form for the questions still open - the budget while unknown, then
    Sara's in her order - or what is left when fewer than two can be filled."""
    draft = _Draft()
    wanted: list[ProductFormQuestionKind] = [] if budget_known else ["budget"]
    # A sofa's type question is its shape - straight, sectional, a single
    # seater or a chaise lounge - never a set; with fewer than two of them
    # stocked it stays the kinds that compare with it.
    asked = ("shape" if len(stock.shapes) >= 2 and q == "kind" else q for q in chosen)
    wanted += [q for q in dict.fromkeys(asked) if q != "budget"]
    for kind in wanted:
        question = _question(kind, stock, labels, words, language, max_options, draft)
        if question is None:
            draft.dropped.append(kind)
            continue
        draft.questions.append(question)
        draft.asked.append(kind)
    if len(draft.questions) < 2:
        return FormNotBuilt(left=tuple(draft.asked), dropped=tuple(draft.dropped))
    kind_words = words.kind(stock.subcategory or stock.category, language) or ""
    form = ProductForm(
        number=number,
        questions=tuple(draft.questions),
        note_label=labels.product_form_note,
        note_placeholder=labels.product_form_note_box,
        submit_label=labels.product_form_submit.replace("{kind}", kind_words),
    )
    side, word, low, high = draft.size if draft.size is not None else (None, None, None, None)
    record = ProductFormRecord(
        number=number,
        commerce_category=stock.category,
        commerce_subcategory=stock.subcategory,
        asked=tuple(draft.asked),
        offered=draft.offered,
        currency=stock.currency,
        size_side=side,
        size_flat=stock.flat,
        size_word=word,
        size_minimum=low,
        size_maximum=high,
        shapes=dict(stock.shapes) if "shape" in draft.asked else {},
        shapes_without_seats=tuple(stock.shapes_without_seats) if "shape" in draft.asked else (),
    )
    return FormBuilt(form=form, record=record)


def _question(
    kind: ProductFormQuestionKind,
    stock: FormStock,
    labels: CardLabels,
    words: ProductDisplayWords,
    language: ReplyLanguage,
    max_options: int,
    draft: _Draft,
) -> ProductFormQuestion | None:
    if kind == "budget":
        return _budget(stock, labels, language, draft)
    if kind == "size":
        return _size(stock, labels, language, draft)
    if kind == "shape":
        return _shape(stock, labels, words, language, draft)
    options: list[ProductFormChoice]
    if kind in _FAMILY:
        family = _FAMILY[kind]
        values = list(dict.fromkeys(getattr(stock, kind)))[:max_options]
        options = [ProductFormChoice(key=v, label=words.value(family, v, language)) for v in values]
    elif kind == "seats":
        counts = sorted(dict.fromkeys(c for c in stock.seat_counts if c >= 1))[:max_options]
        options = [ProductFormChoice(key=str(c), label=seat_words(c, language)) for c in counts]
    else:
        kinds = list(dict.fromkeys(stock.kinds))[:max_options]
        options = [ProductFormChoice(key=k, label=words.kind(k, language) or k) for k in kinds]
    if len(options) < 2:
        return None
    draft.offered[kind] = tuple(o.key for o in options)
    label, placeholder = _OPTION_WORDS[kind]
    return ProductFormQuestion(
        kind=kind,
        label=getattr(labels, label),
        choices=tuple(options),
        # A search is for one kind, so the type is one pick; the rest, several.
        max_choices=1 if kind == "kind" else len(options),
        placeholder=getattr(labels, placeholder),
    )


def stocked_shapes(
    shapes: Sequence[tuple[str, str]], stocked: Collection[str | None]
) -> tuple[tuple[str, str], ...]:
    """The shapes whose type the store stocks, in their reviewed order."""
    return tuple((shape, kind) for shape, kind in shapes if kind in stocked)


def shape_names(
    shapes: Sequence[tuple[str, str]],
    labels: CardLabels,
    words: ProductDisplayWords,
    language: ReplyLanguage,
) -> dict[str, str]:
    """Each shape in the customer's words: a straight sofa by its label, every
    other by the vocabulary's name for its type ("Sectional sofa", "كنبة
    زاوية"), so the form and the cards name a type alike."""
    names: dict[str, str] = {}
    for shape, kind in shapes:
        name = (
            labels.product_form_shape_straight
            if shape == "straight"
            else words.kind(kind, language)
        )
        if name:
            names[shape] = name[:1].upper() + name[1:]
    return names


def _shape(
    stock: FormStock,
    labels: CardLabels,
    words: ProductDisplayWords,
    language: ReplyLanguage,
    draft: _Draft,
) -> ProductFormQuestion | None:
    """A sofa's type, one pick: each the store stocks. Left empty, any sofa."""
    names = shape_names(stock.shapes, labels, words, language)
    options = [ProductFormChoice(key=shape, label=name) for shape, name in names.items()]
    if len(options) < 2:
        return None
    draft.offered["shape"] = tuple(o.key for o in options)
    return ProductFormQuestion(
        kind="shape",
        label=labels.product_form_shape,
        choices=tuple(options),
        max_choices=1,
    )


_OPTION_WORDS: dict[ProductFormQuestionKind, tuple[str, str]] = {
    "colours": ("product_form_colours", "product_form_colours_box"),
    "styles": ("product_form_styles", "product_form_styles_box"),
    "materials": ("product_form_materials", "product_form_materials_box"),
    "seats": ("product_form_seats", "product_form_seats_box"),
    "kind": ("product_form_kind", "product_form_kind_box"),
}


def _budget(
    stock: FormStock, labels: CardLabels, language: ReplyLanguage, draft: _Draft
) -> ProductFormQuestion | None:
    """One Up to box in the store's currency, with the real prices of what a
    search for the kind shows said above it - the kind's own and those shown
    beside it (a sofa's and a corner sofa's) - narrowed to what they decided (a
    3-seater's) when that is known. None where the store has no single currency
    or no price range."""
    if stock.currency is None:
        return None
    if stock.prices is not None and stock.prices[1] > 0:
        cheapest, dearest = stock.prices
    else:
        shelves = [s for s in (stock.shelf, *stock.beside) if s is not None and s.price_maximum > 0]
        if not shelves:
            return None
        cheapest = min(s.price_minimum for s in shelves)
        dearest = max(s.price_maximum for s in shelves)
    step = _price_step(dearest)
    low = _round(cheapest, step, ROUND_FLOOR) or step
    high = _round(dearest, step, ROUND_CEILING)
    unit = currency_word(stock.currency, language)
    return ProductFormQuestion(
        kind="budget",
        label=labels.product_form_budget,
        hint=labels.product_form_budget_hint.replace("{from}", _figure(cheapest))
        .replace("{to}", _figure(dearest))
        .replace("{unit}", unit),
        range=ProductFormRange(
            minimum=low, maximum=high, step=step, unit=unit, to_label=labels.product_form_up_to
        ),
    )


def _size(
    stock: FormStock, labels: CardLabels, language: ReplyLanguage, draft: _Draft
) -> ProductFormQuestion | None:
    """From and To boxes on the side whose sizes vary most among the kind's
    pieces here - a sofa's longer side, a bed's shorter - within the store's
    range, rounded out to 10 cm. None where no side varies."""
    shelf = stock.shelf
    if shelf is None:
        return None
    spread = shelf.face_sizes if stock.flat else shelf.floor_sizes
    if spread is None:
        return None
    both: tuple[tuple[SizeSide, SideSpread | None], ...] = (
        ("longer", spread.longer),
        ("shorter", spread.shorter),
    )
    sides = [
        (name, side)
        for name, side in both
        if side is not None and side.measured >= 2 and side.spread_cm > 0
    ]
    if not sides:
        return None
    side_name, side = max(sides, key=lambda s: s[1].spread_cm)
    word = _side_word(side_name, flat=stock.flat, long_and_shallow=shelf.long_and_shallow)
    low = _round(side.low_cm, _SIZE_STEP, ROUND_FLOOR) or _SIZE_STEP
    high = _round(side.high_cm, _SIZE_STEP, ROUND_CEILING)
    if high <= low:
        return None
    draft.size = (side_name, word, low, high)
    return ProductFormQuestion(
        kind="size",
        label=labels.product_form_size,
        hint=labels.product_form_size_hint.replace("{from}", _figure(low))
        .replace("{to}", _figure(high))
        .replace("{side}", getattr(labels, f"product_form_side_{word}")),
        range=ProductFormRange(
            minimum=low,
            maximum=high,
            step=_SIZE_STEP,
            unit=labels.product_form_cm,
            from_label=labels.product_form_from,
            to_label=labels.product_form_to,
        ),
    )


def _side_word(side: SizeSide, *, flat: bool, long_and_shallow: bool) -> str:
    """What a side is called, from the kind's shape in this store's data: a
    long, shallow piece's longer side is its width and its shorter its depth;
    otherwise the longer is its length and the shorter its width."""
    if long_and_shallow and not flat:
        return "wide" if side == "longer" else "deep"
    return "long" if side == "longer" else "wide"


def _price_step(maximum: Decimal) -> Decimal:
    if maximum < 1000:
        return Decimal(10)
    if maximum < 10000:
        return Decimal(100)
    return Decimal(500)


def _round(value: Decimal, step: Decimal, rounding: str) -> Decimal:
    return (value / step).to_integral_value(rounding=rounding) * step


def _figure(value: Decimal) -> str:
    whole = value.to_integral_value()
    return f"{whole:,.0f}" if whole == value else f"{value:,.2f}"


def read_product_form(
    record: ProductFormRecord, action: ProductFormAction
) -> dict[str, str | list[str]] | None:
    """The answers to the form on record, as Sara reads them - or None when
    they answer another (an old form). They name the kind the form was for, so
    an earlier form answered after the chat moved on still searches its kind. A
    key the form did not offer is dropped; numbers and their words are kept as
    they gave them. Nothing answered says so: they want to see products now."""
    if action.form != record.number:
        return None
    said: dict[str, str | list[str]] = {}
    picked_shape: str | None = None
    for answer in action.answers:
        question = answer.question
        if question not in record.asked:
            continue
        if question == "budget":
            amount = answer.amount_to
            if amount is not None and amount > 0 and record.currency:
                said["budget_up_to"] = f"{_figure(amount)} {record.currency}"
            continue
        if question == "size":
            sized = _size_answer(record, answer.amount_from, answer.amount_to)
            if sized:
                said["size"] = sized
            continue
        if question == "shape":
            shapes = [k for k in answer.picked if k in record.shapes]
            if len(shapes) == 1:
                picked_shape = shapes[0]
                kind = record.shapes[picked_shape]
                said["shape"] = f"{shapes[0]}: search {kind} alone (with_related_types false)"
            elif shapes:
                said["shape"] = (
                    "either: both shapes suit them - search any sofa, no shape in its words"
                )
            continue
        picked = [key for key in answer.picked if key in record.offered.get(question, ())]
        if question == "seats" and picked:
            seats = sorted(int(key) for key in picked)
            said["seats"] = str(seats[0]) if seats[0] == seats[-1] else f"{seats[0]} to {seats[-1]}"
        elif picked:
            said[question] = picked
        if answer.text:
            said[f"{question}_in_their_words"] = answer.text
    if picked_shape is not None and picked_shape in record.shapes_without_seats and "seats" in said:
        del said["seats"]
        said["seats_do_not_apply"] = (
            f"the seats they ticked are for multi-seat sofas, not a "
            f"{record.shapes[picked_shape]}: search it with no seats"
        )
    if action.note:
        said["anything_else_in_their_words"] = action.note
    if not said:
        said["nothing_chosen"] = "show them products now, with what they said before"
    # The type they picked is the kind to search: a chaise lounge from a sofa's
    # form is searched as a chaise lounge, never as the sofa the form was for.
    kind = (
        record.shapes[picked_shape]
        if picked_shape is not None
        else record.commerce_subcategory or record.commerce_category
    )
    return {"form_for_kind": kind, **said}


def _size_answer(
    record: ProductFormRecord, low: Decimal | None, high: Decimal | None
) -> str | None:
    """The boxes they moved, with the side they measure - "from 200 cm", "up to
    240 cm", "200 to 240 cm" - or None when they moved neither. A box left as it
    was is no bound: the store's range is not theirs."""
    if record.size_side is None or (low is None and high is None):
        return None
    if low is not None and high is not None and low > high:
        low, high = high, low
    if low is not None and high is not None:
        figure = f"{_figure(low)} to {_figure(high)} cm"
    elif low is not None:
        figure = f"from {_figure(low)} cm"
    else:
        assert high is not None
        figure = f"up to {_figure(high)} cm"
    plane = "face" if record.size_flat else "floor"
    return f"{figure} {record.size_word} (the piece's {record.size_side} {plane} side)"
