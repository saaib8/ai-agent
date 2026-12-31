"""A product called too expensive: the budgets Sara offers to ask with
(simulator scenario 13). Each is 10%, 20% or 30% below its price, rounded down,
and offered only when the store has a product like it at that price."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from app.agents.tools.cheaper_budget import cheaper_budgets
from app.agents.work import ToolStatus, TurnWork
from app.core.config import CHEAPER_BUDGET_STEPS, CustomerAgentSettings
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import (
    ActiveSearchState,
    AgentStateV1,
    ProductInteractionState,
)
from app.schemas.discovery import (
    DimensionConstraint,
    DimensionConstraintKind,
    PriceConstraint,
    ProductSearchRequest,
    SeatingCapacityConstraint,
)
from app.schemas.product import CommerceClassification, EligibleProduct
from app.schemas.query import ConstraintSemantics, ConstraintStrength, DimensionConstraintSemantics
from app.schemas.resolution import (
    ReferenceFailureReason,
    ReferenceUnresolved,
    ResolvedProductReference,
)
from app.taxonomy.dimensions import DimensionRole
from app.taxonomy.seating import load_seating_semantics
from pydantic import ValidationError

from tests.unit.agents.fakes import (
    TAXONOMY,
    FakeHydration,
    FakeReferences,
    _product,
    agent_services,
    real_loop,
    tool_context,
)

ON_SCREEN = (10, 11, 12)
THREE_SEAT_BEIGE_SOFAS = ProductSearchRequest(
    commerce_category="seating",
    commerce_subcategory="sofa",
    colors_any_of=("Beige",),
    seating_capacity=SeatingCapacityConstraint(min_capacity=3, max_capacity=3),
    price=PriceConstraint(currency="SAR", max_amount=Decimal(4000)),
    exclude_product_ids=(1, 2),
)


class _Pool:
    """The store's products like it, at these prices - none at all, with
    `exact_finds_none`, for a request that names a size or a strict look."""

    def __init__(self, *prices: int, exact_finds_none: bool = False) -> None:
        self.prices = prices
        self.exact_finds_none = exact_finds_none
        self.asked: list[ProductSearchRequest] = []

    async def eligible_pool(self, request: ProductSearchRequest, context: Any) -> Any:
        self.asked.append(request)
        if self.exact_finds_none and (request.dimensions or request.colors_any_of):
            return ()
        return tuple(
            EligibleProduct(product_id=100 + n, subcategory="sofa", price_amount=Decimal(price))
            for n, price in enumerate(self.prices)
        )


def _on_screen(
    turned_down: tuple[int, ...] = (),
    request: ProductSearchRequest = THREE_SEAT_BEIGE_SOFAS,
    one_per_kind: bool = False,
) -> AgentStateV1:
    semantics = ConstraintSemantics(
        dimensions=tuple(
            DimensionConstraintSemantics(role=d.role, strength=ConstraintStrength.APPROXIMATE)
            for d in request.dimensions
        )
    )
    return AgentStateV1(
        active_search=ActiveSearchState(
            request=request, semantics=semantics, revision=1, one_per_kind=one_per_kind
        ),
        product_interaction=ProductInteractionState(
            presented_product_ids=ON_SCREEN,
            presented_search_revision=1,
            turned_down_product_ids=turned_down,
        ),
    )


async def _budgets(
    pool: _Pool,
    *,
    state: AgentStateV1 | None = None,
    named: Any = None,
    available: tuple[int, ...] = ON_SCREEN,
    hydration: Any = None,
) -> Any:
    tool = real_loop()._registry.get("ask_cheaper_budget")
    assert tool is not None and tool.handler is not None
    assert tool.owners == frozenset({AgentPersona.SARA})
    work = TurnWork.starting(state if state is not None else _on_screen())
    work.working = AgentPersona.SARA
    services = agent_services(
        hydration=hydration or FakeHydration(available=available, price="3612"),
        references=FakeReferences(default=named or ResolvedProductReference(product_id=11)),
        discovery=pool,
        seating=load_seating_semantics(taxonomy=TAXONOMY),
    )
    args = tool.args.model_validate({"which": {"kind": "presented_ordinal", "position": 2}})
    return await tool.handler(args, tool_context(services), work)


def _amounts(outcome: Any) -> list[str]:
    return [budget["amount"] for budget in outcome.facts.get("budgets_to_offer", ())]


def test_budgets_are_ten_twenty_and_thirty_percent_below_rounded_down() -> None:
    steps = CHEAPER_BUDGET_STEPS
    # 3,612 less 10%, 20%, 30% is 3,250.8, 2,889.6 and 2,528.4.
    assert cheaper_budgets(Decimal(3612), steps) == (Decimal(3200), Decimal(2800), Decimal(2500))
    # Under 1,000 they round down to 50, under 200 to 10.
    assert cheaper_budgets(Decimal(450), steps) == (Decimal(400), Decimal(350), Decimal(300))
    assert cheaper_budgets(Decimal(150), steps) == (Decimal(130), Decimal(120), Decimal(100))


def test_the_steps_are_shares_in_order() -> None:
    with pytest.raises(ValidationError):
        CustomerAgentSettings(cheaper_budget_steps=(Decimal("0.3"), Decimal("0.1")))
    with pytest.raises(ValidationError):
        CustomerAgentSettings(cheaper_budget_steps=(Decimal("0.1"), Decimal(1)))


async def test_every_budget_with_a_product_like_it_is_offered() -> None:
    outcome = await _budgets(_Pool(2400, 3000, 3612))

    assert outcome.status is ToolStatus.OK
    assert _amounts(outcome) == ["3200", "2800", "2500"]
    assert {budget["currency"] for budget in outcome.facts["budgets_to_offer"]} == {"SAR"}
    assert outcome.payload is None  # nothing is searched or shown


async def test_a_budget_nothing_like_it_meets_is_left_out() -> None:
    outcome = await _budgets(_Pool(3000, 3612))

    assert _amounts(outcome) == ["3200"]


async def test_nothing_much_cheaper_says_the_closest_price() -> None:
    closest = await _budgets(_Pool(3500, 3612))
    none = await _budgets(_Pool(3612, 3900))

    assert "budgets_to_offer" not in closest.facts
    assert closest.facts["cheapest_like_it"] == {"amount": "3500", "currency": "SAR"}
    assert "budgets_to_offer" not in none.facts and "cheapest_like_it" not in none.facts
    assert none.facts["nothing_cheaper_like_it"] is True


async def test_what_they_asked_for_is_kept_and_their_price_limit_is_not() -> None:
    pool = _Pool(2400)

    await _budgets(pool, state=_on_screen(turned_down=(7,)))

    (asked,) = pool.asked
    assert asked.colors_any_of == ("Beige",)
    assert asked.seating_capacity == THREE_SEAT_BEIGE_SOFAS.seating_capacity
    assert asked.price is None
    # The pages seen are not left out; what they turned down and the product are.
    assert set(asked.exclude_product_ids) == {7, 11}
    assert "sectional-sofa" in asked.alongside_subcategories


async def test_a_product_on_no_list_is_priced_against_its_own_kind() -> None:
    pool = _Pool(2400)

    outcome = await _budgets(
        pool,
        state=AgentStateV1(),
        named=ResolvedProductReference(product_id=42),
        available=(42,),
    )

    (asked,) = pool.asked
    assert (asked.commerce_category, asked.commerce_subcategory) == ("seating", "sofa")
    assert asked.colors_any_of == () and asked.seating_capacity is None
    assert _amounts(outcome) == ["3200", "2800", "2500"]


async def test_refused_when_no_product_is_named() -> None:
    pool = _Pool(2400)

    outcome = await _budgets(
        pool, named=ReferenceUnresolved(reason=ReferenceFailureReason.NO_PRESENTED_RESULTS)
    )

    assert outcome.status is ToolStatus.REFUSED
    assert outcome.code == "reference_no_presented_results"
    assert pool.asked == []


async def test_a_screen_widened_past_their_size_and_colour_still_offers_budgets() -> None:
    # "Only green sofas around 220 cm": none is exactly that, so the cards on
    # screen are the closest - and a budget is still something to offer.
    around_220 = THREE_SEAT_BEIGE_SOFAS.model_copy(
        update={
            "dimensions": (
                DimensionConstraint(
                    role=DimensionRole.OVERALL_WIDTH,
                    kind=DimensionConstraintKind.TARGET,
                    target_cm=Decimal(220),
                ),
            )
        }
    )
    pool = _Pool(2400, 3000, exact_finds_none=True)

    outcome = await _budgets(pool, state=_on_screen(request=around_220))

    assert _amounts(outcome) == ["3200", "2800", "2500"]
    exact, loosened = pool.asked
    assert exact.dimensions and exact.colors_any_of == ("Beige",)
    assert loosened.dimensions == () and loosened.colors_any_of == ()
    assert loosened.seating_capacity == THREE_SEAT_BEIGE_SOFAS.seating_capacity
    # A search with a size shows no kinds beside it, so neither does its check.
    assert loosened.alongside_subcategories == ()


async def test_a_room_pieces_options_are_noras() -> None:
    from tests.unit.agents.test_room_engine import _room_options

    _, state = await _room_options()
    pool = _Pool(2400)
    option = state.product_interaction.presented_product_ids[0]

    outcome = await _budgets(
        pool,
        state=state,
        named=ResolvedProductReference(product_id=option),
        available=(option,),
    )

    assert outcome.status is ToolStatus.REFUSED
    assert outcome.code == "room_piece_options_on_screen"
    assert pool.asked == []


async def test_a_card_on_a_grid_of_kinds_is_priced_against_its_own_kind() -> None:
    rugs = ProductSearchRequest(commerce_category="decor", commerce_subcategory="carpet")
    pool = _Pool(2400)

    await _budgets(pool, state=_on_screen(request=rugs, one_per_kind=True))

    (asked,) = pool.asked
    assert (asked.commerce_category, asked.commerce_subcategory) == ("seating", "sofa")


async def test_the_family_comes_from_the_registry() -> None:
    class _MisFiled:
        async def hydrate_ids(self, product_ids: Any, context: Any) -> tuple[Any, ...]:
            return tuple(
                _product(p, price="3612").model_copy(
                    update={
                        "commerce": CommerceClassification(category="tables", subcategory="sofa")
                    }
                )
                for p in product_ids
            )

    pool = _Pool(2400)

    await _budgets(
        pool,
        state=AgentStateV1(),
        named=ResolvedProductReference(product_id=42),
        hydration=_MisFiled(),
    )

    (asked,) = pool.asked
    assert (asked.commerce_category, asked.commerce_subcategory) == ("seating", "sofa")
