"""Nora's room form: every question a room needs, asked together.

When she starts a room, Nora shows one small form - the budget, the room's
size, how many usually sit there and what it is for where the room asks them,
its colours and style, and a box for anything else - instead of asking them
one reply at a time, and nothing after it. She decides when; code decides what
is on it, from fixed settings, the reviewed room data and what this store
stocks, and leaves off what is already known (docs/room-one-form-plan.md).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

from pydantic import Field, create_model

from app.agents.context import ToolContext
from app.agents.payloads import RoomFormShown
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool, one_of
from app.agents.tools.schemas import ToolSchemas
from app.agents.work import ToolStatus, TurnWork
from app.core.exceptions import IntegrationUnavailableError
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1, RoomProjectState
from app.schemas.agent_updates import AgentStateUpdate, RoomProjectUpdate
from app.schemas.language import ReplyLanguage
from app.schemas.query import SemanticPreference
from app.services.agent_state import apply_update, record_room_form
from app.services.card_labels import card_labels
from app.services.fit import knows_room_size
from app.services.product_display import ProductDisplayWords
from app.services.room_cart import picks_for_design
from app.services.room_form import NOTHING_MORE, FormKnown, build_room_form
from app.taxonomy.attributes import AttributeFamily
from app.taxonomy.rooms import room_words_key

NORA = frozenset({AgentPersona.NORA})

FORM_ANSWERED = "room_form_answers"
"""The button the form's Design it sends (`TapEvent.button`)."""


def _args(schemas: ToolSchemas) -> type[ToolArgs]:
    rooms = schemas.room_pieces
    kinds = tuple(rooms.kinds) if rooms is not None else ()
    known = tuple(rooms.designed_rooms) if rooms is not None else ()
    fields: dict[str, Any] = {
        "room_type": (
            str,
            Field(min_length=1, max_length=60, description="The room, in their words."),
        ),
        "room_kind": (one_of(kinds) | None, None) if kinds else (str | None, None),
        "room": (
            (one_of(known) | None, None)
            if known
            else (str | None, Field(default=None, max_length=60))
        ),
    }
    return cast(type[ToolArgs], create_model("AskRoomFormArgs", __base__=ToolArgs, **fields))


def ask_room_form_tool(schemas: ToolSchemas) -> ZoryTool[Any]:
    async def ask(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        try:
            overview = await services.capabilities.overview(context.retailer)
        except IntegrationUnavailableError:
            return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
        state = work.staged
        current = state.room_project
        another_in_progress = (
            current is not None
            and bool(current.in_cart or current.bundle_items)
            and _another_room(current, args)
        )
        if not another_in_progress:
            # The room the form is for, noted as note_room would.
            same = (
                current is not None
                and current.room_kind is not None
                and args.room_kind == current.room_kind
            )
            state = apply_update(
                state,
                AgentStateUpdate(
                    room_project=RoomProjectUpdate(
                        room_type=None if same else args.room_type, room_kind=args.room_kind
                    )
                ),
            )
        room = None if another_in_progress else state.room_project
        rooms = services.room_pieces
        # Which of the rooms we know this is (`room`: a majlis is the living
        # room, غرفة الطعام the dining room), else their words.
        room_words = args.room or args.room_kind or args.room_type
        this_room = room_words_key(room_words)
        previous = state.room_form
        # A look answered on a form is that room's: never the next room's.
        looks_answered = (
            previous is not None
            and previous.looks_answered
            and previous.room == this_room
            and not another_in_progress
        )
        said = room.design_preferences if room is not None else ()
        main_kinds = rooms.main_kinds(room_words) if rooms else ()
        # A piece in the cart that this room grows from (its sofa, its bed)
        # already sets the look: the colours and style are left off.
        around = await _around_a_piece(context, state, args, main_kinds)
        known = FormKnown(
            budget=room is not None
            and room.budget is not None
            and room.budget.max_amount is not None,
            size=room is not None and (knows_room_size(room.geometry) or bool(room.size_declined)),
            seats=room is not None and room.regular_seating_count is not None,
            purpose=room is not None and room.purpose is not None,
            colours=looks_answered or _said(said, AttributeFamily.COLOR),
            styles=looks_answered or _said(said, AttributeFamily.STYLE),
            look_from_pick=around,
        )
        language = context.language or ReplyLanguage.EN
        built = build_room_form(
            number=(previous.number + 1) if previous is not None else 1,
            settings=services.room_form,
            labels=card_labels(language),
            words=services.display or ProductDisplayWords(services.taxonomy, services.attributes),
            language=language,
            overview=overview,
            main_kinds=main_kinds,
            known=known,
            asks=rooms.form_asks(room_words) if rooms else NOTHING_MORE,
            budget_missing=context.tapped == FORM_ANSWERED,
            room=this_room,
        )
        if built is None:
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="nothing_to_ask",
                facts={"next": "everything the form asks is known: build the room now"},
                state=state,
            )
        form, record = built
        return ToolOutcome(
            facts={
                "form_shows": [q.kind for q in form.questions],
                **({"look_set_by_their_pick": True} if around else {}),
                "next": "reply with one short line and no question of your own; the form "
                "asks them. Wait for their answers, then build the room - nothing is "
                "asked after the form.",
            },
            state=record_room_form(state, record),
            payload=RoomFormShown(form=form),
        )

    return ZoryTool(
        name="ask_room_form",
        description=(
            "Show the room form when you start designing a room: its budget, size, how many "
            "usually sit there and what it is for (where the room asks them), colours and "
            "style, and a box for anything else - together, each with choices. Only what is "
            "not known yet is on it, and the look is left off when a piece in their cart "
            "sets it (look_set_by_their_pick: design around it). room: which of the rooms "
            "we know it is, when one is. Call it once the room is clear, before any "
            "question of your own."
        ),
        args=_args(schemas),
        owners=NORA,
        handler=ask,
    )


def _said(said: Sequence[SemanticPreference], family: AttributeFamily) -> bool:
    return any(p.family is family for p in said)


async def _around_a_piece(
    context: ToolContext, state: AgentStateV1, args: Any, main_kinds: tuple[str, ...]
) -> bool:
    """Whether a piece in the cart that this room grows from - one of its main
    kinds (a living room's sofa, a bedroom's bed) - is one the design would
    take: its room is this one, or not known and no other room is in the cart."""
    cart = state.product_interaction.selected_product_ids
    rooms = context.services.room_pieces
    if not cart or not main_kinds or rooms is None:
        return False
    try:
        products = await context.services.hydration.hydrate_ids(cart, context.retailer)
    except IntegrationUnavailableError:
        return False
    kinds = {p.product_id: p.commerce.subcategory for p in products}
    picks = picks_for_design(
        state,
        args.room or args.room_type,
        args.room_kind,
        kinds,
        rooms.grows_a_room,
        one_room=rooms.one_room,
    )
    # A finished room's sofa is that room's, not the next one's.
    finished = {pid for done in state.finished_rooms for pid in done.product_ids}
    return any(kinds.get(pid) in main_kinds for pid in picks.takes if pid not in finished)


def _another_room(current: RoomProjectState, args: Any) -> bool:
    if args.room_kind is not None and current.room_kind is not None:
        return bool(args.room_kind != current.room_kind)
    if current.room_type is not None:
        return bool(args.room_type.casefold().strip() != current.room_type.casefold().strip())
    return False
