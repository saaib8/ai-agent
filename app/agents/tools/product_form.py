"""Sara's product form: a kind's questions asked together.

When a shopper names a kind and two or more questions are still open, Sara
shows one small form instead of asking one question a reply - every one
questions, the budget among them while it is unknown. She chooses which
questions the kind needs; code builds them from what this store stocks of it,
and leaves off any it cannot fill (docs/product-form-plan.md).
"""

from __future__ import annotations

from typing import Any, Literal, cast

from pydantic import Field, create_model

from app.agents.context import ToolContext
from app.agents.payloads import ProductFormShown
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shopping import LearnedKind, ask_about_args, learn_kind
from app.agents.work import ToolStatus, TurnWork
from app.core.exceptions import IntegrationUnavailableError
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.language import ReplyLanguage
from app.schemas.product_form import CHOSEN_QUESTIONS, ProductFormQuestionKind
from app.services.agent_state import record_product_form
from app.services.card_labels import card_labels
from app.services.product_display import ProductDisplayWords
from app.services.product_form import (
    FormBuilt,
    FormStock,
    build_product_form,
    stocked_shapes,
)

SARA = frozenset({AgentPersona.SARA})

FORM_ANSWERED = "product_form_answers"
"""The button the form's one button sends (`TapEvent.button`)."""


def _args(schemas: ToolSchemas) -> type[ToolArgs]:
    base = ask_about_args(schemas.interpretation, schemas.attributes, schemas.features)
    question = Literal[CHOSEN_QUESTIONS]  # type: ignore[valid-type]
    return cast(
        type[ToolArgs],
        create_model(
            "AskProductFormArgs",
            __base__=base,
            questions=(
                list[question],
                Field(
                    min_length=1,
                    max_length=len(CHOSEN_QUESTIONS),
                    description=(
                        "Every question still open that matters for this kind, most "
                        "important first. The budget is added by code while unknown. "
                        '"shape" is a sofa\'s type alone - straight, sectional, single '
                        "seater or chaise lounge - never when they already said which."
                    ),
                ),
            ),
        ),
    )


def ask_product_form_tool(schemas: ToolSchemas) -> ZoryTool[Any]:
    async def ask(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        learned = await learn_kind(
            args.search, schemas, context, work, earlier_budget=args.earlier_budget
        )
        if learned is None:
            return ToolOutcome(status=ToolStatus.INVALID, code="figure_unreadable")
        has = learned.facts.get("this_store_has")
        if not isinstance(has, dict) or learned.facts.get("nothing_meets_what_they_chose"):
            # The kind is not settled, not stocked, or nothing meets what they
            # chose: Sara asks which kind, or searches, as ask_about says.
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="no_form_for_this_kind",
                facts=learned.facts,
                state=learned.state,
            )
        try:
            overview = await services.capabilities.overview(context.retailer)
        except IntegrationUnavailableError:
            return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
        shelf = next(
            (s for s in overview.shelves if s.commerce_subcategory == learned.subcategory), None
        )
        # The type question offers the stocked kinds that compare with this one
        # (a corner sofa beside a sofa), never the whole family (stools, desks).
        groups = services.compare_groups
        family = sorted(
            (
                s
                for s in overview.shelves
                if s.commerce_category == learned.category
                and s.commerce_subcategory
                and groups is not None
                and groups.comparable(learned.subcategory, s.commerce_subcategory)
            ),
            key=lambda s: -s.active_count,
        )
        # A search for it shows these beside it: their prices are in the budget
        # box, and - while nothing is decided - their seats among the choices.
        shown_with = services.seating.shown_with(learned.subcategory) if services.seating else ()
        beside_shelves = tuple(s for s in overview.shelves if s.commerce_subcategory in shown_with)
        beside = has.get("shown_beside_it") or []
        seats = list(has.get("seat_counts") or ())
        if not has.get("for_what_they_chose"):
            seats += [c for s in beside_shelves if s.seating for c in s.seating.counts]
        seating = services.seating
        shapes = stocked_shapes(
            seating.shapes(learned.subcategory) if seating is not None else (),
            {s.commerce_subcategory for s in overview.shelves},
        )
        if learned.request is not None and learned.request.seating_capacity is not None:
            # "A 3-seater" rules out a single seater and a chaise lounge.
            shapes = tuple(
                (shape, kind)
                for shape, kind in shapes
                if seating is not None and seating.seats_several(kind)
            )
        stock = FormStock(
            category=learned.category or "",
            subcategory=learned.subcategory,
            colours=_values(has, beside, "colours"),
            styles=_values(has, beside, "styles"),
            materials=_values(has, beside, "materials"),
            seat_counts=tuple(dict.fromkeys(seats)),
            kinds=tuple(s.commerce_subcategory for s in family if s.commerce_subcategory),
            shelf=shelf,
            beside=beside_shelves,
            prices=learned.prices,
            flat=services.dimensions.is_flat(learned.subcategory),
            currency=overview.currency,
            shapes=shapes,
            shapes_without_seats=tuple(
                shape
                for shape, kind in shapes
                if seating is not None and not seating.seats_several(kind)
            ),
        )
        state = learned.state or work.staged
        previous = state.product_form
        language = context.language or ReplyLanguage.EN
        chosen: list[ProductFormQuestionKind] = list(dict.fromkeys(args.questions))
        built = build_product_form(
            number=(previous.number + 1) if previous is not None else 1,
            chosen=chosen,
            budget_known=_budget_known(learned, state, earlier_budget=args.earlier_budget),
            stock=stock,
            labels=card_labels(language),
            words=services.display or ProductDisplayWords(services.taxonomy, services.attributes),
            language=language,
            max_options=services.product_form.max_options,
        )
        if not isinstance(built, FormBuilt):
            # The budget alone is never asked in chat: it is no opener.
            left = [q for q in built.left if q != "budget"]
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="too_few_questions",
                facts={
                    **learned.facts,
                    "still_open": left,
                    "store_cannot_ask": list(built.dropped),
                    "next": "ask the one still open in chat with chips from this_store_has"
                    if left
                    else "nothing to ask: search and show now",
                },
                state=learned.state,
            )
        later = [q for q in chosen if q not in built.record.asked]
        return ToolOutcome(
            facts={
                **learned.facts,
                "form_asks": list(built.record.asked),
                **({"ask_later": later} if later else {}),
                "next": "reply softly: you are here to help them find the right one, ask if "
                "they mind a few quick questions, and say their answers help you narrow the "
                "search - none of the form's questions in your words, the form asks them. "
                "Wait for their answers.",
            },
            state=record_product_form(state, built.record),
            payload=ProductFormShown(form=built.form),
        )

    return ZoryTool(
        name="ask_product_form",
        description=(
            "Ask a kind's open questions together, as one form beneath your reply, when two or "
            "more are open: the budget (added while unknown) and the ones that matter most for "
            "this kind - its type, colours, styles, materials, seats or size. Options come "
            "from what this store stocks of it. Call it instead of ask_about, not after it: it "
            "tells you what the store carries too, and when it shows no form, what is still "
            "open to ask in chat."
        ),
        args=_args(schemas),
        owners=SARA,
        handler=ask,
    )


def _budget_known(learned: LearnedKind, state: AgentStateV1, *, earlier_budget: bool) -> bool:
    """Whether they already gave a budget for this kind: in this search, or on
    the search still on record for it or a kind shown beside it - unless they
    just dropped it (`earlier_budget` false)."""
    if learned.request is not None and learned.request.price is not None:
        return True
    if not earlier_budget:
        return False
    search = state.active_search
    if search is None or search.request.price is None or state.room_swap is not None:
        return False
    request = search.request
    kinds = {request.commerce_subcategory, *request.alongside_subcategories}
    # Only a budget the shopper gave: a limit Nora or Salman searched with is
    # often the room's budget left, never saved as theirs, so never "known".
    theirs = state.customer_preferences.measurements_for(request.commerce_subcategory or "")
    return learned.subcategory in kinds and theirs is not None and theirs.price == request.price


def _values(has: dict[str, Any], beside: list[Any], key: str) -> tuple[str, ...]:
    """The kind's own values first, then those of the kinds a search shows
    beside it (a sofa search shows sets and corner sofas)."""
    own = list(has.get(key) or ())
    for entry in beside:
        if isinstance(entry, dict):
            own += list(entry.get(key) or ())
    return tuple(dict.fromkeys(own))
