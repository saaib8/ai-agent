"""Product features as the agents ask for them and read them (CLAUDE.md 39).

An agent writes a feature in the customer's words - "headboard: tufted",
"storage: yes" - and code finds the stored feature and value it spells for the
kinds being searched. Spelling only, and only where it names exactly one: a
word that names none, or two, is not applied and the agent is told what the
kind does record. A feature a product does not name is *not listed*, never
"no" - so "without storage" orders and never hides.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import Field

from app.agents.decided_stock import with_kinds_beside
from app.agents.services import AgentServices
from app.agents.tools.base import ToolArgs
from app.schemas.agent_state import ActiveSearchState
from app.schemas.catalog_overview import SubcategoryShelf
from app.schemas.grounding import GroundedProduct
from app.schemas.product import ProductCandidate
from app.schemas.query import RankingLean, ResolvedSearch
from app.taxonomy.attributes import spelling_key
from app.taxonomy.features import (
    NO,
    YES,
    FeatureType,
    FeatureValue,
    FeatureValues,
    ProductFeature,
    ProductFeatures,
    ordered_by_stock,
    value_words,
)

MAX_ASKED = 6
"""Features one search may name in each list."""
MAX_OFFERED = 6
MAX_VALUES_OFFERED = 8
"""What a kind's shelf offers to ask about: its most listed features, each with
its most stocked values."""
NOT_LISTED = "not listed"


class FeatureAsk(ToolArgs):
    name: str = Field(
        min_length=1,
        max_length=60,
        description="The feature: 'headboard type', 'storage', 'extendable'.",
    )
    value: str = Field(
        min_length=1,
        max_length=60,
        description="The value wanted, or yes / no: 'tufted', 'yes'.",
    )


def feature_fields() -> dict[str, Any]:
    """The search arguments that name features - added only where they are on."""
    return {
        "features_required": (
            list[FeatureAsk],
            Field(
                default_factory=list,
                max_length=MAX_ASKED,
                description=(
                    "Features they insist on ('it must have storage'): a filter. The same "
                    "feature twice means either value. Colour, style, material, size, seats, "
                    "price and the kind itself have their own fields."
                ),
            ),
        ),
        "features_wanted": (
            list[FeatureAsk],
            Field(
                default_factory=list,
                max_length=MAX_ASKED,
                description=(
                    "Features they would like: first in the order, nothing hidden. What they "
                    "want to be without ('no wheels') goes here too, with the value no."
                ),
            ),
        ),
    }


# ── from their words to stored values ───────────────────────────────────────


def with_features(
    services: AgentServices, search: Any, resolved: ResolvedSearch
) -> tuple[ResolvedSearch, dict[str, Any]]:
    """The search with the features the agent named, and what of them could not
    be applied - whose words then rank by meaning, like any other wording."""
    required: list[FeatureAsk] = getattr(search, "features_required", [])
    wanted: list[FeatureAsk] = getattr(search, "features_wanted", [])
    if not required and not wanted:
        return resolved, {}
    kinds = with_kinds_beside(services, resolved.request).subcategories
    must: dict[str, list[FeatureValue]] = {}
    like: dict[str, list[FeatureValue]] = {}
    missed: list[FeatureAsk] = []
    for asks, into in ((required, must), (wanted, like)):
        for ask in asks:
            found = _stored(services.features, kinds, ask)
            if found is None:
                missed.append(ask)
                continue
            # Nobody records what a product is without, so its absence orders.
            target = like if False in found.values and found.values == (False,) else into
            values = target.setdefault(found.name, [])
            values.extend(v for v in found.values if v not in values)
    request = resolved.request.model_copy(update={"features": _in_order(must)})
    update: dict[str, Any] = {"request": request}
    if like:
        lean = resolved.lean or RankingLean()
        update["lean"] = lean.model_copy(update={"features_wanted": _in_order(like)})
    facts: dict[str, Any] = {}
    if missed:
        words = [w for ask in missed if (w := _words(ask)) is not None]
        if words:
            text = " ".join((resolved.semantic_text or "", *words)).strip()
            update["semantic_text"] = text
        facts["features_not_applied"] = [f"{a.name}: {a.value}" for a in missed]
        facts["features_this_kind_records"] = recorded(services.features, kinds)
    return resolved.model_copy(update=update), facts


def _in_order(found: dict[str, list[FeatureValue]]) -> tuple[FeatureValues, ...]:
    """By name, so the same features said in another order are the same search."""
    return tuple(
        FeatureValues(name=name, values=tuple(sorted(found[name], key=value_words)))
        for name in sorted(found)
    )


def _stored(
    features: ProductFeatures, kinds: Sequence[str], ask: FeatureAsk
) -> FeatureValues | None:
    """The one stored feature these words name among the kinds searched, with
    every stored spelling of the value - or None when they name none, or more
    than one."""
    every = [f for kind in kinds for f in features.of(kind)]
    asked = spelling_key(ask.name).split()
    exact = [f for f in every if spelling_key(f.name).split() == asked]
    # "headboard: tufted" names headboard_type when only that one has tufted.
    holding = [f for f in every if set(asked) <= set(spelling_key(f.name).split())]
    by_value = [f for f in every if f.type is FeatureType.ENUM]
    # "headboard type: wingback" where the store files it under headboard_style.
    sharing = [f for f in by_value if set(asked) & set(spelling_key(f.name).split())]
    for candidates in (exact, holding, sharing, by_value):
        matched: dict[str, list[FeatureValue]] = {}
        for feature in candidates:
            for value in feature.stored(ask.value):
                values = matched.setdefault(feature.name, [])
                if value not in values:
                    values.append(value)
        if len(matched) == 1:
            ((name, values),) = matched.items()
            return FeatureValues(name=name, values=tuple(values))
        if candidates is sharing:
            # Several names for one thing: the one people choose the kind by.
            chosen = {f.name for f in sharing if f.name in matched and f.is_filter}
            if len(chosen) == 1:
                (name,) = chosen
                return FeatureValues(name=name, values=tuple(matched[name]))
        if matched:
            return None
    return None


def _words(ask: FeatureAsk) -> str | None:
    """What was not applied, as ranking text; an absence has none."""
    said = spelling_key(ask.value)
    if said == NO:
        return None
    return ask.name if said == YES else f"{ask.value} {ask.name}"


def recorded(features: ProductFeatures, kinds: Sequence[str]) -> dict[str, list[str]]:
    """What the kinds record that a search may name, with its values."""
    found: dict[str, list[str]] = {}
    for feature in (f for kind in kinds for f in features.of(kind) if f.is_filter):
        values = found.setdefault(_label(feature.name), [])
        named = [YES, NO] if feature.type is FeatureType.BOOLEAN else list(feature.options)
        values.extend(v for v in named if v not in values)
    return {name: values[:MAX_VALUES_OFFERED] for name, values in list(found.items())[:12]}


# ── what the store has of a kind ────────────────────────────────────────────


def features_among(
    products: Iterable[tuple[FeatureValues, ...]], registry: Sequence[ProductFeature]
) -> tuple[FeatureValues, ...]:
    """What these products are listed with, of the features worth choosing by:
    the most listed feature first, each value the most stocked first."""
    choosing = {f.name for f in registry if f.is_filter}
    counts: dict[str, Counter[FeatureValue]] = {}
    for listed in products:
        for feature in listed:
            if feature.name in choosing:
                counts.setdefault(feature.name, Counter()).update(feature.values)
    return ordered_by_stock(counts)


def worth_asking(stocked: Sequence[FeatureValues]) -> dict[str, list[str]]:
    """The features whose answers would change what is shown: two or more
    values in stock, or a yes that some are listed with."""
    offered: dict[str, list[str]] = {}
    for feature in stocked:
        if any(isinstance(v, bool) for v in feature.values):
            if True in feature.values:
                offered[_label(feature.name)] = [YES]
        elif len(feature.values) >= 2:
            offered[_label(feature.name)] = [
                value_words(v) for v in feature.values[:MAX_VALUES_OFFERED]
            ]
        if len(offered) == MAX_OFFERED:
            break
    return offered


def shelf_features(shelf: SubcategoryShelf) -> dict[str, dict[str, list[str]]]:
    offered = worth_asking(shelf.features)
    return {"features": offered} if offered else {}


# ── what a card is listed with ──────────────────────────────────────────────


def asked_of(search: ActiveSearchState | None) -> tuple[str, ...]:
    """The features the search on record named, required or wanted."""
    if search is None:
        return ()
    wanted = search.lean.features_wanted if search.lean is not None else ()
    return tuple(dict.fromkeys(f.name for f in (*search.request.features, *wanted)))


def listed_features(
    product: ProductCandidate | GroundedProduct,
    registry: ProductFeatures,
    *,
    asked: Sequence[str] = (),
    all_of_them: bool = False,
) -> dict[str, str] | None:
    """What this product is listed with: the features people choose its kind by
    and those asked for - one asked for and not named is "not listed" - or
    every one, for one product's details. None while features are off."""
    if not registry:
        return None
    choosing = {f.name for f in registry.of(product.commerce.subcategory) if f.is_filter}
    found = {
        _label(f.name): ", ".join(value_words(v) for v in f.values)
        for f in product.listing.features
        if all_of_them or f.name in choosing or f.name in asked
    }
    for name in asked:
        found.setdefault(_label(name), NOT_LISTED)
    return found or None


def _label(name: str) -> str:
    return name.replace("_", " ")
