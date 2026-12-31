"""Nora's tools: design advice, fit, and the room she designs.

Design judgement is Nora's, written as checked arguments; finding the products
is the room engine's, and every figure comes from code. A room's pieces are
numbered as its cards show them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from types import UnionType
from typing import Any, Literal, Union, cast, get_args, get_origin

from pydantic import Field, create_model, model_validator

from app.agents.context import ToolContext
from app.agents.facts import in_their_cart, place_on_list, product_facts
from app.agents.operations.rooms import PieceRevision, RoomDesignInputs, RoomOutcome
from app.agents.payloads import OptionsShown, ProductShown, RoomShown
from app.agents.services import AgentServices
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool, list_of, one_of
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shelf import _room_hints
from app.agents.tools.shopping import (
    NoArgs,
    ProductRef,
    focused,
    hydrated,
    resolve_product,
    single_card,
)
from app.agents.work import ToolStatus, TurnWork
from app.core.exceptions import IntegrationUnavailableError
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import (
    MAX_CROSS_SELL_KINDS,
    MAX_ROOM_NOTE_CHARS,
    AgentStateV1,
    CrossSellKindPlan,
    CrossSellPlan,
    RoomProjectState,
    SwapBudgetOfferState,
)
from app.schemas.catalog_overview import CatalogOverview
from app.schemas.design import (
    MAX_DIRECTION_AVOID,
    MAX_DIRECTION_COLOURS,
    MAX_DIRECTION_STYLES,
    MAX_NEXT_SIZES,
    MAX_PLACEMENTS,
    MAX_REGULAR_SEATING_COUNT,
    DesignDirection,
    InteriorDesignResult,
    NextSize,
    PieceDesign,
    Placement,
)
from app.schemas.dimensions import CENTIMETRES_PER_UNIT, DimensionUnit
from app.schemas.discovery import PriceConstraint
from app.schemas.geometry import RoomGeometry, RoomMeasurement, RoomMeasurementRole
from app.schemas.product import ProductCandidate
from app.schemas.product_reference import ProductReferenceSelector
from app.services.agent_state import plan_cross_sell, remember_next_sizes, remember_placements
from app.services.bundle_cards import group_bundle_cards
from app.services.cross_sell import kinds_already_offered, plain_shopper
from app.services.design_checks import figure_free, stocked_direction, usable_next_sizes
from app.services.fit import fit_checks, fit_words, floor_share, knows_room_size, room_spaces
from app.services.room_cart import picks_for_design
from app.services.room_design import (
    MAX_PIECE_QUANTITY,
    MAX_ROOM_PIECES,
    MAX_SEATS_EACH,
    PieceSpec,
    RoomDesignChecker,
    RoomDesignProblem,
)
from app.taxonomy.attributes import AttributeFamily
from app.taxonomy.rooms import RoomPieces
from app.taxonomy.words import customer_words

NORA = frozenset({AgentPersona.NORA})
DESIGNERS = frozenset({AgentPersona.NORA, AgentPersona.SALMAN})
"""Salman finishes a room Nora designed; both may add a piece to it."""

Unit = Literal["cm", "m", "mm", "in", "ft"]


class Measure(ToolArgs):
    value: Decimal = Field(gt=0)
    unit: Unit = "cm"

    def cm(self) -> Decimal:
        factor = CENTIMETRES_PER_UNIT[DimensionUnit(self.unit)]
        return (self.value * factor).quantize(Decimal("0.1"))


class RoomSize(ToolArgs):
    length: Measure | None = None
    width: Measure | None = None
    wall: Measure | None = Field(default=None, description="A wall a piece must fit along.")


def geometry_of(size: RoomSize | None) -> RoomGeometry | None:
    if size is None:
        return None
    roles = (
        (RoomMeasurementRole.ROOM_LENGTH, size.length),
        (RoomMeasurementRole.ROOM_WIDTH, size.width),
        (RoomMeasurementRole.USABLE_WALL, size.wall),
    )
    measurements = tuple(
        RoomMeasurement(role=role, centimetres=m.cm()) for role, m in roles if m is not None
    )
    return RoomGeometry(measurements=measurements) if measurements else None


class Budget(ToolArgs):
    amount: Decimal = Field(gt=0, description="The most they will spend on the room.")
    currency: str = Field(min_length=3, max_length=3)

    def constraint(self) -> PriceConstraint:
        return PriceConstraint(currency=self.currency, max_amount=self.amount)


# ── advice and fit ──────────────────────────────────────────────────────────


class FitArgs(ToolArgs):
    about: list[ProductReferenceSelector] = Field(
        default_factory=list, max_length=6, description="The pieces to measure."
    )
    alongside: list[Literal["cart", "liked", "room"]] = Field(
        default_factory=list,
        description=(
            "What they already have, to judge the pieces beside: their cart, what they "
            "liked, the room being designed."
        ),
    )
    size: RoomSize | None = Field(
        default=None, description="A room size they just gave, when not recorded yet."
    )


MAX_ALONGSIDE = 12
"""Products given beside the ones measured."""


def _alongside(
    work: TurnWork, wanted: Sequence[str], asked: Sequence[int]
) -> list[tuple[str, int]]:
    """Each product they already have, with where it is - in their cart, liked,
    or a piece of the room - leaving out the ones asked about."""
    state = work.staged
    sources: dict[str, Sequence[int]] = {
        "in their cart": state.product_interaction.selected_product_ids,
        "liked": state.product_interaction.liked_product_ids,
        "in the room": tuple(
            line.product_id
            for line in (state.room_project.bundle_items if state.room_project else ())
        ),
    }
    keys = {"cart": "in their cart", "liked": "liked", "room": "in the room"}
    found: dict[int, str] = {}
    for key in dict.fromkeys(wanted):
        for product_id in sources[keys[key]]:
            if product_id not in asked and product_id not in found:
                found[product_id] = keys[key]
    return [(role, pid) for pid, role in found.items()][:MAX_ALONGSIDE]


MEASURE_FIT = "measure_fit"


def _designing(room: RoomProjectState | None) -> bool:
    """Whether a room is being designed or bought, whose screen a fit check
    of one of its pieces must not replace."""
    return room is not None and bool(room.in_cart or room.bundle_items or room.pieces)


def measure_fit_tool(schemas: ToolSchemas) -> ZoryTool[FitArgs]:
    """The facts a design judgement needs, measured - never the judgement.

    Whether a piece looks right, goes with what they have or works in their
    room is Nora's to say. This gives her the pieces as they are, what they
    already have, and each piece against each of their walls and doorways, so
    every figure she quotes is one code measured (CLAUDE.md 10.6).
    """

    async def measure(args: FitArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        ids: list[int] = []
        for which in args.about:
            product = await resolve_product(services, which, work, context)
            if isinstance(product, ToolOutcome):
                return product
            ids.append(product)
        beside = _alongside(work, args.alongside, ids)
        wanted = (*ids, *(pid for _, pid in beside))
        everything = await hydrated(services, wanted, context) if wanted else ()
        if everything is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
        by_id = {p.product_id: p for p in everything}
        products = tuple(by_id[i] for i in ids if i in by_id)
        roles = [(role, by_id[pid]) for role, pid in beside if pid in by_id]
        room = work.staged.room_project
        geometry = geometry_of(args.size) or (room.geometry if room else None)
        measured = fit_checks(products, room_spaces(geometry))
        held = in_their_cart(work.staged)
        facts: dict[str, object] = {
            "products": [
                product_facts(
                    p, place_on_list(work.staged, p.product_id), in_cart=held.get(p.product_id)
                )
                for p in products
            ],
            "room_size_known": knows_room_size(geometry),
        }
        if roles:
            facts["already_theirs"] = [
                {"where": role, **product_facts(p, None, in_cart=held.get(p.product_id))}
                for role, p in roles
            ]
            taken = floor_share([p for _, p in roles], geometry)
            if taken is not None:
                facts["floor_taken_now_percent"] = taken
        if measured:
            # The figures that may be quoted: each piece against each wall and
            # doorway, as measured - never one worked out in a reply.
            facts["measured_fit"] = [
                {
                    "piece": products[c.piece - 1].name_english,
                    "against": c.label or c.space,
                    "fit": fit_words(c),
                }
                for c in measured
            ]
        if len(products) == 1 and not _designing(room):
            # "Will it fit?" about one product is answered beside its card,
            # in focus, so the chips under the answer act on the piece the
            # customer sees (docs/fit-form-plan.md).
            piece = products[0]
            known = work.staged.product_interaction.knows(piece.product_id)
            return ToolOutcome(
                facts=facts,
                state=focused(work.staged, piece.product_id) if known else None,
                payload=ProductShown(product=single_card(piece, work.staged)),
            )
        return ToolOutcome(facts=facts)

    return ZoryTool(
        name=MEASURE_FIT,
        description=(
            "Measure pieces for a design judgement: each against their walls and doorway, "
            "how much floor what they have takes, and the pieces they already have "
            "(alongside: cart, liked, room). You judge whether it looks right and works; "
            "these are the only fit figures you may quote."
        ),
        args=FitArgs,
        owners=NORA,
        handler=measure,
    )


class DesignNotesArgs(ToolArgs):
    placements: list[Placement] = Field(default_factory=list, max_length=MAX_PLACEMENTS)
    next_sizes: list[NextSize] = Field(default_factory=list, max_length=MAX_NEXT_SIZES)


def _approved_subcategories(schemas: ToolSchemas) -> tuple[str, ...]:
    """The same closed taxonomy vocabulary used by search_products."""
    annotation = schemas.interpretation.model_fields["commerce_subcategory"].annotation

    def literals(value: Any) -> tuple[str, ...]:
        origin = get_origin(value)
        if origin is Literal:
            return tuple(item for item in get_args(value) if isinstance(item, str))
        if origin in (Union, UnionType):
            return tuple(item for member in get_args(value) for item in literals(member))
        return ()

    return literals(annotation)


def cross_sell_advice_args(schemas: ToolSchemas) -> type[ToolArgs]:
    """A kind to show beside the pick and how its card leans, per kind, in
    approved values only: the kinds search uses, the colours and styles of the
    attribute registry (CLAUDE.md 17.1)."""
    kind = one_of(_approved_subcategories(schemas))
    colour = one_of(tuple(sorted(schemas.attributes.colors)))
    style = one_of(tuple(sorted(schemas.attributes.styles)))
    planned = create_model(
        "CrossSellKind",
        __base__=ToolArgs,
        kind=(kind, Field(description="A complementary kind to show.")),
        colours=(
            list_of(colour),
            Field(
                default_factory=list,
                max_length=MAX_DIRECTION_COLOURS,
                description="Colours its card should lean to, beside the chosen piece.",
            ),
        ),
        styles=(
            list_of(style),
            Field(default_factory=list, max_length=MAX_DIRECTION_STYLES),
        ),
        avoid_colours=(
            list_of(colour),
            Field(default_factory=list, max_length=MAX_DIRECTION_AVOID),
        ),
        avoid_styles=(
            list_of(style),
            Field(default_factory=list, max_length=MAX_DIRECTION_AVOID),
        ),
        size_ratio=(
            float | None,
            Field(
                default=None,
                ge=0.2,
                le=3.0,
                description=(
                    "Its longer side as a share of the chosen piece's: 0.66 for a coffee "
                    "table two thirds of the sofa, 1.2 for a rug a little wider than it. "
                    "Leave it out for a piece whose size does not follow the chosen one."
                ),
            ),
        ),
    )
    return cast(
        type[ToolArgs],
        create_model(
            "CrossSellAdviceArgs",
            __base__=ProductRef,
            kinds=(
                list_of(planned),
                Field(
                    min_length=1,
                    max_length=MAX_CROSS_SELL_KINDS,
                    description="Complementary kinds to show, in priority order, with their lean.",
                ),
            ),
            why=(
                str,
                Field(
                    min_length=1,
                    max_length=200,
                    description="Why these suit the chosen piece, in words without figures.",
                ),
            ),
        ),
    )


def cross_sell_advice_tool(schemas: ToolSchemas) -> ZoryTool[Any]:
    """Nora's plan for what goes with the newest finished pick: which kinds,
    and how each card leans. Kept on the session for that pick, so Salman's grid
    and a chip's full page of one kind both lean to it (CLAUDE.md 10.3)."""

    async def advise(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        if not figure_free(args.why):
            return ToolOutcome(status=ToolStatus.INVALID, code="why_states_a_figure")
        services = context.services
        # The piece the plan is for is named, never taken as the cart's last
        # line: re-adding a product keeps its old place in the cart, so "the
        # newest" would be another piece (CLAUDE.md 10.3).
        anchor = await resolve_product(services, args.which, work, context)
        if isinstance(anchor, ToolOutcome):
            return anchor
        if anchor not in work.staged.product_interaction.selected_product_ids:
            return ToolOutcome(status=ToolStatus.REFUSED, code="not_a_finished_pick")
        # Its grid of kinds is on screen and they asked again: the kinds it
        # offered were turned down, so the new plan names others (known issue 46).
        offered = kinds_already_offered(work.staged, anchor)
        if offered and all(item.kind in offered for item in args.kinds):
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="kinds_already_shown",
                facts={
                    "already_shown": list(offered),
                    "choose": "other stocked kinds that go with the piece",
                },
            )
        plans: list[CrossSellKindPlan] = []
        applied: list[dict[str, Any]] = []
        for item in args.kinds:
            if item.kind in offered or any(plan.kind == item.kind for plan in plans):
                continue
            kept, looks_known = await _stocked_lean(services, context, item)
            plans.append(kept)
            entry: dict[str, Any] = {"kind": kept.kind}
            if not looks_known:
                entry["looks_unknown"] = "its colours and styles could not be checked; size only"
            for name in ("colours", "styles", "avoid_colours", "avoid_styles"):
                if values := getattr(kept, name):
                    entry[name] = list(values)
            asked = sum(
                len(getattr(item, name))
                for name in ("colours", "styles", "avoid_colours", "avoid_styles")
            )
            if looks_known and asked > sum(
                len(getattr(kept, name))
                for name in ("colours", "styles", "avoid_colours", "avoid_styles")
            ):
                entry["not_stocked_left_out"] = True
            if kept.size_ratio is not None:
                entry["size_share_of_the_piece"] = kept.size_ratio
            applied.append(entry)
        plan = CrossSellPlan(anchor_product_id=anchor, kinds=tuple(plans))
        picks = work.staged.product_interaction.selected_product_ids
        if (
            services.cross_sell_plans is not None
            and picks == (anchor,)
            and plain_shopper(work.staged)
            and not offered
        ):
            # Planned for the piece on its own: the next shopper who picks it
            # alone is shown the same plan without asking again.
            await services.cross_sell_plans.save(context.retailer, anchor, plan.kinds)
        piece = await hydrated(services, (anchor,), context)
        return ToolOutcome(
            facts={
                **({"goes_with": piece[0].name_english} if piece else {}),
                "kinds": applied,
                **({"left_out_already_shown": list(offered)} if offered else {}),
                "why": args.why,
                "reply_by": "salman",
            },
            state=plan_cross_sell(work.staged, plan),
        )

    return ZoryTool(
        name="cross_sell_advice",
        description=(
            "Before Salman shows what goes with the finished pick named in which (its place "
            "in the cart, picked_ordinal): up to four "
            "complementary kinds, each with the colours and styles its card should lean "
            "to, what to push down, and its size as a share of the chosen piece. Values "
            "the store does not stock for a kind are left out. After it, hand_back "
            "needs_sales to Salman; he builds the grid and replies."
        ),
        args=cross_sell_advice_args(schemas),
        owners=NORA,
        handler=advise,
    )


async def _stocked_lean(
    services: AgentServices, context: ToolContext, item: Any
) -> tuple[CrossSellKindPlan, bool]:
    """One kind's lean kept to what the store stocks for that kind - a value
    it does not come in is dropped, never matched to something near it - and
    whether what the kind comes in could be read. When it cannot, no colour or
    style leans and only the size stands, as a matched search does (CLAUDE.md
    10.5): an unchecked value could be said of a card that is not it."""
    asked = DesignDirection(
        colours=tuple(item.colours),
        styles=tuple(item.styles),
        avoid_colours=tuple(item.avoid_colours),
        avoid_styles=tuple(item.avoid_styles),
        size_ratio=item.size_ratio,
    )
    look = None
    if services.looks is not None:
        try:
            look = await services.looks.of(item.kind, context.retailer)
        except IntegrationUnavailableError:
            look = None
    if look is None:
        return CrossSellKindPlan(kind=item.kind, size_ratio=item.size_ratio), False
    kept = stocked_direction(asked, look)[0] or DesignDirection()
    plan = CrossSellKindPlan(
        kind=item.kind,
        colours=kept.colours,
        styles=kept.styles,
        avoid_colours=kept.avoid_colours,
        avoid_styles=kept.avoid_styles,
        size_ratio=item.size_ratio,
    )
    return plan, True


def design_notes_tool(schemas: ToolSchemas) -> ZoryTool[DesignNotesArgs]:
    """Where pieces go in their room and the size the next pieces should be -
    Nora's judgement, kept on the room so every agent searches at her size on a
    later turn, never at one it made up (CLAUDE.md 10.6)."""

    async def record(args: DesignNotesArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        room = work.staged.room_project
        if room is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_room_on_record")
        # Words only: a placement with a figure in it is dropped on its own,
        # the rest of the notes stand (CLAUDE.md 10.6, 21.1).
        placements = tuple(p for p in args.placements if not p.states_a_figure())
        broken = [p.piece for p in args.placements if p.states_a_figure()]
        taxonomy = context.services.taxonomy
        # A size's family is the registry's, never the agent's (CLAUDE.md 17.1).
        filed = [
            size.model_copy(update={"commerce_category": family})
            if size.commerce_subcategory
            and (family := taxonomy.category_of(size.commerce_subcategory)) is not None
            else size
            for size in args.next_sizes
        ]
        sizes = usable_next_sizes(filed, taxonomy)
        dropped = len(args.next_sizes) - len(sizes)
        state = remember_placements(remember_next_sizes(work.staged, sizes), placements)
        # What was kept, by piece and kind - never the figures she wrote, which
        # would then pass the number check as a tool's own facts. The brief
        # carries her sizes for the next search (designer_size).
        facts: dict[str, object] = {
            "placements_kept": [p.piece for p in placements],
            "sizes_kept_for": [
                customer_words(s.commerce_subcategory or s.commerce_category) for s in sizes
            ],
        }
        if broken:
            facts["placements_dropped"] = {
                "pieces": broken,
                "why": "a placement is words only - its figure belongs to a size",
            }
        if dropped:
            facts["sizes_dropped"] = (
                "a size names no longer side, is out of order, states a figure in its "
                "reason, or is not an approved kind"
            )
        return ToolOutcome(facts=facts, state=state)

    return ZoryTool(
        name="record_design_notes",
        description=(
            "Keep your design decisions for their room: where each piece goes (which of "
            "their walls, beside what, why - words only) and the size the next pieces "
            "should be (longer and shorter side ranges in cm, with a reason). Searches "
            "with designer_size then sit near your size."
        ),
        args=DesignNotesArgs,
        owners=NORA,
        handler=record,
    )


# ── rooms ───────────────────────────────────────────────────────────────────


_PIECE_TYPES = (
    "The approved types that may fill this piece, the one you prefer first - several "
    "when they would do equally (an armchair, lounge chair or accent chair for a reading "
    "seat). One family per piece."
)


async def _rooms_to_ask(
    services: AgentServices,
    work: TurnWork,
    context: ToolContext,
    room_type: str,
    room_kind: str | None,
    named_places: set[int],
) -> ToolOutcome | None:
    """Designing around their picks while the cart holds pieces that could be
    for another room: which room they are for is asked first - never guessed
    from their kind (CLAUDE.md 36). A pick named for a piece (from_pick) is
    decided, and so are the pieces added beside it."""
    state = work.staged
    cart = state.product_interaction.selected_product_ids
    named = frozenset(cart[place - 1] for place in named_places if 1 <= place <= len(cart))
    products = await hydrated(services, cart, context)
    by_id = {p.product_id: p for p in products or ()}
    guide = services.room_pieces
    kinds = {pid: product.commerce.subcategory for pid, product in by_id.items()}
    found = picks_for_design(
        state,
        room_type,
        room_kind,
        kinds,
        guide.grows_a_room if guide else frozenset(),
        named,
        guide.one_room if guide else lambda _: None,
    )
    unknown = found.ask
    if not unknown:
        return None
    other_rooms: dict[str, list[str]] = {}
    for pid, room in found.rooms.items():
        if room is not None and pid not in found.takes and pid in by_id:
            other_rooms.setdefault(room, []).append(customer_words(kinds[pid] or "piece"))
    rooms = sorted({tag.room for tag in state.product_interaction.pick_rooms if tag.room})
    return ToolOutcome(
        status=ToolStatus.REFUSED,
        code="which_room_first",
        facts={
            "rooms_in_cart": rooms,
            "already_in_rooms": other_rooms,
            "room_unknown": [
                {
                    "pick": cart.index(pid) + 1,
                    "name": by_id[pid].name_english if pid in by_id else None,
                    "kind": by_id[pid].commerce.subcategory if pid in by_id else None,
                }
                for pid in unknown
            ],
            "ask": (
                "ask them once which room these are for, naming what is already in each "
                "room ('is the sofa for your bedroom with the bed, or another room?') - one "
                "question; record the answer with set_pick_room (a piece's room carries to "
                "what was added beside it), then design that room"
            ),
        },
    )


def _missing_must_haves(
    services: AgentServices,
    overview: CatalogOverview,
    room: str | None,
    owned: tuple[str, ...] = (),
) -> tuple[tuple[str, ...], ...]:
    """The must-haves of this room the store stocks none of and they do not
    already have."""
    rooms = services.room_pieces
    if rooms is None:
        return ()

    def present(kind: str) -> bool:
        if kind in owned:
            return True
        family = services.taxonomy.category_of(kind)
        return family is not None and overview.stocks(family, kind)

    return rooms.missing(room, present)


def room_design_args(schemas: ToolSchemas) -> type[ToolArgs]:
    """Nora's room design as arguments: approved colours and styles only;
    types are checked against the registry when the room is built."""
    rooms = schemas.room_pieces
    kinds = (
        tuple(
            dict.fromkeys(
                (*rooms.kinds, *(room.replace(" ", "_") for room in rooms.designed_rooms))
            )
        )
        if rooms is not None
        else ()
    )
    colour = one_of(tuple(sorted(schemas.attributes.colors)))
    style = one_of(tuple(sorted(schemas.attributes.styles)))
    piece_fields: dict[str, Any] = {
        "role": (
            str,
            Field(min_length=1, max_length=40, description="What it is in the room, in words."),
        ),
        "types": (list[str], Field(min_length=1, max_length=4, description=_PIECE_TYPES)),
        "quantity": (int, Field(default=1, ge=1, le=MAX_PIECE_QUANTITY)),
        "priority": (
            Literal["must", "nice"],
            Field(
                default="must",
                description="must: the room does not work without it. nice: a refinement, "
                "given up first when the budget is short.",
            ),
        ),
        "colours": (list_of(colour), Field(default_factory=list, max_length=3)),
        "styles": (list_of(style), Field(default_factory=list, max_length=2)),
        "avoid_colours": (list_of(colour), Field(default_factory=list, max_length=2)),
        "avoid_styles": (list_of(style), Field(default_factory=list, max_length=2)),
        "feel": (
            str | None,
            Field(default=None, max_length=120, description="Its character, in words."),
        ),
        "longer_min_cm": (int | None, Field(default=None, ge=10, le=1200)),
        "longer_max_cm": (int | None, Field(default=None, ge=10, le=1200)),
        "shorter_min_cm": (
            int | None,
            Field(
                default=None,
                ge=10,
                le=1200,
                description="Its shorter floor side - a bed's width, a rug's short side.",
            ),
        ),
        "shorter_max_cm": (int | None, Field(default=None, ge=10, le=1200)),
        "share_percent": (
            int | None,
            Field(
                default=None,
                ge=1,
                le=100,
                description="How much of the budget this piece's line should take. Shares "
                "add up to at most 100.",
            ),
        ),
        "seats_each": (
            int | None,
            Field(
                default=None,
                ge=2,
                le=MAX_SEATS_EACH,
                description="How many one of it seats - only for a type that seats several.",
            ),
        ),
        "wall": (
            str | None,
            Field(default=None, max_length=40, description="Their name for the wall it goes on."),
        ),
        "beside": (
            str | None,
            Field(default=None, max_length=40, description="The role of the piece beside it."),
        ),
        "from_pick": (
            int | None,
            Field(
                default=None,
                ge=1,
                description="The cart place of their pick that is this piece - it is kept.",
            ),
        ),
    }
    piece = create_model("RoomPieceDesign", __base__=ToolArgs, **piece_fields)
    fields: dict[str, Any] = {
        "room_type": (str, Field(min_length=1, max_length=60, description="The room, in words.")),
        "room_kind": (
            (one_of(kinds) | None, Field(default=None, description="The room, if one of these."))
            if kinds
            else (str | None, None)
        ),
        "same_room": (
            bool,
            Field(
                description="True to design again the room on record, keeping its locked pieces "
                "- whatever they call it ('the lounge'); false for another room."
            ),
        ),
        "budget": (Budget | None, None),
        "size": (RoomSize | None, None),
        "head_count": (
            int | None,
            Field(default=None, ge=1, le=MAX_REGULAR_SEATING_COUNT, description="Who sits there."),
        ),
        "palette": (
            list_of(colour),
            Field(default_factory=list, max_length=5, description="The room's colours."),
        ),
        "styles": (list_of(style), Field(default_factory=list, max_length=2)),
        "around_picks": (
            bool,
            Field(default=False, description="Keep every pick in their cart that is a piece."),
        ),
        "replace_room": (
            bool,
            Field(
                default=False,
                description="Only when they said to start this room in place of the one being "
                "designed (another_room_in_progress).",
            ),
        ),
        "pieces": (list[piece], Field(min_length=1, max_length=MAX_ROOM_PIECES)),
        "why": (
            str | None,
            Field(default=None, max_length=200, description="The idea of the room, in words."),
        ),
        "layout": (
            str | None,
            Field(
                default=None,
                max_length=MAX_ROOM_NOTE_CHARS,
                description="How the pieces are arranged, in a sentence or two of your words "
                "- any arrangement the room and its purpose call for ('an L in the corner "
                "by the window, a second sofa facing the TV'). Words only.",
            ),
        ),
    }
    return cast(type[ToolArgs], create_model("DesignRoomArgs", __base__=ToolArgs, **fields))


def design_room_tool(schemas: ToolSchemas) -> ZoryTool[Any]:
    async def design(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        try:
            overview = await services.capabilities.overview(context.retailer)
        except IntegrationUnavailableError:
            return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
        current = work.staged.room_project
        # The room on record counts only when this is that room - or one only
        # noted so far, which the engine designs as the same room.
        room = (
            current
            if current is not None
            and (args.same_room or (not current.bundle_items and not current.in_cart))
            else None
        )
        if args.budget is None and (room is None or room.budget is None):
            # A room is never built without a limit: the budget is theirs to
            # give, asked once (docs/room-form-plan.md).
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="budget_needed",
                facts={"next": "ask their budget once, in one line; build when they give it"},
            )
        missing = _missing_must_haves(
            services, overview, args.room_kind or args.room_type, room.already_own if room else ()
        )
        if missing:
            # A room is not designed around what it cannot be: an office with
            # no desk is not an office (room_pieces_v1.yaml must_have).
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="room_not_stocked",
                facts={
                    "room": args.room_type,
                    "store_has_none_of": [
                        " or ".join(customer_words(kind) for kind in need) for need in missing
                    ],
                },
            )
        geometry = geometry_of(args.size)
        walls = [w.wall for w in room.layout] if room is not None else []
        walls += [
            s.label for s in room_spaces(geometry or (room.geometry if room else None)) if s.label
        ]
        checked = RoomDesignChecker(
            services.taxonomy,
            services.attributes,
            services.seating,
            schemas.room_pieces.bought_once if schemas.room_pieces else frozenset(),
        ).check(
            [_spec(p) for p in args.pieces],
            overview,
            head_count=args.head_count or (room.regular_seating_count if room else None),
            walls=walls,
            texts=(args.why, args.layout),
        )
        if isinstance(checked, RoomDesignProblem):
            # Our rule broken - said with what is right, so she corrects it.
            facts: dict[str, object] = dict(checked.detail)
            if checked.piece is not None:
                facts["piece"] = checked.piece
            kind = facts.get("type")
            if isinstance(kind, str):
                facts["approved_types_like_it"] = "store_shelf lists the kinds this store stocks"
            return ToolOutcome(status=ToolStatus.INVALID, code=checked.code, facts=facts)
        if not checked.needs:
            return ToolOutcome(
                status=ToolStatus.REFUSED, code="nothing_stocked", facts=checked.facts
            )
        if args.around_picks or checked.picks:
            ask = await _rooms_to_ask(
                services, work, context, args.room_type, args.room_kind, set(checked.picks.values())
            )
            if ask is not None:
                return ask
        inputs = RoomDesignInputs(
            room_type=args.room_type,
            room_kind=args.room_kind,
            same_room=args.same_room,
            budget=args.budget.constraint() if args.budget else None,
            geometry=geometry,
            head_count=args.head_count,
            palette=tuple(args.palette),
            styles=tuple(args.styles),
            plan=InteriorDesignResult(needs=checked.needs),
            pick_places=checked.picks,
            around_picks=args.around_picks,
            replace_room=args.replace_room,
            layout_idea=args.layout,
        )
        outcome = room_outcome(await services.rooms.design(work.staged, context.retailer, inputs))
        return replace(
            outcome,
            facts={
                **(outcome.facts or {}),
                "design": checked.facts,
                **_still_to_add(services, outcome, overview),
            },
        )

    return ZoryTool(
        name="design_room",
        description=(
            "Build the whole room you designed from the store's real products: every piece "
            "with the types that may fill it, how many, its colours, styles, size, share of "
            "the budget and wall. Code finds the best match for each piece and keeps the "
            "room within the budget. Changing the budget, size or look: design it again with "
            "same_room true, restating the pieces."
        ),
        args=room_design_args(schemas),
        owners=NORA,
        handler=design,
    )


def revise_piece_args(schemas: ToolSchemas) -> type[ToolArgs]:
    colour = one_of(tuple(sorted(schemas.attributes.colors)))
    style = one_of(tuple(sorted(schemas.attributes.styles)))
    fields: dict[str, Any] = {
        "piece": (int, Field(ge=1, description="The room piece, by its card's place.")),
        "colours": (list_of(colour) | None, Field(default=None, max_length=3)),
        "styles": (list_of(style) | None, Field(default=None, max_length=2)),
        "avoid_colours": (list_of(colour) | None, Field(default=None, max_length=2)),
        "avoid_styles": (list_of(style) | None, Field(default=None, max_length=2)),
        "feel": (str | None, Field(default=None, max_length=120)),
        "longer_min_cm": (int | None, Field(default=None, ge=10, le=1200)),
        "longer_max_cm": (int | None, Field(default=None, ge=10, le=1200)),
        "shorter_min_cm": (
            int | None,
            Field(
                default=None,
                ge=10,
                le=1200,
                description="Its shorter floor side - a bed's width, a rug's short side.",
            ),
        ),
        "shorter_max_cm": (int | None, Field(default=None, ge=10, le=1200)),
        "share_percent": (int | None, Field(default=None, ge=1, le=100)),
        "wall": (str | None, Field(default=None, max_length=40)),
    }
    revision = create_model("PieceRevisionArgs", __base__=ToolArgs, **fields)
    return cast(
        type[ToolArgs],
        create_model(
            "RevisePieceArgs",
            __base__=_OneOrMoreRevisions,
            revisions=(
                list[revision],
                Field(
                    min_length=1,
                    max_length=MAX_REVISIONS,
                    description=(
                        "Every piece to put right, together: they are found again as one "
                        "change, costed once."
                    ),
                ),
            ),
        ),
    )


MAX_REVISIONS = 2
"""Pieces one correction round may find again."""


class _OneOrMoreRevisions(ToolArgs):
    """A single revision sent flat - `{piece, colours}` rather than inside
    `revisions` - is read as a round of one, not refused as broken arguments."""

    @model_validator(mode="before")
    @classmethod
    def _a_single_revision(cls, data: Any) -> Any:
        if isinstance(data, dict) and "revisions" not in data and "piece" in data:
            return {"revisions": [data]}
        return data


CUSTOMER_ROOM_CHANGES = frozenset(
    {
        "swap_room_piece",
        "accept_over_budget",
        "decline_over_budget",
        "add_to_room",
        "change_room",
        "remove_room_piece",
        "set_room_piece",
    }
)
"""Changes to a room the customer asked for. After one is applied in a turn,
the room is as they chose it: Nora's own round of putting pieces right is for
a room she built, never for their choice (2026-12-30: a table they chose with
Use this was replaced by another)."""


def _customer_changed_the_room(work: TurnWork) -> bool:
    return any(
        r.tool in CUSTOMER_ROOM_CHANGES
        and r.status is ToolStatus.OK
        and (r.facts.get("committed") is True or r.tool == "decline_over_budget")
        for r in work.records
    )


def revise_piece_tool(schemas: ToolSchemas) -> ZoryTool[Any]:
    async def revise(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        room = work.staged.room_project
        if room is None or not room.bundle_items:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_room")
        if _customer_changed_the_room(work):
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="their_choice_stands",
                facts={
                    "why": (
                        "the customer's own change to the room was applied this turn: every "
                        "piece stays as it is. Reply now; anything you would change, offer in "
                        "words for their next message."
                    )
                },
            )
        try:
            overview = await services.capabilities.overview(context.retailer)
        except IntegrationUnavailableError:
            return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
        revisions: list[PieceRevision] = []
        checked_facts: list[dict[str, object]] = []
        for one in args.revisions:
            designed = _revised_design(services, room, overview, one)
            if isinstance(designed, ToolOutcome):
                # Which piece was refused, so the rest of the round is not lost.
                return replace(designed, facts={"piece": one.piece, **(designed.facts or {})})
            design, facts = designed
            revisions.append(PieceRevision(one.piece, design, one.feel))
            checked_facts.append(
                {"piece": one.piece, **(dict(facts) if isinstance(facts, Mapping) else {})}
            )
        outcome = room_outcome(
            await services.rooms.revise_pieces(work.staged, context.retailer, revisions)
        )
        return replace(
            outcome,
            facts={
                **(outcome.facts or {}),
                "revised": checked_facts,
                **_still_to_add(services, outcome, overview),
            },
        )

    return ZoryTool(
        name="revise_room_piece",
        description=(
            "Find pieces of the room again with new directions - their colours, styles, "
            "what to avoid, feel, size, share or wall - every other piece staying the "
            "product it is, within the budget, as one change. What you leave out stays as "
            "designed."
        ),
        args=revise_piece_args(schemas),
        owners=NORA,
        handler=revise,
    )


def _revised_design(
    services: AgentServices, room: RoomProjectState, overview: CatalogOverview, args: Any
) -> tuple[PieceDesign, object] | ToolOutcome:
    """One piece's revised design, checked like a new one - or why not."""
    cards = group_bundle_cards(room.bundle_items)
    card = cards[args.piece - 1] if 1 <= args.piece <= len(cards) else None
    need = (
        next((n for n in room.design_needs if n.need_id == card.need_ids[0]), None)
        if card is not None and len(card.need_ids) == 1
        else None
    )
    if need is None or need.design is None or need.commerce_subcategory is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="piece_not_designed")
    old = need.design

    def kept(new: Any, before: Any) -> Any:
        return before if new is None else new

    spec = PieceSpec(
        role=old.role,
        types=(need.commerce_subcategory, *old.alternatives),
        quantity=need.quantity,
        colours=tuple(kept(args.colours, old.colours)),
        styles=tuple(kept(args.styles, old.styles)),
        avoid_colours=tuple(kept(args.avoid_colours, old.avoid_colours)),
        avoid_styles=tuple(kept(args.avoid_styles, old.avoid_styles)),
        feel=kept(args.feel, need.semantic_intent),
        longer_min_cm=kept(args.longer_min_cm, old.longer_min_cm),
        longer_max_cm=kept(args.longer_max_cm, old.longer_max_cm),
        shorter_min_cm=kept(args.shorter_min_cm, old.shorter_min_cm),
        shorter_max_cm=kept(args.shorter_max_cm, old.shorter_max_cm),
        share_percent=kept(args.share_percent, old.share_percent),
        wall=kept(args.wall, old.wall),
        beside=old.beside,
    )
    walls = [w.wall for w in room.layout] + [s.label for s in room_spaces(room.geometry) if s.label]
    checked = RoomDesignChecker(services.taxonomy, services.attributes, services.seating).check(
        [spec], overview, head_count=None, walls=walls
    )
    if isinstance(checked, RoomDesignProblem):
        return ToolOutcome(status=ToolStatus.INVALID, code=checked.code, facts=dict(checked.detail))
    design = checked.needs[0].design if checked.needs else None
    if design is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="nothing_stocked")
    return design, checked.facts


def _still_to_add(
    services: AgentServices, outcome: ToolOutcome, overview: CatalogOverview
) -> dict[str, object]:
    """When a built room leaves budget unspent, the stocked kinds whose
    cheapest piece fits what is left - so Nora sees, as she reviews it, what
    could finish the room within its budget (CLAUDE.md 10.1)."""
    state = outcome.state
    room = state.room_project if state is not None else None
    left = _budget_left(outcome.facts)
    if room is None or left is None or left <= 0:
        return {}
    could = _could_add(services, room, overview, left, only_fitting=True)
    return {"could_still_add": could} if could else {}


def _spec(piece: Any) -> PieceSpec:
    return PieceSpec(
        role=piece.role,
        types=tuple(piece.types),
        quantity=piece.quantity,
        must=piece.priority == "must",
        colours=tuple(piece.colours),
        styles=tuple(piece.styles),
        avoid_colours=tuple(piece.avoid_colours),
        avoid_styles=tuple(piece.avoid_styles),
        feel=piece.feel,
        longer_min_cm=piece.longer_min_cm,
        longer_max_cm=piece.longer_max_cm,
        shorter_min_cm=piece.shorter_min_cm,
        shorter_max_cm=piece.shorter_max_cm,
        share_percent=piece.share_percent,
        seats_each=piece.seats_each,
        wall=piece.wall,
        beside=piece.beside,
        from_pick=piece.from_pick,
    )


def room_outcome(outcome: RoomOutcome) -> ToolOutcome:
    ok = outcome.code == "ok"
    view = outcome.presentation()
    shown = ok or outcome.committed or outcome.code == "over_budget"
    return ToolOutcome(
        status=ToolStatus.OK if shown else ToolStatus.REFUSED,
        code=None if ok else outcome.code,
        facts={**outcome.facts, "committed": outcome.committed},
        state=outcome.state if outcome.committed else None,
        # A proposal that waits on their yes is described, never drawn: the
        # room on screen stays the room they have.
        payload=RoomShown(room=view) if view is not None and (ok or outcome.committed) else None,
    )


class PieceArgs(ToolArgs):
    piece: int = Field(ge=1, description="The room piece, by its card's place in the room.")


class PieceOptionsArgs(PieceArgs):
    cheaper: bool = False
    longer_at_least_cm: int | None = Field(
        default=None,
        ge=10,
        le=1200,
        description=(
            "Only alternatives at least this long. Unset keeps the size the piece was "
            "designed to be at least - set it when they open up to a smaller size."
        ),
    )
    shorter_at_least_cm: int | None = Field(
        default=None,
        ge=10,
        le=1200,
        description=(
            "Only alternatives at least this wide on their shorter side - a bed's width. "
            "Unset keeps the piece's designed minimum; a queen for two is about 150."
        ),
    )


def piece_options_tool(schemas: ToolSchemas) -> ZoryTool[PieceOptionsArgs]:
    async def options(args: PieceOptionsArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        # Shown a few at a time like a search, when the chat's searches are.
        threes = services.search.in_threes
        found = await services.rooms.piece_options(
            work.staged,
            context.retailer,
            args.piece,
            cheaper=args.cheaper,
            longer_at_least_cm=args.longer_at_least_cm,
            shorter_at_least_cm=args.shorter_at_least_cm,
            show_up_to=threes[0] if threes else None,
        )
        ok = found.code == "ok"
        shown_first = threes[1] if threes and threes[1] < len(found.products) else None
        facts = found.facts
        if shown_first is not None:
            facts = {**facts, "shown_first": shown_first}
        return ToolOutcome(
            status=ToolStatus.OK if ok else ToolStatus.REFUSED,
            code=None if ok else found.code,
            facts=facts,
            state=found.state if ok else None,
            payload=(
                OptionsShown(products=found.products, shown_first=shown_first)
                if found.products
                else None
            ),
        )

    return ZoryTool(
        name="room_piece_options",
        description="Alternatives for one room piece, with the room's total if swapped.",
        args=PieceOptionsArgs,
        owners=DESIGNERS,
        handler=options,
    )


class SwapArgs(PieceArgs):
    option: int = Field(ge=1, description="The option, as room_piece_options numbered it.")


def _held(
    outcome: RoomOutcome,
    work: TurnWork,
    *,
    piece: int | None,
    product_id: int | None,
    rooms: RoomPieces | None = None,
) -> ToolOutcome:
    """A change that would take the room over budget: nothing changes, and the
    offer is kept so the customer's yes can be honoured - and only it."""
    told = room_outcome(outcome)
    room = work.staged.room_project
    if outcome.code != "over_budget" or room is None or product_id is None:
        return told
    bundle = outcome.bundle
    added = (
        next((line.product for line in bundle.lines if line.product.product_id == product_id), None)
        if bundle is not None and piece is None
        else None
    )
    offer = SwapBudgetOfferState(
        bundle_ordinal=piece,
        added_piece=None if piece is not None else _added_piece(added),
        chosen_product_id=product_id,
        bundle_revision=room.bundle_revision,
        room_total=bundle.new_spend_total if bundle is not None else None,
        room_currency=bundle.currency if bundle is not None else None,
    )
    return replace(
        told,
        facts={**(told.facts or {}), "needs_their_yes": True},
        state=work.staged.model_copy(update={"swap_budget_offer": offer}),
    )


def _added_piece(added: ProductCandidate | None) -> str:
    """The kind an addition is - the same words `add_to_room` reports."""
    if added is None:
        return "piece"
    return added.commerce.subcategory or added.commerce.category or "piece"


def swap_piece_tool(schemas: ToolSchemas) -> ZoryTool[SwapArgs]:
    async def swap(args: SwapArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        shown = work.staged.product_interaction.presented_product_ids
        product_id = shown[args.option - 1] if args.option <= len(shown) else None
        outcome = await services.rooms.swap(
            work.staged, context.retailer, args.piece, args.option, allow_over_budget=False
        )
        return _held(outcome, work, piece=args.piece, product_id=product_id)

    return ZoryTool(
        name="swap_room_piece",
        description=(
            "Put one of a piece's options into the room in its place. If it takes the room "
            "over budget nothing changes: tell them by how much and ask; their yes is "
            "accept_over_budget."
        ),
        args=SwapArgs,
        owners=DESIGNERS,
        handler=swap,
    )


def accept_over_budget_tool(schemas: ToolSchemas) -> ZoryTool[NoArgs]:
    async def accept(args: NoArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        offer = work.staged.swap_budget_offer
        room = work.staged.room_project
        if offer is None and room is not None:
            # A room built over the budget because what it needs costs more.
            return room_outcome(
                await services.rooms.accept_room_total(work.staged, context.retailer)
            )
        if offer is None or room is None or offer.bundle_revision != room.bundle_revision:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_offer_to_accept")
        if offer.is_change:
            outcome = await services.rooms.change(
                work.staged,
                context.retailer,
                remove_pieces=offer.removed_pieces,
                add_products=offer.added_product_ids,
                allow_over_budget=True,
            )
        elif offer.bundle_ordinal is None:
            outcome = await services.rooms.add_product(
                work.staged, context.retailer, offer.chosen_product_id, allow_over_budget=True
            )
        else:
            # The product they were asked about, whatever list is on screen by
            # now: cheaper options shown beside the question never change it.
            outcome = await services.rooms.swap(
                work.staged,
                context.retailer,
                offer.bundle_ordinal,
                None,
                allow_over_budget=True,
                held_product_id=offer.chosen_product_id,
            )
        done = room_outcome(outcome)
        if outcome.committed:
            done = replace(done, state=outcome.state.model_copy(update={"swap_budget_offer": None}))
        return done

    return ZoryTool(
        name="accept_over_budget",
        description=(
            "They said yes to going over the budget for the change you offered: make it, "
            "and raise the room's budget to its new total."
        ),
        args=NoArgs,
        owners=DESIGNERS,
        handler=accept,
    )


def decline_over_budget_tool(schemas: ToolSchemas) -> ZoryTool[NoArgs]:
    async def decline(args: NoArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        if work.staged.swap_budget_offer is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_offer_to_decline")
        # The room as it was, on screen again with its chips; that piece's
        # options are done with (docs/room-swap-plan.md).
        declined = work.staged.model_copy(update={"swap_budget_offer": None, "room_swap": None})
        current = await context.services.rooms.current(declined, context.retailer)
        if current is None:
            return ToolOutcome(state=declined)
        return replace(room_outcome(current), state=declined)

    return ZoryTool(
        name="decline_over_budget",
        description=(
            "They said no to going over the budget: the room stays as it is, shown again "
            "with its chips."
        ),
        args=NoArgs,
        owners=DESIGNERS,
        handler=decline,
    )


def remove_piece_tool(schemas: ToolSchemas) -> ZoryTool[PieceArgs]:
    async def remove(args: PieceArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        return room_outcome(await services.rooms.remove(work.staged, context.retailer, args.piece))

    return ZoryTool(
        name="remove_room_piece",
        description="Take one piece out of the room; every other piece stays as it is.",
        args=PieceArgs,
        owners=DESIGNERS,
        handler=remove,
    )


class PieceStatusArgs(PieceArgs):
    status: Literal["locked", "unlocked", "owned"]


def piece_status_tool(schemas: ToolSchemas) -> ZoryTool[PieceStatusArgs]:
    async def mark(args: PieceStatusArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        return room_outcome(
            await services.rooms.set_piece_status(
                work.staged, context.retailer, args.piece, args.status
            )
        )

    return ZoryTool(
        name="set_room_piece",
        description="Keep a piece whatever else changes (locked), free it, or mark it owned.",
        args=PieceStatusArgs,
        owners=DESIGNERS,
        handler=mark,
    )


def _could_add(
    services: AgentServices,
    room: RoomProjectState,
    overview: CatalogOverview,
    budget_left: Decimal | None,
    *,
    only_fitting: bool = False,
) -> list[dict[str, object]]:
    """The stocked kinds the room could take - those it holds none of before
    those it already has, then the widest choice first; the room guide's kinds
    and the reviewed pairings are marked, never put first - each with whether
    its cheapest piece fits what the budget has left and whether it comes in the room's colours. A
    kind it already holds stays on the list with how many (`in_room`): a
    second artwork for a long wall or a second lamp is often what finishes a
    room. Facts for Nora to choose from, never a list to add."""
    held: dict[str, int] = {}
    for need in room.design_needs:
        for kind in (need.commerce_subcategory, *(need.design.alternatives if need.design else ())):
            if kind:
                held[kind] = held.get(kind, 0) + need.quantity
    hints = _room_hints(services.room_pieces, room.room_kind)
    paired = {
        c.commerce_subcategory
        for kind in held
        if services.complements
        for c in services.complements.for_type(kind)
    }
    palette = set(room.palette)
    kinds = [
        shelf
        for shelf in overview.shelves
        if shelf.commerce_subcategory
        and (not only_fitting or budget_left is None or shelf.price_minimum <= budget_left)
    ]
    kinds.sort(
        key=lambda s: (
            s.commerce_subcategory in held,
            -s.active_count,
        )
    )
    could: list[dict[str, object]] = []
    for shelf in kinds[:MAX_COULD_ADD]:
        kind = shelf.commerce_subcategory or ""
        entry: dict[str, object] = {"kind": kind, "label": customer_words(kind)}
        if kind in held:
            entry["in_room"] = held[kind]
        if kind in hints:
            entry["in_this_room"] = True
        if kind in paired:
            entry["usually_paired"] = True
        if budget_left is not None:
            entry["fits_budget_left"] = shelf.price_minimum <= budget_left
        if palette:
            colours = {
                services.attributes.canonical(AttributeFamily.COLOR, c) for c in shelf.colours
            }
            entry["in_room_colours"] = bool(colours & palette)
        could.append(entry)
    return could


def _budget_left(facts: Mapping[str, object] | None) -> Decimal | None:
    left = (facts or {}).get("budget_left")
    return left if isinstance(left, Decimal) else None


async def room_could_add(
    context: ToolContext, state: AgentStateV1
) -> dict[str, object] | ToolOutcome:
    """What the room on record could still take, with its budget left - the
    facts of `room_could_add`, also given when the room goes into the cart.
    A refusal when there is no room or the catalog cannot be read."""
    services = context.services
    room = state.room_project
    if room is None or not room.bundle_items:
        return ToolOutcome(status=ToolStatus.REFUSED, code="no_room")
    try:
        overview = await services.capabilities.overview(context.retailer)
    except IntegrationUnavailableError:
        return ToolOutcome(status=ToolStatus.REFUSED, code="catalog_unavailable")
    current = await services.rooms.current(state, context.retailer)
    left = _budget_left(current.facts if current else None)
    facts: dict[str, object] = {"could_add": _could_add(services, room, overview, left)}
    if left is not None:
        facts["budget_left"] = left
    return facts


def room_additions_tool(schemas: ToolSchemas) -> ZoryTool[NoArgs]:
    async def additions(args: NoArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        facts = await room_could_add(context, work.staged)
        return facts if isinstance(facts, ToolOutcome) else ToolOutcome(facts=facts)

    return ZoryTool(
        name="room_could_add",
        description=(
            "The kinds the store stocks that could finish the room - those the room guide "
            "often puts in such a room and those reviewed to go with its pieces first, "
            "including kinds it already has (in_room: how many) - with whether each fits "
            "the budget left and comes in the room's colours. On Add finishing pieces, ask "
            "which kind - the kinds the room holds none of as choices - then show the one "
            "they choose with search_products, and add_to_room on their word."
        ),
        args=NoArgs,
        owners=DESIGNERS,
        handler=additions,
    )


MAX_COULD_ADD = 20
"""Kinds offered as finishing touches in one answer."""


class AddToRoomArgs(ToolArgs):
    which: ProductReferenceSelector


MAX_CHANGE = 6
"""Pieces taken out, or products put in, by one change."""


class ChangeRoomArgs(ToolArgs):
    remove: list[int] = Field(
        default_factory=list,
        max_length=MAX_CHANGE,
        description="Room pieces to take out, by their card's place in the room.",
    )
    add: list[ProductReferenceSelector] = Field(
        default_factory=list,
        max_length=MAX_CHANGE,
        description="Products on screen to put in - a piece's options included.",
    )


def change_room_tool(schemas: ToolSchemas) -> ZoryTool[ChangeRoomArgs]:
    async def change(args: ChangeRoomArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        if any(piece < 1 for piece in args.remove):
            return ToolOutcome(status=ToolStatus.REFUSED, code="piece_not_found")
        products: list[int] = []
        for which in args.add:
            product = await resolve_product(services, which, work, context)
            if isinstance(product, ToolOutcome):
                return product
            products.append(product)
        outcome = await services.rooms.change(
            work.staged,
            context.retailer,
            remove_pieces=tuple(args.remove),
            add_products=tuple(products),
            allow_over_budget=False,
        )
        told = room_outcome(outcome)
        room = work.staged.room_project
        if outcome.code != "over_budget" or room is None or not products:
            return told
        bundle = outcome.bundle
        offer = SwapBudgetOfferState(
            added_piece=_added_piece(
                next(
                    (
                        line.product
                        for line in (bundle.lines if bundle is not None else ())
                        if line.product.product_id == products[0]
                    ),
                    None,
                )
            ),
            chosen_product_id=products[0],
            bundle_revision=room.bundle_revision,
            room_total=bundle.new_spend_total if bundle is not None else None,
            room_currency=bundle.currency if bundle is not None else None,
            removed_pieces=tuple(dict.fromkeys(args.remove)),
            added_product_ids=tuple(dict.fromkeys(products)),
        )
        return replace(
            told,
            facts={**(told.facts or {}), "needs_their_yes": True},
            state=work.staged.model_copy(update={"swap_budget_offer": offer}),
        )

    return ZoryTool(
        name="change_room",
        description=(
            "One change to the room: take pieces out and put products in together - "
            '"these two instead of that pair", a piece\'s options, several finishing '
            "touches at once. Every other piece stays as it is and the room is costed "
            "once. Over budget nothing changes: tell them the one new total and ask; "
            "their yes is accept_over_budget, which applies the whole change."
        ),
        args=ChangeRoomArgs,
        owners=DESIGNERS,
        handler=change,
    )


def add_to_room_tool(schemas: ToolSchemas) -> ZoryTool[AddToRoomArgs]:
    async def add(args: AddToRoomArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        product = await resolve_product(services, args.which, work, context)
        if isinstance(product, ToolOutcome):
            return product
        outcome = await services.rooms.add_product(
            work.staged, context.retailer, product, allow_over_budget=False
        )
        return _held(
            outcome, work, piece=None, product_id=product, rooms=context.services.room_pieces
        )

    return ZoryTool(
        name="add_to_room",
        description=(
            "Add a product on screen to the room package (not the cart). Over budget, "
            "nothing changes until they agree (accept_over_budget)."
        ),
        args=AddToRoomArgs,
        owners=DESIGNERS,
        handler=add,
    )


def show_room_tool(schemas: ToolSchemas) -> ZoryTool[NoArgs]:
    async def show(args: NoArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        services = context.services
        current = await services.rooms.current(work.staged, context.retailer)
        if current is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_room")
        return room_outcome(current)

    return ZoryTool(
        name="show_room",
        description="The room designed so far, on screen, with its pieces and total.",
        args=NoArgs,
        owners=DESIGNERS,
        handler=show,
    )


def design_tools(schemas: ToolSchemas) -> list[ZoryTool[Any]]:
    return [
        measure_fit_tool(schemas),
        design_notes_tool(schemas),
        cross_sell_advice_tool(schemas),
        design_room_tool(schemas),
        revise_piece_tool(schemas),
        piece_options_tool(schemas),
        swap_piece_tool(schemas),
        accept_over_budget_tool(schemas),
        decline_over_budget_tool(schemas),
        remove_piece_tool(schemas),
        piece_status_tool(schemas),
        room_additions_tool(schemas),
        add_to_room_tool(schemas),
        change_room_tool(schemas),
        show_room_tool(schemas),
    ]
