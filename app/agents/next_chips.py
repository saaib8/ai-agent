"""The chips code draws for the next step, never the reply's: the room to
design around a piece (CLAUDE.md 10.3), and what follows a picture of a piece
already in the cart (2026-12-29)."""

from __future__ import annotations

from collections.abc import Sequence

from app.agents.payloads import GridChip
from app.agents.services import AgentServices
from app.schemas.agent_state import AgentStateV1, GoalKind, GoalStatus
from app.schemas.product import ProductCandidate
from app.schemas.retailer import RetailerCatalogCapabilities
from app.services.agent_state import room_of_pick
from app.services.room_cart import current_room_products, is_this_room, room_in_cart, room_words
from app.taxonomy.words import customer_words


def picture_chips(
    services: AgentServices,
    capabilities: RetailerCatalogCapabilities | None,
    piece: ProductCandidate,
    head: ProductCandidate,
    state: AgentStateV1,
    in_cart: Sequence[ProductCandidate],
) -> tuple[GridChip, ...]:
    """Beside a picture of a piece already in the cart, in place of the reply's
    chips (2026-12-29): the room to design around it where it can start one,
    what goes with it where suggestions are set up, and their cart - never
    adding it again, which a chip the reply wrote could offer."""
    kind = piece.commerce.subcategory
    if kind is None:
        return ()
    name, name_ar = customer_words(kind), services.taxonomy.arabic(kind)
    matching = (
        (GridChip(offers="matching", name=name, name_ar=name_ar),)
        if services.companion_search is not None
        else ()
    )
    return (
        *room_to_design(services, piece, head, state, in_cart, capabilities),
        *matching,
        GridChip(offers="cart", name=name, name_ar=name_ar),
    )


def room_to_design(
    services: AgentServices,
    anchor: ProductCandidate,
    head: ProductCandidate,
    state: AgentStateV1,
    in_cart: Sequence[ProductCandidate],
    capabilities: RetailerCatalogCapabilities | None = None,
) -> tuple[GridChip, ...]:
    """The room a design would be of, offered beside the grid.

    It starts from a piece that grows a room or belongs to one
    (`room_pieces_v1.yaml` `grows_a_room`, `one_room`): the piece added, the
    piece it was chosen beside, else such a piece in the cart that no finished
    room holds. The room is named only from a fact - a bed is a bedroom's, a
    sofa the customer placed is that room's; a sofa nobody placed names none
    ("Design a room around it"); pieces of different or unknown rooms together
    (a bed and a sofa) name none either ("Design a room") and the designer asks
    which. Hidden while a goal is still being chosen, when the room is the
    one already designed or in the cart - designing it again would replace
    their design - and when the store stocks none of one of the room's
    must-haves (`must_have`: an office with no desks). A room only noted (its
    size) hides nothing.
    """
    rooms = services.room_pieces
    if rooms is None:
        return ()
    if any(g.status is GoalStatus.OPEN and g.kind is not GoalKind.ROOM for g in state.goals):
        return ()
    designed = state.room_project
    designed_here = designed is not None and bool(designed.bundle_items or designed.in_cart)
    # Pieces whose room is settled - a finished room's, the designed room's -
    # never make a new room ambiguous.
    settled = {pid for done in state.finished_rooms for pid in done.product_ids}
    if designed is not None and designed_here:
        settled |= {line.product_id for line in designed.bundle_items}
        settled |= current_room_products(state)

    def starts(piece: ProductCandidate) -> bool:
        kind = piece.commerce.subcategory
        return kind in rooms.grows_a_room or rooms.one_room(kind) is not None

    # A piece that grows a room (the bed) leads one that only belongs to one
    # (the mattress chosen beside it).
    picked = sorted(
        (p for p in dict.fromkeys((anchor, head)) if starts(p)),
        key=lambda p: p.commerce.subcategory not in rooms.grows_a_room,
    )
    if not picked:
        picked = [p for p in reversed(in_cart) if p.product_id not in settled and starts(p)][:1]
    if not picked:
        return ()
    starter = picked[0]
    starters = {
        p.product_id: p
        for p in (*picked, *in_cart)
        if (p.product_id not in settled or p in picked) and starts(p)
    }
    found = {pid: _room_of(services, state, p) for pid, p in starters.items()}
    room = found.get(starter.product_id)
    others = {r for pid, r in found.items() if pid != starter.product_id}
    kind = starter.commerce.subcategory or ""
    name, name_ar = customer_words(kind), services.taxonomy.arabic(kind)
    if others - {room}:
        # Pieces for another room, or of no known room, beside this one's:
        # which room is asked first.
        return (GridChip(offers="a_room", name=name, name_ar=name_ar),)
    same_room = designed is not None and (
        room is None or is_this_room(room, designed.room_type, designed.room_kind)
    )
    if designed_here and same_room:
        # The room on record is designed: an unplaced piece may well be for
        # it, and the same room again would replace it.
        return ()
    if capabilities is not None and rooms.missing(
        room, lambda k: _stocked(services, capabilities, k)
    ):
        return ()
    return (GridChip(offers="whole_room", name=name, name_ar=name_ar, room=room),)


def _stocked(services: AgentServices, capabilities: RetailerCatalogCapabilities, kind: str) -> bool:
    family = services.taxonomy.category_of(kind)
    return family is not None and bool(capabilities.product_count(family, kind))


def _room_of(services: AgentServices, state: AgentStateV1, piece: ProductCandidate) -> str | None:
    """A cart piece's room, known only from a fact (CLAUDE.md 36): the room it
    was placed in, the designed room in the cart it belongs to, a finished
    room, or the one room its kind belongs to."""
    rooms = services.room_pieces
    placed = room_of_pick(state, piece.product_id)
    if placed:
        return placed
    in_cart_room = room_in_cart(state)
    if in_cart_room is not None and piece.product_id in current_room_products(state):
        return room_words(in_cart_room)
    return rooms.one_room(piece.commerce.subcategory) if rooms is not None else None
