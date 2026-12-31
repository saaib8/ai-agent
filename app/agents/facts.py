"""Products and results as an agent reads them: verified, id-free, short.

The model sees only what a card shows - name, kind, colour, styles, seats,
price, size, weight - numbered as the customer sees it. Nothing here names a product
id, a URL or the store; the screen is built from the same records by code.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from app.schemas.agent_brief import BriefProduct, CartBrief, CartLine, MoneyTotal
from app.schemas.agent_state import ActiveSearchState, AgentStateV1
from app.schemas.design import InteriorDesignResult, NextSize
from app.schemas.discovery import size_words
from app.schemas.grounding import GroundedProduct, SearchExecutionGrounding
from app.schemas.product import ProductCandidate
from app.taxonomy.attributes import AttributeFamily
from app.taxonomy.words import customer_words


def in_their_cart(state: AgentStateV1 | None) -> dict[int, int]:
    """How many of each product their cart holds - so every product an agent
    reads says it is in their cart, and none is offered to be added again
    (2026-12-30)."""
    if state is None:
        return {}
    interaction = state.product_interaction
    return {pid: interaction.quantity_of(pid) for pid in interaction.selected_product_ids}


def place_on_list(state: AgentStateV1 | None, product_id: int) -> int | None:
    """A product's place on the list on screen, None when it is not one of its
    cards - a cart pick, a liked product, one from an earlier list. Without a
    place a chip names it as "this one", never a place that is another card's."""
    if state is None:
        return None
    presented = state.product_interaction.presented_product_ids
    return presented.index(product_id) + 1 if product_id in presented else None


def brief_product(
    product: GroundedProduct | ProductCandidate,
    card: int | None,
    *,
    arabic: bool = False,
    in_cart: int | None = None,
    features: dict[str, str] | None = None,
) -> BriefProduct:
    """One product, as its card shows it - with its Arabic name for a reply in
    Arabic, and how many their cart holds when it holds it."""
    return BriefProduct(
        card=card,
        in_cart=in_cart,
        name=product.name_english,
        name_ar=(product.name_arabic or None) if arabic else None,
        kind=product.commerce.subcategory or product.commerce.category,
        price=plain(product.price_amount),
        currency=product.price_unit,
        colour=product.main_color or None,
        styles=tuple(product.styles) or None,
        seats=product.commerce.seating_capacity or None,
        size_cm=_size(product) or None,
        main_material=product.listing.material,
        weight_kg=plain(product.listing.weight_kg) if product.listing.weight_kg else None,
        was_price=plain(product.discount.old_price) if product.discount else None,
        saving=plain(product.discount.saving) if product.discount else None,
        percent_off=product.discount.percent if product.discount else None,
        features=features,
    )


def product_facts(
    product: GroundedProduct | ProductCandidate,
    card: int | None,
    features: dict[str, str] | None = None,
    *,
    in_cart: int | None,
) -> dict[str, Any]:
    """One product, as a tool reports it. `in_cart` is how many their cart
    holds (`in_their_cart`), asked of every caller so none forgets it."""
    return brief_product(product, card, in_cart=in_cart, features=features).model_dump(
        mode="json", exclude_none=True
    )


def _size(product: GroundedProduct | ProductCandidate) -> dict[str, str]:
    """The piece's floor sides and height. Merchants put a floor measurement in
    either column, so a side is the longer or the shorter of the two - never a
    column's name, which says nothing of what a customer calls its width
    (CLAUDE.md 15.1)."""
    d = product.dimensions
    floor = sorted(v for v in (d.length_cm, d.width_cm) if v is not None)
    sides: dict[str, Decimal | None] = {}
    if len(floor) == 2:
        sides = {"longer_side": floor[1], "shorter_side": floor[0]}
    elif floor:
        sides = {"one_floor_side": floor[0]}
    sides["height"] = d.height_cm
    return {k: plain(v) for k, v in sides.items() if v is not None}


def listed_size(product: GroundedProduct | ProductCandidate) -> dict[str, str]:
    """The piece's listed floor sides and height, as the agents read sizes."""
    return _size(product)


def plain(value: Decimal) -> str:
    """A figure as a person writes it: 220, 92.5 - never 2.2E+2."""
    return format(value.normalize(), "f")


def cart_brief(
    products: Sequence[ProductCandidate],
    state: AgentStateV1,
    rooms: Mapping[int, str] | None = None,
    *,
    arabic: bool = False,
) -> CartBrief:
    """The cart's lines and totals, summed here - one total per currency,
    never converted - so a total said to the customer is a total code made.
    `rooms` names the room each product was bought for, where it was."""
    interaction = state.product_interaction
    by_id = {p.product_id: p for p in products}
    lines: list[CartLine] = []
    totals: dict[str, Decimal] = {}
    for pick, product_id in enumerate(interaction.selected_product_ids, start=1):
        product = by_id.get(product_id)
        if product is None:
            continue
        quantity = interaction.quantity_of(product_id)
        line_total = product.price_amount * quantity
        totals[product.price_unit] = totals.get(product.price_unit, Decimal(0)) + line_total
        lines.append(
            CartLine(
                **brief_product(product, None, arabic=arabic).model_dump(exclude={"card"}),
                pick=pick,
                quantity=quantity,
                line_total=plain(line_total),
                line_saving=(
                    plain(product.discount.saving * quantity) if product.discount else None
                ),
                room=(rooms or {}).get(product_id),
            )
        )
    return CartBrief(
        lines=tuple(lines),
        items=sum(line.quantity for line in lines),
        not_priced=(len(interaction.selected_product_ids) - len(lines)) or None,
        totals=tuple(MoneyTotal(currency=c, amount=plain(a)) for c, a in totals.items()),
    )


def cart_facts(products: Sequence[ProductCandidate], state: AgentStateV1) -> dict[str, Any]:
    """The cart as a tool reports it."""
    return cart_brief(products, state).model_dump(mode="json", exclude_none=True)


def search_facts(
    grounding: SearchExecutionGrounding,
    state: AgentStateV1,
    features_of: Callable[[GroundedProduct], dict[str, str] | None] = lambda _: None,
) -> dict[str, Any]:
    """What a search found, and how far it had to widen to find it. `state` is
    the one the search committed: its cards are the grounding's, place for
    place, so each card in their cart says so."""
    held = in_their_cart(state)
    by_card = {
        n: held[pid]
        for n, pid in enumerate(state.product_interaction.presented_product_ids, start=1)
        if pid in held
    }
    facts: dict[str, Any] = {
        "shown": len(grounding.products),
        "matching_in_store": grounding.eligible_count,
        "exact_matches": grounding.exact_candidate_count,
        # Whether "show me more" would find anything not yet seen: false means
        # these are all of them - said so, never padded with what was not asked.
        "more_after_this_page": grounding.eligible_count > len(grounding.products),
        "products": [
            product_facts(
                p,
                p.presented_ordinal,
                features_of(p),
                in_cart=by_card.get(p.presented_ordinal) if p.presented_ordinal else None,
            )
            for p in grounding.products
        ],
    }
    if grounding.was_relaxed:
        facts["widened"] = [
            {
                "what": str(r.field) if r.role is None else f"{r.field}:{r.role}",
                "asked": r.original_value,
                "searched": r.applied_value,
            }
            for r in grounding.relaxations
        ]
    if grounding.set_aside:
        facts["if_set_aside"] = [
            {
                "requirement": str(o.field) if o.role is None else f"{o.field}:{o.role}",
                "would_find": o.eligible_count,
                **({"from_price": o.nearest_price} if o.nearest_price is not None else {}),
            }
            for o in grounding.set_aside
        ]
    if grounding.dropped_constraints:
        facts["sizes_not_applied"] = [str(c) for c in grounding.dropped_constraints]
    if grounding.earlier_sizes_applied:
        facts["earlier_sizes_applied"] = True
    return facts


def design_notes(result: InteriorDesignResult) -> dict[str, Any]:
    """Where the designer would put each piece, and the size the next pieces
    should be - her judgement, for any agent to act on: a size orders a search
    (`size_near`), it never filters."""
    notes: dict[str, Any] = {}
    if result.placements:
        notes["placements"] = [
            p.model_dump(mode="json", exclude_none=True) for p in result.placements
        ]
    if result.next_sizes:
        notes["next_sizes"] = next_size_facts(result.next_sizes)
    return notes


def next_size_facts(sizes: Sequence[NextSize]) -> list[dict[str, Any]]:
    """The designer's sizes for the next pieces, as every agent reads them."""
    return [
        {
            "kind": customer_words(n.commerce_subcategory or n.commerce_category),
            **{
                k: v
                for k, v in n.model_dump(mode="json", exclude_none=True).items()
                if k.endswith("_cm")
            },
            "longer_side_near_cm": n.longer_target_cm(),
            "reason": n.reason,
        }
        for n in sizes
    ]


def searched_for(search: ActiveSearchState | None) -> dict[str, Any]:
    """What the search that ran asked the catalog for - the taste and sizes
    code added included - so an agent sees a colour, a style or a size it
    meant to send and did not, and searches again before showing anything
    (CLAUDE.md 17.1, check before showing)."""
    if search is None:
        return {}
    request = search.request
    wanted = [p for p in search.semantic_preferences if p.canonical_value]
    asked: dict[str, Any] = {
        "kind": customer_words(request.commerce_subcategory or request.commerce_category),
        "colours_required": list(request.colors_any_of),
        "styles_required": list(request.styles_all_of),
        "colours_wanted": [p.canonical_value for p in wanted if p.family is AttributeFamily.COLOR],
        "styles_wanted": [p.canonical_value for p in wanted if p.family is AttributeFamily.STYLE],
        "materials_wanted": [
            p.canonical_value for p in wanted if p.family is AttributeFamily.MATERIAL
        ],
    }
    asked["features_required"] = [f.said() for f in request.features]
    asked["features_wanted"] = [
        f.said() for f in (search.lean.features_wanted if search.lean is not None else ())
    ]
    if request.price is not None:
        asked["price"] = request.price.model_dump(mode="json", exclude_none=True)
    if request.seating_capacity is not None:
        asked["seats"] = request.seating_capacity.model_dump(mode="json", exclude_none=True)
    if request.weight is not None:
        asked["weight"] = request.weight.model_dump(mode="json", exclude_none=True)
    if request.on_discount:
        asked["on_discount"] = True
    if request.rating_at_least is not None:
        asked["rating_at_least"] = request.rating_at_least
    if request.dimensions or request.planar_dimensions is not None:
        asked["sizes"] = size_words(request)
    if search.semantic_intent:
        asked["words"] = search.semantic_intent
    return {key: value for key, value in asked.items() if value not in ([], None)}
