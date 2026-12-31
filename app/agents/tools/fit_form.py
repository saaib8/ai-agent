"""Nora's fit form: what a fit check needs, asked together.

When a customer asks whether a product fits and their room's size is not on
record, Nora shows one small form - which room it is for, the room's length
and width, and a box for anything else about the room - with Check fit and
Skip for now (docs/fit-form-plan.md). She decides when; code decides what is on
it and leaves off what is known. Measuring stays `measure_fit`'s.
"""

from __future__ import annotations

from pydantic import Field

from app.agents.context import ToolContext
from app.agents.payloads import FitFormShown
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.shopping import focused, hydrated, resolve_product
from app.agents.views import rooms_store_can_design
from app.agents.work import ToolStatus, TurnWork
from app.core.exceptions import IntegrationUnavailableError
from app.schemas.agent_persona import AgentPersona
from app.schemas.language import ReplyLanguage
from app.schemas.product_reference import ProductReferenceSelector
from app.services.agent_state import record_fit_form
from app.services.card_labels import card_labels
from app.services.fit import knows_room_size
from app.services.fit_form import build_fit_form
from app.services.product_display import ProductDisplayWords
from app.services.product_size import measurement
from app.services.room_cart import room_words
from app.taxonomy.dimensions import FloorSide

NORA = frozenset({AgentPersona.NORA})

FIT_FORM_ANSWERED = "fit_form_answers"
"""The button Check fit sends (`TapEvent.button`)."""
FIT_CHECK_SKIPPED = "fit_check_skipped"
"""The button Skip for now sends."""


class AskFitFormArgs(ToolArgs):
    about: ProductReferenceSelector = Field(description="The product whose fit they asked about.")


def ask_fit_form_tool() -> ZoryTool[AskFitFormArgs]:
    async def ask(args: AskFitFormArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        product_id = await resolve_product(services, args.about, work, context)
        if isinstance(product_id, ToolOutcome):
            return product_id
        found = await hydrated(services, (product_id,), context)
        if found is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
        if not found:
            return ToolOutcome(status=ToolStatus.REFUSED, code="product_not_found")
        product = found[0]
        if measurement(product.dimensions, FloorSide.LONGER) is None:
            # Nothing to measure: a room's size would check nothing.
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="no_listed_size",
                facts={"next": "say its size is not listed, so its fit cannot be checked"},
            )
        state = work.staged
        room = state.room_project
        if room is not None and knows_room_size(room.geometry):
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="room_size_known",
                facts={"next": "measure_fit about it now - the room's size is on record"},
            )
        try:
            overview = await services.capabilities.overview(context.retailer)
        except IntegrationUnavailableError:
            overview = None
        rooms = services.room_pieces
        known = (
            room_words(room)
            if room is not None and (room.room_kind or room.room_type)
            else (rooms.one_room(product.commerce.subcategory) if rooms is not None else None)
        )
        language = context.language or ReplyLanguage.EN
        words = services.display or ProductDisplayWords(services.taxonomy, services.attributes)
        previous = state.fit_form
        form, record = build_fit_form(
            number=(previous.number + 1) if previous is not None else 1,
            product_id=product_id,
            product_name=words.product(product, language).name,
            labels=card_labels(language),
            language=language,
            rooms=rooms_store_can_design(services, overview)[0],
            room_known=known,
        )
        return ToolOutcome(
            facts={
                "form_shows": ["room", "size", "note"] if form.room_choices else ["size", "note"],
                "next": "reply with one short line and no question of your own; the form "
                "asks them. Wait for their answers.",
            },
            # The product the form checks is the one being discussed: "it" in
            # Nora's measuring once the answers come.
            state=record_fit_form(
                focused(state, product_id)
                if state.product_interaction.knows(product_id)
                else state,
                record,
            ),
            payload=FitFormShown(form=form),
        )

    return ZoryTool(
        name="ask_fit_form",
        description=(
            "Show the fit form when they ask whether a product fits and the room's size is "
            "not on record: which room it is for (only while unknown), its length and width, "
            "and a note - with Check fit and Skip for now. Never ask the room's size in chat "
            "for a fit check."
        ),
        args=AskFitFormArgs,
        owners=NORA,
        handler=ask,
    )
