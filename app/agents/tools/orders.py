"""Faysal's tools for an order already placed (CLAUDE.md 38).

The facts are the main platform's, read as the shopper the gateway forwarded;
no tool argument can name an order id, a variant, a challenge or a request -
a line is its place on the order, and what the platform needs next is kept on
the session and shown to no model. Every change and every request to the
store's team is sent only on the customer's yes, after the agent has said what
will happen.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from pydantic import Field

from app.agents.context import ToolContext
from app.agents.payloads import OrderShown, ProductShown, SupportShown
from app.agents.tools.base import Handler, ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shopping import UNAVAILABLE, NoArgs, closer_look, focused
from app.agents.views import hidden_tracking, order_brief
from app.agents.work import ToolStatus, TurnWork
from app.core.exceptions import OrderRefusedError, OrdersUnavailableError
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.language import ReplyLanguage
from app.schemas.orders import (
    MAX_CONTACT_CHARS,
    MAX_NOTE_CHARS,
    MAX_ORDER_NUMBER_CHARS,
    MAX_REASON_CHARS,
    PROVE_IT_FIRST,
    ChangeMade,
    OrderChange,
    OrderRequest,
    OrderSummary,
    OrderSupportState,
    ReturnReason,
    in_short,
)
from app.services.agent_state import (
    forget_address,
    forget_entered_code,
    forget_reply_contact,
    hold_order_change,
    list_orders,
    record_seen,
    remember_order,
    settle_order_change,
)
from app.services.orders import OrderService, presentation

FAYSAL = frozenset({AgentPersona.FAYSAL})

# The store refused the new address itself: it is entered again in the form.
ADDRESS_REFUSED = frozenset({"invalid_address", "change_failed"})

# After this many searches in a row that found none, the store's contacts are offered.
EMPTY_SEARCHES_BEFORE_THE_STORE = 2

# The gateway's identities for a shopper who already proved who they are.
SIGNED_IN = frozenset({"signed_in", "phone_verified"})

MAX_LINES = 20
MAX_QUANTITY = 99

UNAVAILABLE_ORDERS = ToolOutcome(status=ToolStatus.REFUSED, code="orders_unavailable")
NO_ORDER = ToolOutcome(status=ToolStatus.REFUSED, code="no_order_on_record")
LOOK_IT_UP_FIRST = ToolOutcome(
    status=ToolStatus.REFUSED,
    code="no_order_on_record",
    facts={"next": "call my_orders (or look_up_order with its number), then this again"},
)
NOT_CONFIRMED = ToolOutcome(status=ToolStatus.REFUSED, code="needs_customer_yes")


# ── shared ────────────────────────────────────────────────────────────────────


def _ready(context: ToolContext) -> tuple[OrderService, Any] | ToolOutcome:
    """The order service and the shopper, or why neither can be used now."""
    if context.services.orders is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="orders_not_available_here")
    if context.shopper is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="sign_in_required")
    return context.services.orders, context.shopper


# What the agent cannot do for this order here - the platform or the store does
# not allow it, or the store could not be reached: the store's own contacts are
# drawn beneath the reply, so the shopper can take it up with the store.
STORE_TAKES_OVER = frozenset(
    {
        "change_not_allowed",
        "change_failed",
        "request_not_possible_for_this_order",
        "ticket_not_allowed",
        "store_unreachable",
    }
)


def _store_takes_over[A: ToolArgs](handler: Handler[A]) -> Handler[A]:
    """The handler, with the store's contacts drawn when it cannot help."""

    async def run(args: A, context: ToolContext, work: TurnWork) -> ToolOutcome:
        outcome = await handler(args, context, work)
        if outcome.status is not ToolStatus.REFUSED or outcome.code not in STORE_TAKES_OVER:
            return outcome
        return await _with_store_contacts(outcome, context)

    return run


async def _nothing_found(outcome: ToolOutcome, context: ToolContext) -> ToolOutcome:
    """A search for their orders that found none: the second time in a row, the
    store's contacts are drawn beside the card to try again."""
    record = outcome.state.order_support if outcome.state is not None else None
    if record is None or record.empty_searches < EMPTY_SEARCHES_BEFORE_THE_STORE:
        return outcome
    return await _with_store_contacts(outcome, context)


async def _with_store_contacts(outcome: ToolOutcome, context: ToolContext) -> ToolOutcome:
    """The outcome with the store's WhatsApp and email buttons drawn beside the
    reply, where the store set any."""
    support = context.services.support
    if support is None:
        return outcome
    offer = await support.offer(context.retailer, requested=True)
    if not offer.contacts.any:
        return outcome
    facts = {**(outcome.facts or {}), "store_contacts_shown_beneath": True}
    return replace(outcome, facts=facts, beside=SupportShown(support=offer))


def _refused(
    exc: OrderRefusedError,
    context: ToolContext,
    *,
    state: AgentStateV1 | None = None,
    **more: Any,
) -> ToolOutcome:
    """The platform's refusal, in its own words for the shopper."""
    words = exc.detail_arabic if context.language is ReplyLanguage.AR else exc.detail
    facts = {**more, **({"store_says": words} if words else {})}
    if exc.ways_in is not None:
        # What this store's platform supports, so the reply offers only those.
        facts["ways_in"] = list(exc.ways_in)
        facts.update(_no_sign_in(exc.store_sign_in))
    return ToolOutcome(status=ToolStatus.REFUSED, code=exc.refusal, facts=facts, state=state)


def _no_sign_in(offered: bool) -> dict[str, Any]:
    """`store_sign_in: False` where the store's platform gives no sign-in the
    widget can trust (Zid, Magento): the card beneath the reply offers none
    (app/agents/screen.py), and the reply never names signing in."""
    return {} if offered else {"store_sign_in": False}


def _record(state: AgentStateV1) -> OrderSupportState:
    return state.order_support or OrderSupportState()


def _short_of_stock(exc: OrderRefusedError, record: OrderSupportState) -> dict[str, Any]:
    """`not_enough_stock`'s lines as the model reads them: by their place on the
    order and title, never by the platform's id; nothing for another refusal."""
    if exc.refusal != "not_enough_stock" or record.order is None:
        return {}
    places = {
        line.variant_id: (place, line.title)
        for place, line in enumerate(record.order.items, start=1)
        if line.variant_id
    }
    lines = []
    for variant_id, in_order, more in exc.stock:
        if variant_id not in places:
            continue
        place, title = places[variant_id]
        lines.append(
            {
                "position": place,
                "title": title,
                "in_order": in_order,
                "more_available": more,
                "most_it_can_have": in_order + more,
            }
        )
    return {"not_enough_stock": lines} if lines else {}


async def _prove_it_first(
    service: OrderService, shopper: Any, context: ToolContext, work: TurnWork, asked: str
) -> ToolOutcome:
    """More than reading an order opened by its number alone: they sign in or
    verify first, and the card for it is drawn. One who has since done so has
    the order read again as theirs, with nothing changed yet."""
    record = _record(work.staged)
    if context.shopper_identity in SIGNED_IN and record.order is not None:
        try:
            again = await service.look_up(
                shopper, context.retailer, order_number=record.order.number, contact=None
            )
        except OrderRefusedError as exc:
            return _refused(exc, context)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        else:
            if not again.view_only:
                facts, state, payload = _show_order(
                    work.staged, again, record.orders_listed, context.language
                )
                return ToolOutcome(
                    facts={**facts, "nothing_done_yet_call_again": True},
                    state=state,
                    payload=payload,
                )
    return ToolOutcome(
        status=ToolStatus.REFUSED,
        code=PROVE_IT_FIRST,
        facts={
            "ways_in": list(record.ways_in),
            # A guest's card also signs in to the store (app/agents/screen.py),
            # where its platform gives one.
            "sign_in_button_shown": context.shopper_identity == "anonymous"
            and record.store_sign_in,
            **_no_sign_in(record.store_sign_in),
        },
        state=remember_order(
            work.staged,
            record.model_copy(update={"asked_before_proof": asked, "told_not_theirs": False}),
        ),
    )


def _settled(
    facts: Mapping[str, Any], status: object, change: OrderChange, work: TurnWork
) -> ToolOutcome:
    """A change the platform accepted: made, or - `status` "requested" - only
    asked of the store, which is never told as done."""
    told = {k: v for k, v in facts.items() if k not in ("done", "status")}
    if status == "requested":
        told.update(done=False, only_asked_the_store=True, nothing_changed_yet=True)
        state = settle_order_change(work.staged, made=change, asked_only=True)
    else:
        told["done"] = bool(facts.get("done", True))
        state = settle_order_change(work.staged, made=change)
    told["look_up_again_before_stating_status"] = True
    return ToolOutcome(facts=told, state=state)


def _show_order(
    state: AgentStateV1,
    record: OrderSupportState,
    listed: tuple[OrderSummary, ...],
    language: ReplyLanguage | None = None,
) -> tuple[dict[str, Any], AgentStateV1, OrderShown | None]:
    """An order just read: kept, told as the brief says it, drawn as a card. A
    change waiting on its code stays while it is the same order's."""
    before = _record(state)
    same = (
        before.order is not None
        and record.order is not None
        and before.order.number == record.order.number
    )
    kept = (
        {
            "pending_change": before.pending_change,
            "code_entered": before.code_entered,
            "address_on_file": before.address_on_file,
            "asked_of_store": before.asked_of_store,
            "changes_made": before.changes_made,
            "address_sent": before.address_sent,
            # Still only to read: what they asked for waits on.
            "asked_before_proof": before.asked_before_proof if record.view_only else None,
        }
        if same
        else {}
    )
    record = record.model_copy(
        update={"orders_listed": listed, "reply_on_file": before.reply_on_file, **kept}
    )
    state = remember_order(state, record)
    brief = order_brief(state)
    card = presentation(record, language)
    return (
        brief.model_dump(mode="json", exclude_none=True) if brief is not None else {},
        state,
        OrderShown(order=card) if card is not None else None,
    )


def _go_on_with(asked: str, number: str) -> dict[str, Any]:
    """What they asked for before proving the order theirs, now that it is."""
    return {
        "asked_before_they_proved_it": asked,
        "next": (
            f"they asked for {asked} on {number}: go on with it now - ask only for the yes or "
            "the detail it needs, never which order"
        ),
    }


class LineQuantity(ToolArgs):
    position: int = Field(ge=1, description="The line's place on the order, 1 = first.")
    quantity: int = Field(
        ge=0,
        le=MAX_QUANTITY,
        description=(
            "For an edit, how many of it the order should have (0 removes it); for a return or "
            "a request, how many it is about."
        ),
    )


def _lines(
    record: OrderSupportState, lines: list[LineQuantity]
) -> tuple[tuple[str, int], ...] | ToolOutcome:
    """Each named line as the platform's variant and a quantity, or the refusal."""
    if record.order is None:
        return NO_ORDER
    items = record.order.items
    chosen: list[tuple[str, int]] = []
    seen: set[int] = set()
    for line in lines:
        if line.position > len(items) or line.position in seen:
            return ToolOutcome(
                status=ToolStatus.REFUSED, code="no_such_line", facts={"lines_on_order": len(items)}
            )
        seen.add(line.position)
        variant = items[line.position - 1].variant_id
        if not variant:
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="line_cannot_be_named_to_the_store",
                facts={"position": line.position},
            )
        chosen.append((variant, line.quantity))
    return tuple(chosen)


# ── looking an order up ───────────────────────────────────────────────────────


class LookUpArgs(ToolArgs):
    order_number: str = Field(min_length=1, max_length=MAX_ORDER_NUMBER_CHARS)
    contact: str | None = Field(
        default=None,
        max_length=MAX_CONTACT_CHARS,
        description=(
            "The email or phone the order was placed with, only if the customer typed it. "
            "Never ask for it: the number alone shows the order to read."
        ),
    )


def look_up_tool(schemas: ToolSchemas) -> ZoryTool[LookUpArgs]:
    async def look_up(args: LookUpArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        try:
            record = await service.look_up(
                shopper, context.retailer, order_number=args.order_number, contact=args.contact
            )
        except OrderRefusedError as exc:
            if exc.refusal == "identity_required" and context.shopper_identity in SIGNED_IN:
                # Too many orders read by number here for now. Signed in already:
                # the card verifies an email or phone, never "sign in" again.
                return ToolOutcome(
                    status=ToolStatus.REFUSED,
                    code=PROVE_IT_FIRST,
                    facts={"ways_in": list(exc.ways_in or ()), "sign_in_button_shown": False},
                )
            return _refused(exc, context)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        before = _record(work.staged)
        facts, state, payload = _show_order(
            work.staged, record, before.orders_listed, context.language
        )
        if (
            before.asked_before_proof
            and not record.view_only
            and before.order is not None
            and record.order is not None
            and before.order.number == record.order.number
        ):
            facts = {**_go_on_with(before.asked_before_proof, record.order.number), **facts}
        return ToolOutcome(facts=facts, state=state, payload=payload)

    return ZoryTool(
        name="look_up_order",
        description=(
            "Read the customer's order live from the store: status, parcels and tracking, "
            "refunds, lines, what may be changed here and what the store's team can be asked. "
            "Call it at once, before anything else, whenever the customer gives an order number - "
            "guest or signed in - and ask nothing: the number alone is enough. Never ask for a "
            "number (use my_orders). view_only means they may "
            "read it and nothing more until they sign in or verify. identity_required means "
            "the card to sign in to the store (a guest) or to verify their email or phone is "
            "drawn beneath your reply - never sign-in for one already signed in or "
            "phone-verified. order_not_found: no order matched - where they gave a contact too, "
            "never say which of the two was wrong."
        ),
        args=LookUpArgs,
        owners=FAYSAL,
        handler=look_up,
    )


def my_orders_tool(schemas: ToolSchemas) -> ZoryTool[NoArgs]:
    async def my_orders(args: NoArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        try:
            mine = await service.my_orders(shopper, context.retailer)
        except OrderRefusedError as exc:
            if exc.refusal == "identity_required" and context.shopper_identity in SIGNED_IN:
                # Signed in, but their account proves no contact an order could be
                # found by - never "sign in" again. The card to verify the email
                # or phone it was placed with is drawn.
                return await _nothing_found(
                    ToolOutcome(
                        code="no_orders_on_record",
                        facts={
                            "orders_on_record": [],
                            "nothing_on_what_they_proved": True,
                            "ways_in": list(exc.ways_in or ()),
                        },
                        state=list_orders(work.staged, ()),
                    ),
                    context,
                )
            return _refused(exc, context)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        state = list_orders(work.staged, mine.orders)
        facts: dict[str, Any] = {"orders_on_record": [o.number for o in mine.orders]}
        if mine.tracking_hidden:
            facts["status_and_tracking"] = hidden_tracking(mine.store_sign_in)
        if told_apart := in_short(mine.orders):
            facts["orders_in_short"] = list(told_apart)
        # The order they could only read before proving who they are.
        read = _record(work.staged)
        waiting = read.order.number if read.order is not None and read.view_only else None
        if waiting is not None and mine.orders:
            if waiting in {o.number for o in mine.orders}:
                # Only this order is told: the others are not what they asked about.
                facts = (
                    _go_on_with(read.asked_before_proof, waiting)
                    if read.asked_before_proof
                    else {**facts, "next": f"they named {waiting}: it is shown, never ask which"}
                )
                if mine.order is None:
                    try:
                        theirs = await service.look_up(
                            shopper, context.retailer, order_number=waiting, contact=None
                        )
                    except OrderRefusedError as exc:
                        return _refused(exc, context)
                    except OrdersUnavailableError:
                        return UNAVAILABLE_ORDERS
                    mine = mine.model_copy(update={"order": theirs})
            elif read.asked_before_proof and not (
                read.told_not_theirs and read.orders_listed == mine.orders
            ):
                # Placed with another email or phone: that is told first, so the
                # code they entered never reads as refused, then the orders they
                # did place with it, with the card to try another or contact the
                # store.
                told = _record(state).model_copy(update={"told_not_theirs": True})
                return await _with_store_contacts(
                    ToolOutcome(
                        code=PROVE_IT_FIRST,
                        facts={
                            **facts,
                            "order_is_not_under_what_they_verified": waiting,
                            "ways_in": list(read.ways_in),
                            **_no_sign_in(read.store_sign_in),
                        },
                        state=remember_order(state, told),
                    ),
                    context,
                )
        if mine.order is not None:
            shown, state, payload = _show_order(state, mine.order, mine.orders, context.language)
            return ToolOutcome(facts={**facts, **shown}, state=state, payload=payload)
        if not mine.orders:
            # Nothing placed with what they proved: the card to verify another
            # email or phone is drawn beneath the reply.
            facts["ways_in"] = list(mine.ways_in)
            facts.update(_no_sign_in(mine.store_sign_in))
            if context.shopper_identity in SIGNED_IN:
                # Signed in or phone-verified, so a known contact of theirs was
                # actually searched - the reply says so before asking for another.
                facts["nothing_on_what_they_proved"] = True
        if mine.orders:
            return ToolOutcome(facts=facts, state=state)
        return await _nothing_found(
            ToolOutcome(code="no_orders_on_record", facts=facts, state=state), context
        )

    return ZoryTool(
        name="my_orders",
        description=(
            "The shopper's orders here without them naming one: the store is searched by the "
            "email or phone they proved (their account's, or verified with a code), plus the "
            "orders they proved here before. Call it first for ANY order question, a guest's "
            "included - except when they gave an order number: look_up_order - and when they "
            "type an email, a phone number or a code. One order is shown at once; several: "
            "offer them by number. identity_required, as a guest: the "
            "card beneath your reply offers to sign in to the store or to verify the email or "
            "phone the order was placed with - with store_sign_in false, only to verify: never "
            "name signing in. no_orders_on_record, already signed in or "
            "phone-verified: the same card without sign-in - never ask a signed-in shopper to "
            "sign in - only to verify the email or phone. nothing_on_what_they_proved true: say "
            "plainly, in that same short reply, that no orders were found for the email or "
            "phone already on record, before asking them to verify a different one - never "
            "silent about what was checked. Without it, reply in one short sentence naming what "
            "the card below offers. Never ask for the order number - it proves nobody. Empty "
            "ways_in: orders cannot be found here; offer contact_store. "
            "store_contacts_shown_beneath true (nothing found again): the card offers 'Try "
            "again' or 'Contact the store' - one short sentence saying nothing was found and "
            "they can try again or contact the store below; no chips."
        ),
        args=NoArgs,
        owners=FAYSAL,
        handler=my_orders,
    )


# ── a line's product ──────────────────────────────────────────────────────────


class LineArgs(ToolArgs):
    position: int = Field(ge=1, description="The line's place on the order, 1 = first.")


def ordered_product_tool(schemas: ToolSchemas) -> ZoryTool[LineArgs]:
    async def ordered_product(args: LineArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        order = _record(work.staged).order
        if order is None:
            return LOOK_IT_UP_FIRST
        if args.position > len(order.items):
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="no_such_line",
                facts={"lines_on_order": len(order.items)},
            )
        line = order.items[args.position - 1]
        warranty = {"warranty_until": line.warranty_until} if line.warranty_until else {}
        if line.product_id is None:
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="no_longer_sold_here",
                facts={"line": line.title, **warranty},
            )
        look = await closer_look(context.services, line.product_id, context)
        if look is None:
            return UNAVAILABLE
        facts, product = look
        return ToolOutcome(
            facts={**facts, "ordered_quantity": line.quantity, **warranty},
            state=focused(record_seen(work.staged, line.product_id), line.product_id),
            payload=ProductShown(product=product),
        )

    return ZoryTool(
        name="ordered_product_details",
        description=(
            "A line of the order as the store lists it today - its warranty, what the "
            "description says about assembly, care and materials - and puts it in focus, so "
            "'order it again' is sara's add (hand_back needs_shopping). no_order_on_record: look "
            "the order up first (my_orders), then call this again in the same turn. "
            "no_longer_sold_here: only the order's warranty_until and the store's documents "
            "(store_policy) remain."
        ),
        args=LineArgs,
        owners=FAYSAL,
        handler=ordered_product,
    )


# ── changing the order ────────────────────────────────────────────────────────


class ChangeArgs(ToolArgs):
    change: OrderChange
    customer_confirmed: bool = Field(
        description=(
            "True only after you told them exactly what will happen - made at once, or, where "
            "the brief's change_needs_code says so, a code emailed to the address on the "
            "order that they enter in the card - and they said yes. For edit, the new "
            "quantity they gave is their yes. Not needed for change_address."
        )
    )
    lines: list[LineQuantity] = Field(
        default_factory=list,
        max_length=MAX_LINES,
        description=(
            "For edit: each line's new quantity (0 removes). For return: how many of each go back."
        ),
    )
    reason: str | None = Field(
        default=None,
        min_length=3,
        max_length=MAX_REASON_CHARS,
        description="For return: why, in the customer's words.",
    )
    reason_code: ReturnReason | None = Field(
        default=None, description="For return: the nearest fixed reason."
    )


def change_tool(schemas: ToolSchemas) -> ZoryTool[ChangeArgs]:
    async def change(args: ChangeArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        record = _record(work.staged)
        if record.order is None:
            return NO_ORDER
        if record.view_only:
            return await _prove_it_first(service, shopper, context, work, args.change.value)
        if record.stale:
            return ToolOutcome(status=ToolStatus.REFUSED, code="order_changed_look_it_up_again")
        possible = list(record.changes_possible)
        if args.change.value not in possible:
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="change_not_allowed",
                facts={"changes_possible_here": possible, "only_the_store_can": True},
            )
        # A new address is confirmed by submitting its form: no yes is asked first.
        if not args.customer_confirmed and args.change is not OrderChange.CHANGE_ADDRESS:
            return NOT_CONFIRMED
        is_return = args.change is OrderChange.RETURN
        items: tuple[tuple[str, int], ...] = ()
        if args.change is OrderChange.EDIT or is_return:
            if not args.lines:
                return ToolOutcome(status=ToolStatus.REFUSED, code="lines_needed")
            named = _lines(record, args.lines)
            if isinstance(named, ToolOutcome):
                return named
            items = named
        if is_return and not args.reason:
            return ToolOutcome(status=ToolStatus.REFUSED, code="reason_needed")
        address = record.address_on_file
        if args.change is OrderChange.CHANGE_ADDRESS and address is None:
            # The address form is drawn beneath the reply; its answer comes back
            # with the next turn, never as words in the chat.
            return ToolOutcome(status=ToolStatus.REFUSED, code="address_needed")
        try:
            pending = await service.start_change(
                shopper,
                record,
                change=args.change,
                items=items,
                reason=args.reason if is_return else None,
                reason_code=(args.reason_code or "other") if is_return else None,
                address=(
                    address.model_dump(exclude_none=True)
                    if args.change is OrderChange.CHANGE_ADDRESS and address is not None
                    else None
                ),
            )
        except OrderRefusedError as exc:
            if args.change is OrderChange.CHANGE_ADDRESS and exc.refusal in ADDRESS_REFUSED:
                # Forgotten, and the form drawn again, so they can correct it.
                return _refused(
                    exc,
                    context,
                    state=forget_address(work.staged),
                    changes_possible_here=possible,
                    enter_again="address",
                )
            return _refused(
                exc, context, changes_possible_here=possible, **_short_of_stock(exc, record)
            )
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        facts: dict[str, Any] = {"change": pending.change.value}
        if pending.price is not None:
            facts["price"] = pending.price.model_dump(exclude_none=True)
        if isinstance(pending, ChangeMade):
            # Proved by a contact of their own: made now, no code.
            return _settled(facts, pending.status, pending.change, work)
        facts["code_sent_to"] = pending.sent_to
        if pending.expires_at is not None:
            facts["expires_at"] = pending.expires_at.isoformat()
        return ToolOutcome(facts=facts, state=hold_order_change(work.staged, pending))

    return ZoryTool(
        name="change_order",
        description=(
            "Make a change the order's changes_possible_here lists - cancel, change_address, "
            "edit (new quantities by line), return (lines, reason) - only after the customer "
            "said yes (customer_confirmed). On a view_only order call it as soon as they ask for "
            "any change, with no yes first: sign_in_or_verify_first means the card to do so is "
            "drawn beneath your reply; nothing_done_yet_call_again means they have, and the order "
            "is now read as theirs. For edit, the new quantity they gave is that yes: "
            "never ask again. change_address needs no yes: call it as soon as they "
            "ask, and again once address_on_file - submitting the form is their yes. done: it is "
            "made (a signed-in or phone-verified shopper whose contact is the order's needs no "
            "code). only_asked_the_store: nothing is changed yet - say the request was sent to "
            "the store, which makes the change itself; never that it is changed. Otherwise the "
            "store emails a code to the address on the order (code_sent_to) "
            "and a card for it is drawn beneath your reply: tell them to enter it there. "
            "address_needed: a form for the new address is drawn beneath your reply; ask them in "
            "one short sentence to fill it in, never to type it. "
            "not_enough_stock: nothing changed; each line in not_enough_stock says how many more "
            "the store has (more_available). 0: say no more are in stock, so its quantity stays "
            "as it is. More than 0: say only that many more are in stock and offer to add them - "
            "a button for it is drawn beneath your reply. Never offer the store's team for it. "
            "A return is "
            "a request the store approves. An exchange, or a change not listed, is the store's "
            "team: contact_store."
        ),
        args=ChangeArgs,
        owners=FAYSAL,
        handler=_store_takes_over(change),
    )


def confirm_change_tool(schemas: ToolSchemas) -> ZoryTool[NoArgs]:
    async def confirm(args: NoArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        record = _record(work.staged)
        pending = record.pending_change
        if pending is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_change_waiting")
        if record.code_entered is None:
            # The code card is beneath every reply while the change waits.
            return ToolOutcome(status=ToolStatus.REFUSED, code="code_not_entered_yet")
        try:
            facts = await service.confirm_change(shopper, pending, code=record.code_entered)
        except OrderRefusedError as exc:
            dead = exc.refusal in (
                "code_expired",
                "too_many_code_attempts",
                "change_request_not_found",
            )
            state = (
                settle_order_change(work.staged)
                if dead or exc.refusal == "not_enough_stock"
                else forget_entered_code(work.staged)
            )
            return _refused(exc, context, state=state, **_short_of_stock(exc, record))
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        return _settled(facts, facts.get("status"), pending.change, work)

    return ZoryTool(
        name="confirm_order_change",
        description=(
            "Give the store the code the customer entered in the code card for the change "
            "waiting on it (the brief's pending order_change says code_entered). done: the "
            "change is made. only_asked_the_store: it was only sent to the store as a request, "
            "nothing is changed yet - never say it is. "
            "code_incorrect: ask them to enter it again in the card; code_expired: start the "
            "change again. not_enough_stock: as change_order says. "
            "Look the order up again before stating its status."
        ),
        args=NoArgs,
        owners=FAYSAL,
        handler=_store_takes_over(confirm),
    )


# ── asking the store's team ───────────────────────────────────────────────────


class RequestArgs(ToolArgs):
    kind: OrderRequest
    note: str = Field(
        min_length=3, max_length=MAX_NOTE_CHARS, description="What happened, in their words."
    )
    customer_confirmed: bool = Field(
        description="True only after you said it goes to the store's team and they said yes."
    )
    lines: list[LineQuantity] = Field(
        default_factory=list,
        max_length=MAX_LINES,
        description="The lines it is about, where it is about some.",
    )
    preferred_date: str | None = Field(
        default=None,
        description="For delivery_date or installation: the date they would like, YYYY-MM-DD.",
    )


def request_tool(schemas: ToolSchemas) -> ZoryTool[RequestArgs]:
    async def request(args: RequestArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        record = _record(work.staged)
        if record.order is None:
            return NO_ORDER
        if record.view_only:
            return await _prove_it_first(service, shopper, context, work, args.kind.value)
        if args.kind.value not in record.support:
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="request_not_possible_for_this_order",
                facts={"requests_to_the_store": list(record.support)},
            )
        if not args.customer_confirmed:
            return NOT_CONFIRMED
        reply = record.reply_on_file
        if reply is None:
            # The reply-contact form is drawn beneath the reply; its answer
            # comes back with the next turn, never as words in the chat.
            return ToolOutcome(status=ToolStatus.REFUSED, code="reply_contact_needed")
        items: tuple[tuple[str, int], ...] = ()
        if args.lines:
            named = _lines(record, args.lines)
            if isinstance(named, ToolOutcome):
                return named
            items = named
        try:
            answer = await service.send_request(
                shopper,
                record,
                kind=args.kind,
                note=args.note,
                reply_channel=reply.channel,
                reply_contact=reply.contact,
                items=items,
                preferred_date=args.preferred_date,
                session_id=context.session_id,
            )
        except OrderRefusedError as exc:
            if exc.refusal == "invalid_contact":
                # Forgotten, and the form drawn again, so they can correct it.
                return _refused(
                    exc,
                    context,
                    state=forget_reply_contact(work.staged),
                    requests_to_the_store=list(record.support),
                    enter_again="reply_contact",
                )
            return _refused(exc, context, requests_to_the_store=list(record.support))
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        arabic = context.language is ReplyLanguage.AR
        tell_them = answer.get("message_arabic" if arabic else "message") or answer.get("message")
        facts: dict[str, Any] = {"sent": bool(answer.get("sent")), "kind": args.kind.value}
        if isinstance(tell_them, str) and tell_them:
            facts["tell_them"] = tell_them
        link = answer.get("fallback_url")
        if isinstance(link, str) and link:
            facts["link_for_them"] = link
        return ToolOutcome(facts=facts, state=forget_reply_contact(work.staged))

    return ZoryTool(
        name="ask_store_about_order",
        description=(
            "Send a request only the store's people can settle - delivery_date, damaged, "
            "missing, warranty_claim, replacement_parts, installation - to the store's support "
            "team with the order, only for a kind requests_to_the_store lists and only after "
            "the customer said yes (customer_confirmed). On a view_only order call it at once: "
            "sign_in_or_verify_first draws the card to do so beneath your reply. "
            "Gather what happened, which lines and "
            "the date where it applies. reply_contact_needed: a form asking where the store "
            "should reply is drawn beneath your reply; ask them to fill it in, never to type "
            "a number or email. Then say exactly what tell_them says, or give link_for_them; "
            "never more."
        ),
        args=RequestArgs,
        owners=FAYSAL,
        handler=_store_takes_over(request),
    )


def order_tools(schemas: ToolSchemas) -> list[ZoryTool[Any]]:
    return [
        look_up_tool(schemas),
        my_orders_tool(schemas),
        ordered_product_tool(schemas),
        change_tool(schemas),
        confirm_change_tool(schemas),
        request_tool(schemas),
    ]
