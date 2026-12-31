"""A product called too expensive: the budgets to ask with (simulator scenario 13).

When the customer says a product costs too much and names no figure, Sara asks
what budget they would like to stay under, with chips (CLAUDE.md 10.2). This
tool gives her the budgets: steps below the product's price
(`customer_agent.cheaper_budget_steps`, 10%, 20% and 30%), rounded down, each
only when the store has a product like it at that price or less - the search on
screen with its price limit set aside, or the product's own kind. Sizes and a
strict colour or style are set aside too when nothing meets them exactly: the
cards on screen were then the closest, and so is the search the budget runs
(CLAUDE.md 13.5), its price limit never widened. A room piece's options are
Nora's. Nothing is searched or shown.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.agents.context import ToolContext
from app.agents.decided_stock import decided_pool, with_kinds_beside
from app.agents.operations.rooms import open_room_options
from app.agents.tools.base import ToolOutcome, ZoryTool
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shopping import UNAVAILABLE, ProductRef, hydrated, resolve_product
from app.agents.work import ToolStatus, TurnWork
from app.core.exceptions import InvalidRequestError, TaxonomyValidationError
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.discovery import ProductSearchRequest
from app.schemas.product import EligibleProduct, ProductCandidate

SARA = frozenset({AgentPersona.SARA})


def cheaper_budgets(price: Decimal, steps: tuple[Decimal, ...]) -> tuple[Decimal, ...]:
    """The budgets below a price: each step off it, rounded down to a round
    figure (to 100 from 1,000, to 50 from 200, else to 10), each once."""
    budgets = dict.fromkeys(_rounded_down(price * (1 - step)) for step in steps)
    return tuple(budget for budget in budgets if 0 < budget < price)


def _rounded_down(amount: Decimal) -> Decimal:
    unit = Decimal(100) if amount >= 1000 else Decimal(50) if amount >= 200 else Decimal(10)
    return (amount // unit) * unit


def ask_cheaper_budget_tool(schemas: ToolSchemas) -> ZoryTool[ProductRef]:
    async def ask_cheaper_budget(
        args: ProductRef, context: ToolContext, work: TurnWork
    ) -> ToolOutcome:
        services = context.services
        product_id = await resolve_product(services, args.which, work, context)
        if isinstance(product_id, ToolOutcome):
            return product_id
        if open_room_options(work.staged) is not None and (
            product_id in work.staged.product_interaction.presented_product_ids
        ):
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="room_piece_options_on_screen",
                facts={"hand_back": "nora (needs_design): she finds cheaper options for the piece"},
            )
        products = await hydrated(services, (product_id,), context)
        if not products:
            return UNAVAILABLE
        (product,) = products
        steps = services.cheaper_budget_steps
        cheaper: list[Any] = []
        budgets: list[Any] = []
        for request in _like_it(services, work.staged, product):
            pool = await _pool(services, request, context)
            cheaper = sorted(p.price_amount for p in pool if p.price_amount < product.price_amount)
            lowest = cheaper[0] if cheaper else None
            budgets = [
                b for b in cheaper_budgets(product.price_amount, steps) if lowest and lowest <= b
            ]
            if budgets:
                break
        currency = product.price_unit
        budgets = [{"amount": str(budget), "currency": currency} for budget in budgets]
        facts: dict[str, Any] = {
            "its_price": {"amount": str(product.price_amount), "currency": currency}
        }
        if budgets:
            facts["budgets_to_offer"] = budgets
        elif cheaper:
            facts["cheapest_like_it"] = {"amount": str(cheaper[0]), "currency": currency}
        else:
            facts["nothing_cheaper_like_it"] = True
        return ToolOutcome(facts=facts)

    return ZoryTool(
        name="ask_cheaper_budget",
        description=(
            "They said a product costs too much and named no figure: the budgets to ask "
            "with (budgets_to_offer, each below its price with something like it at that price or "
            "less - what they asked for kept, its price limit set aside). When none is "
            "offered: cheapest_like_it, the closest lower price, or nothing_cheaper_like_it. "
            "Nothing is searched or shown."
        ),
        args=ProductRef,
        owners=SARA,
        handler=ask_cheaper_budget,
    )


async def _pool(
    services: Any, request: ProductSearchRequest, context: ToolContext
) -> tuple[EligibleProduct, ...]:
    try:
        return await decided_pool(services, request, context.retailer)
    except (InvalidRequestError, TaxonomyValidationError):
        return ()


def _like_it(
    services: Any, state: AgentStateV1, product: ProductCandidate
) -> tuple[ProductSearchRequest, ...]:
    """What a product like it is, closest first: the search on screen when it is
    on it (never a grid of kinds, which is no one search), else its own kind -
    with no price limit and none of the pages already seen left out, only what
    they turned down and the product itself; then, when that names a size or a
    strict look, the same with those set aside. None for a product filed under
    no family."""
    search = state.active_search
    shown = state.product_interaction.presented_product_ids
    if search is not None and not search.one_per_kind and product.product_id in shown:
        request = search.request
    else:
        kind = product.commerce.subcategory
        family = (services.taxonomy.category_of(kind) if kind else None) or (
            product.commerce.category
        )
        if family is None:
            return ()
        request = ProductSearchRequest(commerce_category=family, commerce_subcategory=kind)
    left_out = (*state.product_interaction.turned_down_product_ids, product.product_id)
    request = with_kinds_beside(
        services,
        request.model_copy(
            update={"price": None, "exclude_product_ids": tuple(dict.fromkeys(left_out))}
        ),
    )
    loosened = request.model_copy(
        update={
            "dimensions": (),
            "planar_dimensions": None,
            "colors_any_of": (),
            "styles_all_of": (),
        }
    )
    return (request,) if loosened == request else (request, loosened)
