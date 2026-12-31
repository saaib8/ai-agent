"""Show different options: what could change about the list on screen.

Under a chat search, once every card is showing, the shopper may tap "Show
different options". Sara asks what they would like to change, with chips she
chooses from the chat; this tool gives her what the store has for the kind
that the list does not - its other colours, styles, materials and the kinds
that compare with it, a sofa's shapes - and the list's cheapest price, which
the Budget question says (docs/follow-up-questions-plan.md). Nothing is
searched or shown.
"""

from __future__ import annotations

from typing import Any

from app.agents.context import ToolContext
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shelf import kind_on_shelf
from app.agents.work import ToolStatus, TurnWork
from app.core.exceptions import IntegrationUnavailableError, InvalidRequestError
from app.schemas.agent_persona import AgentPersona
from app.schemas.language import ReplyLanguage
from app.schemas.product import ProductCandidate
from app.services.card_labels import card_labels
from app.services.product_display import ProductDisplayWords
from app.services.product_form import shape_names, stocked_shapes
from app.taxonomy.attributes import AttributeFamily
from app.taxonomy.words import customer_words

SARA = frozenset({AgentPersona.SARA})


class _NoArgs(ToolArgs):
    pass


def what_could_change_tool(schemas: ToolSchemas) -> ZoryTool[_NoArgs]:
    async def what_could_change(args: _NoArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        state = work.staged
        search = state.active_search
        shown = state.product_interaction.presented_product_ids
        if search is None or not shown:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_search_on_screen")
        request = search.request
        try:
            products = await services.hydration.hydrate_ids(shown, context.retailer)
        except (IntegrationUnavailableError, InvalidRequestError):
            return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
        listed = _on_the_list(services, products)
        shelf = await kind_on_shelf(
            services, context.retailer, request.commerce_category, request.commerce_subcategory
        )
        try:
            overview = await services.capabilities.overview(context.retailer)
        except IntegrationUnavailableError:
            overview = None
        facts: dict[str, Any] = {
            "kind": customer_words(request.commerce_subcategory or request.commerce_category),
            "on_this_list": listed,
            **shelf,
            **_kinds_that_compare(services, overview, request.commerce_subcategory),
            **_shapes(
                services,
                overview,
                request.commerce_subcategory,
                {p.commerce.subcategory for p in products if p.commerce.subcategory},
                context.language,
            ),
        }
        has = shelf.get("this_store_has")
        if isinstance(has, dict):
            other = {
                key: [v for v in has.get(key) or () if v not in listed.get(key, ())]
                for key in ("colours", "styles", "materials")
            }
            other = {key: values for key, values in other.items() if values}
            if other:
                facts["not_on_this_list"] = other
        priced = [p.price_amount for p in products]
        if priced:
            facts["cheapest_on_this_list"] = {
                "amount": str(min(priced)),
                "currency": products[0].price_unit,
            }
        return ToolOutcome(facts=facts)

    return ZoryTool(
        name="what_could_change",
        description=(
            "They asked for something different from the list on screen: what this store "
            "has of the kind that the list does not (not_on_this_list: colours, styles, main "
            "materials; compares_with: other kinds; shapes: a sofa's types, when the store "
            "has two or more), what the list itself holds, and its cheapest price - the "
            "Budget question says it. Ask what they would like to change, with the chips "
            "your instructions name, offered from these. Nothing is searched or shown."
        ),
        args=_NoArgs,
        owners=SARA,
        handler=what_could_change,
    )


def _on_the_list(services: Any, products: tuple[ProductCandidate, ...]) -> dict[str, list[str]]:
    attributes = services.attributes
    colours = dict.fromkeys(
        attributes.canonical(AttributeFamily.COLOR, p.main_color) or p.main_color
        for p in products
        if p.main_color
    )
    styles = dict.fromkeys(
        attributes.canonical(AttributeFamily.STYLE, s) or s for p in products for s in p.styles
    )
    materials = dict.fromkeys(p.listing.material for p in products if p.listing.material)
    kinds = dict.fromkeys(
        customer_words(p.commerce.subcategory) for p in products if p.commerce.subcategory
    )
    listed = {
        "colours": list(colours),
        "styles": list(styles),
        "materials": list(materials),
        "kinds": list(kinds),
    }
    return {key: values for key, values in listed.items() if values}


def _kinds_that_compare(services: Any, overview: Any, subcategory: str | None) -> dict[str, Any]:
    """The stocked kinds that compare with this one (a corner sofa beside a
    sofa), most stocked first - another kind is a change too."""
    groups = services.compare_groups
    if subcategory is None or groups is None or overview is None:
        return {}
    kinds = sorted(
        (
            s
            for s in overview.shelves
            if s.commerce_subcategory
            and s.commerce_subcategory != subcategory
            and groups.comparable(subcategory, s.commerce_subcategory)
        ),
        key=lambda s: -s.active_count,
    )
    named = [customer_words(s.commerce_subcategory) for s in kinds[:6] if s.commerce_subcategory]
    return {"compares_with": named} if named else {}


def _shapes(
    services: Any,
    overview: Any,
    subcategory: str | None,
    listed: set[str],
    language: ReplyLanguage | None,
) -> dict[str, Any]:
    """The sofa types the Type chip changes to, in the customer's words
    (Straight sofa, Sectional sofa, ...), when the store stocks two or more:
    the others when the cards on screen are all one type, else every one, since
    a list mixing types narrows to any of them."""
    shapes = services.seating.shapes_with(subcategory) if services.seating else ()
    if not shapes or overview is None:
        return {}
    shapes = stocked_shapes(shapes, {s.commerce_subcategory for s in overview.shelves})
    if len(shapes) < 2:
        return {}
    on_screen = [kind for _, kind in shapes if kind in listed]
    if len(on_screen) == 1:
        shapes = tuple((shape, kind) for shape, kind in shapes if kind not in on_screen)
    language = language or ReplyLanguage.EN
    words = services.display or ProductDisplayWords(services.taxonomy, services.attributes)
    names = shape_names(shapes, card_labels(language), words, language)
    return {"shapes": list(names.values())}
