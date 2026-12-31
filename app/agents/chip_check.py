"""A chip that names a colour, style or material offers only what the store has.

Sara asks before she shows (CLAUDE.md 10.2), and her chips are answers the
customer can tap. A chip saying "Red" promises red is there to be had, so a
chip that names a known colour, style or material must name one the store
carries for what is being talked about - the kind she last asked about
(`ask_about`) or the one being searched, narrowed to what the customer already
decided of it (a 4-seat corner sofa's colours, not every corner sofa's) - read
from the store's own products, never from what the customer likes. Anything
else is sent back once, with what the store does carry, like a figure no tool
gave.

Plain spelling, never meaning: a chip is matched against the vocabulary by
case, spacing and separators only, whole or split on "," "/" "&" "or" "and".
A chip naming no known value ("No preference", "Warm neutrals") is not checked.
Arabic chips are read by the Arabic names the reviewed file gives. A product
feature's value ("Tufted") is checked the same way, for the kinds talked about,
while features are on (CLAUDE.md 39); a word that is also a colour or style is
read as that, and a material's may be the piece's own or one of its parts'.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import NamedTuple

from app.agents.context import ToolContext
from app.agents.decided_stock import decided, decided_pool, looks_of
from app.agents.services import AgentServices
from app.agents.work import TurnWork
from app.core.exceptions import IntegrationUnavailableError
from app.schemas.agent_state import AgentStateV1
from app.schemas.catalog_overview import SubcategoryShelf
from app.schemas.discovery import ProductSearchRequest
from app.schemas.text_choice import TextReplyChoice, validate_text_choices
from app.taxonomy.attributes import AttributeFamily, CatalogAttributes, spelling_key
from app.taxonomy.features import FeatureType, FeatureValues, ProductFeature, value_words

_PARTS = re.compile(r"\s*(?:,|/|&|\bor\b|\band\b|،|\bأو\b|\bو\b)\s*", re.IGNORECASE)


class _Known(NamedTuple):
    """One value a chip may name: what it is of, how it is stored, its Arabic
    name, and whether it is a feature's."""

    of: str
    value: str
    arabic: str | None
    feature: bool = False


async def chips_not_in_stock(
    choices: Sequence[TextReplyChoice], work: TurnWork, context: ToolContext
) -> list[str]:
    """Each chip value the store does not carry for the kind talked about, as
    `family: value`. Nothing is sent back when the shelf cannot be read now."""
    attributes = context.services.attributes
    features = features_talked_of(context.services, work.staged)
    known = _vocabulary(attributes, features)
    named = [
        hit
        for choice in choices
        for text in (choice.label, choice.value)
        for part in _parts(text)
        if (hit := known.get(spelling_key(part))) is not None
    ]
    if not named:
        return []
    carried = await _carried(work, context)
    if carried is None:
        return []
    looks, listed = carried
    off: list[str] = []
    for hit in named:
        entry = f"{hit.of}: {hit.value}"
        if hit.feature:
            offered = listed
        elif hit.of == AttributeFamily.MATERIAL.value:
            # "Ceramic" may be a lamp's base: a part's material is a feature.
            offered = looks | listed
        else:
            offered = looks
        if spelling_key(hit.value) not in offered and entry not in off:
            off.append(entry)
    return off


async def _carried(work: TurnWork, context: ToolContext) -> tuple[set[str], set[str]] | None:
    """Every colour, style and material the store carries for what is being
    talked about, and every feature value, as spelling keys - None when the
    catalog cannot be read now.

    Each kind talked about - the one last asked about, the one being searched -
    counts the products meeting what the customer decided of it (4 seats, a
    budget), and its whole shelf, with the kinds shown beside it, only when
    nothing is decided or nothing meets it."""
    services = context.services
    carried: set[str] = set()
    listed: set[str] = set()
    whole_kinds: set[tuple[str, str | None]] = set()
    for category, subcategory, chosen in _talked_of(work.staged):
        pool = await decided_pool(services, chosen, context.retailer) if chosen else ()
        if pool:
            for values in looks_of(pool):
                carried.update(spelling_key(v) for v in values)
            listed.update(v for p in pool for v in _feature_keys(p.features))
            continue
        whole_kinds.add((category, subcategory))
        if services.seating is not None:
            # What a search for the kind shows beside it is on offer too.
            whole_kinds.update((category, b) for b in services.seating.shown_with(subcategory))
    if whole_kinds:
        try:
            overview = await services.capabilities.overview(context.retailer)
        except IntegrationUnavailableError:
            return None
        for shelf in overview.shelves:
            if _talked_about(shelf, whole_kinds):
                looks = (*shelf.colours, *shelf.styles, *shelf.materials)
                carried.update(spelling_key(value) for value in looks)
                listed.update(_feature_keys(shelf.features))
    return carried, listed


def _feature_keys(features: Sequence[FeatureValues]) -> Iterator[str]:
    return (spelling_key(value_words(v)) for f in features for v in f.values)


def features_talked_of(services: AgentServices, state: AgentStateV1) -> tuple[ProductFeature, ...]:
    """The features of every kind being talked about, with the kinds shown
    beside it, that a chip could name a value of. None while features are off."""
    if not services.features:
        return ()
    kinds: dict[str, None] = {}
    for _, subcategory, _ in _talked_of(state):
        if subcategory is not None:
            kinds[subcategory] = None
            if services.seating is not None:
                kinds.update(dict.fromkeys(services.seating.shown_with(subcategory)))
    return tuple(
        f
        for kind in kinds
        for f in services.features.of(kind)
        if f.is_filter and f.type is FeatureType.ENUM
    )


def _talked_of(state: AgentStateV1) -> list[tuple[str, str | None, ProductSearchRequest | None]]:
    """The kinds being talked about, each with what is decided of it: the one
    last asked about and the one being searched, with the types searched beside
    it."""
    talked: list[tuple[str, str | None, ProductSearchRequest | None]] = []
    if state.kind_asked is not None:
        asked = state.kind_asked
        talked.append((asked.commerce_category, asked.commerce_subcategory, asked.decided))
    if state.active_search is not None:
        request = state.active_search.request
        chosen = decided(request)
        talked.append((request.commerce_category, request.commerce_subcategory, chosen))
        if chosen is None:
            talked.extend(
                (request.commerce_category, kind, None) for kind in request.alongside_subcategories
            )
    return talked


def _talked_about(shelf: SubcategoryShelf, kinds: set[tuple[str, str | None]]) -> bool:
    return any(
        shelf.commerce_category == category
        and (subcategory is None or shelf.commerce_subcategory == subcategory)
        for category, subcategory in kinds
    )


def _vocabulary(
    attributes: CatalogAttributes, features: Sequence[ProductFeature] = ()
) -> dict[str, _Known]:
    known: dict[str, _Known] = {}
    for family in AttributeFamily:
        for value in attributes.values(family):
            arabic = attributes.arabic(family, value)
            word = _Known(family.value, value, arabic)
            known.setdefault(spelling_key(value), word)
            if arabic:
                known.setdefault(spelling_key(arabic), word)
    for feature in features:
        for value, arabic in feature.options.items():
            word = _Known(feature.name.replace("_", " "), value, arabic, feature=True)
            known.setdefault(spelling_key(value), word)
            if arabic:
                known.setdefault(spelling_key(arabic), word)
    return known


def _parts(text: str) -> Iterator[str]:
    yield text
    pieces = [p for p in _PARTS.split(text) if p and p.strip()]
    if len(pieces) > 1:
        yield from pieces


def worded_in_their_language[C: TextReplyChoice](
    choices: Sequence[C],
    attributes: CatalogAttributes,
    arabic: bool,
    *,
    features: Sequence[ProductFeature] = (),
) -> tuple[C, ...]:
    """In an Arabic reply, a chip naming colours, styles or materials reads by
    the vocabulary's Arabic names, as the cards and the form do - never an
    English word in Arabic letters ("مودرن"). Read from the chip's value (its
    approved values), else its label; a chip naming anything else, or a value
    with no Arabic name yet, keeps the agent's words. Chips that would then
    read alike keep the agent's words too.

    A chip whose value named only approved values sends the same Arabic words
    when tapped, so the customer's message reads as they tapped it ("أبيض",
    never "White") and the agent reads it as any Arabic message (2026-12-30)."""
    if not arabic or not choices:
        return tuple(choices)
    known = _vocabulary(attributes, features)
    worded: list[C] = []
    for choice in choices:
        from_value = _named(choice.value, known)
        named = from_value or _named(choice.label, known)
        found = [hit.arabic for hit in named or ()]
        names = [name for name in found if name]
        if not names or len(names) < len(found):
            worded.append(choice)
            continue
        label = (names[0] + "".join(f" و{name}" for name in names[1:]))[:80]
        update = {"label": label, "value": label} if from_value else {"label": label}
        worded.append(choice.model_copy(update=update))
    try:
        return validate_text_choices(tuple(worded))
    except ValueError:
        return tuple(choices)


def _named(text: str, known: Mapping[str, _Known]) -> list[_Known] | None:
    """Every approved value the text names and nothing else - whole, split on
    "," "/" "and", or word by word, longest value first ("Light Grey", not
    "Light") - or None when any part names none."""
    named: list[_Known] = []
    for piece in [p for p in _PARTS.split(text) if p and p.strip()]:
        words = spelling_key(piece).split()
        start = 0
        while start < len(words):
            for end in range(len(words), start, -1):
                hit = known.get(" ".join(words[start:end]))
                if hit is not None:
                    if hit not in named:
                        named.append(hit)
                    start = end
                    break
            else:
                return None
    return named or None
