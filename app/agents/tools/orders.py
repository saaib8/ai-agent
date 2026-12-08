"""Faysal's tools for an order already placed (CLAUDE.md 38).

The facts are the main platform's, read as the shopper the gateway forwarded;
no tool argument can name an order id, a variant, a challenge or a request -
a line is its place on the order, and what the platform needs next is kept on
the session and shown to no model. Every change and every request to the
store's team is sent only on the customer's yes, after the agent has said what
will happen.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from app.agents.context import ToolContext
from app.agents.payloads import OrderShown, ProductShown
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shopping import UNAVAILABLE, NoArgs, closer_look, focused
from app.agents.views import order_brief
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
    ChangeMade,
    OrderChange,
    OrderRequest,
    OrderSummary,
    OrderSupportState,
    ReturnReason,
)
from app.services.agent_state import (
    hold_order_change,
    hold_phone_check,
    list_orders,
    remember_order,
    settle_order_change,
    settle_phone_check,
)
from app.services.orders import OrderService, presentation

FAYSAL = frozenset({AgentPersona.FAYSAL})

MAX_LINES = 20
MAX_QUANTITY = 99

UNAVAILABLE_ORDERS = ToolOutcome(status=ToolStatus.REFUSED, code="orders_unavailable")
NO_ORDER = ToolOutcome(status=ToolStatus.REFUSED, code="no_order_on_record")
NOT_CONFIRMED = ToolOutcome(status=ToolStatus.REFUSED, code="needs_customer_yes")


# ── shared ────────────────────────────────────────────────────────────────────


def _ready(context: ToolContext) -> tuple[OrderService, Any] | ToolOutcome:
    """The order service and the shopper, or why neither can be used now."""
    if context.services.orders is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="orders_not_available_here")
    if context.shopper is None:
        return ToolOutcome(status=ToolStatus.REFUSED, code="sign_in_required")
    return context.services.orders, context.shopper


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
    return ToolOutcome(status=ToolStatus.REFUSED, code=exc.refusal, facts=facts, state=state)


def _record(state: AgentStateV1) -> OrderSupportState:
    return state.order_support or OrderSupportState()


def _show_order(
    state: AgentStateV1, record: OrderSupportState, listed: tuple[OrderSummary, ...]
) -> tuple[dict[str, Any], AgentStateV1, OrderShown | None]:
    """An order just read: kept, told as the brief says it, drawn as a card.
    A phone check still waiting stays; a change waiting on its code stays
    while it is the same order's."""
    before = _record(state)
    same = (
        before.order is not None
        and record.order is not None
        and before.order.number == record.order.number
    )
    record = record.model_copy(
        update={
            "orders_listed": listed,
            "phone_check": before.phone_check,
            "pending_change": before.pending_change if same else None,
        }
    )
    state = remember_order(state, record)
    brief = order_brief(state)
    card = presentation(record)
    return (
        brief.model_dump(mode="json", exclude_none=True) if brief is not None else {},
        state,
        OrderShown(order=card) if card is not None else None,
    )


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
            "The email or phone the order was placed with, as the customer typed it. Needed "
            "from an anonymous shopper with nothing verified; a signed-in or phone-verified "
            "one, or an order they proved before, needs only the number."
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
            return _refused(exc, context)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        facts, state, payload = _show_order(work.staged, record, _record(work.staged).orders_listed)
        return ToolOutcome(facts=facts, state=state, payload=payload)

    return ZoryTool(
        name="look_up_order",
        description=(
            "Read the customer's order live from the store: status, parcels and tracking, "
            "refunds, lines, what may be changed here and what the store's team can be asked. "
            "An anonymous shopper with nothing verified must give the email or phone the order "
            "was placed with; identity_required means they must sign in to the store (the "
            "button is drawn for them) or verify_phone_for_orders first. order_not_found: no "
            "order matched - never say which of the two was wrong."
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
            return _refused(exc, context)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        state = list_orders(work.staged, mine.orders)
        facts: dict[str, Any] = {"orders_on_record": [o.number for o in mine.orders]}
        if mine.order is not None:
            shown, state, payload = _show_order(state, mine.order, mine.orders)
            return ToolOutcome(facts={**facts, **shown}, state=state, payload=payload)
        return ToolOutcome(
            code=None if mine.orders else "no_orders_on_record", facts=facts, state=state
        )

    return ZoryTool(
        name="my_orders",
        description=(
            "The shopper's orders here without them naming one: the store is searched by the "
            "email or phone of their account or their verified phone, plus the orders they "
            "proved here before. Call it first for a signed-in or phone-verified shopper. One "
            "order is shown at once; several: offer them by number; no_orders_on_record: ask "
            "for the order number and the email or phone the order was placed with."
        ),
        args=NoArgs,
        owners=FAYSAL,
        handler=my_orders,
    )


# ── proving a phone ───────────────────────────────────────────────────────────


class PhoneArgs(ToolArgs):
    phone: str = Field(
        min_length=7,
        max_length=32,
        description="The phone with its country code, as the customer typed it (+966 5x xxx xxxx).",
    )


def verify_phone_tool(schemas: ToolSchemas) -> ZoryTool[PhoneArgs]:
    async def verify_phone(args: PhoneArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        try:
            pending = await service.start_phone_check(shopper, phone=args.phone)
        except OrderRefusedError as exc:
            return _refused(exc, context)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        facts: dict[str, Any] = {"code_sent_to": pending.sent_to}
        if pending.expires_at is not None:
            facts["expires_at"] = pending.expires_at.isoformat()
        return ToolOutcome(facts=facts, state=hold_phone_check(work.staged, pending))

    return ZoryTool(
        name="verify_phone_for_orders",
        description=(
            "Send a one-time code to the phone the customer says their orders were placed "
            "with, so an anonymous shopper can see them without signing in. Then ask for the "
            "code and call confirm_phone_code. Never type a code yourself."
        ),
        args=PhoneArgs,
        owners=FAYSAL,
        handler=verify_phone,
    )


class CodeArgs(ToolArgs):
    code: str = Field(min_length=4, max_length=12, description="The code as the customer typed it.")


def confirm_phone_tool(schemas: ToolSchemas) -> ZoryTool[CodeArgs]:
    async def confirm_phone(args: CodeArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        pending = _record(work.staged).phone_check
        if pending is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_code_was_sent")
        try:
            verified = await service.verify_phone(
                shopper, context.retailer, challenge_id=pending.challenge_id, code=args.code
            )
        except OrderRefusedError as exc:
            # A wrong code keeps the check open for another try; a dead one does not.
            dead = exc.refusal != "code_incorrect"
            return _refused(exc, context, state=settle_phone_check(work.staged) if dead else None)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        state = list_orders(settle_phone_check(work.staged), verified.orders)
        facts: dict[str, Any] = {
            "phone_verified": True,
            "orders_placed_with_it": [
                o.model_dump(mode="json", exclude_none=True) for o in verified.orders
            ],
        }
        if verified.store_unavailable is not None:
            # Verified, but the store could not be read for the orders: the
            # code is spent, so never "try the code again" - a lookup by
            # number will work once the store answers.
            return ToolOutcome(
                code="phone_verified_but_store_unreachable",
                facts={**facts, "store_answer": verified.store_unavailable},
                state=state,
            )
        if verified.order is not None:
            # One order: it is the one they mean, read with the same call.
            shown, state, payload = _show_order(state, verified.order, verified.orders)
            return ToolOutcome(facts={**facts, **shown}, state=state, payload=payload)
        return ToolOutcome(
            code=None if verified.orders else "no_orders_with_this_phone", facts=facts, state=state
        )

    return ZoryTool(
        name="confirm_phone_code",
        description=(
            "Check the code the customer typed. Right, the phone is theirs: the orders placed "
            "with it come back (one order is shown at once; several: ask which). "
            "code_incorrect: ask again; code_expired or too_many_code_attempts: offer a new code. "
            "phone_verified_but_store_unreachable: the phone is verified and the code is spent - "
            "never ask for it again; say the store could not be reached for the orders and offer "
            "to look one up by its number shortly."
        ),
        args=CodeArgs,
        owners=FAYSAL,
        handler=confirm_phone,
    )


# ── a line's product ──────────────────────────────────────────────────────────


class LineArgs(ToolArgs):
    position: int = Field(ge=1, description="The line's place on the order, 1 = first.")


def ordered_product_tool(schemas: ToolSchemas) -> ZoryTool[LineArgs]:
    async def ordered_product(args: LineArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        order = _record(work.staged).order
        if order is None:
            return NO_ORDER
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
            state=focused(work.staged, line.product_id),
            payload=ProductShown(product=product),
        )

    return ZoryTool(
        name="ordered_product_details",
        description=(
            "A line of the order as the store lists it today - its warranty, what the "
            "description says about assembly, care and materials - and puts it in focus, so "
            "'order it again' is sara's add (hand_back needs_shopping). no_longer_sold_here: "
            "only the order's warranty_until and the store's documents (store_policy) remain."
        ),
        args=LineArgs,
        owners=FAYSAL,
        handler=ordered_product,
    )


# ── changing the order ────────────────────────────────────────────────────────


class NewAddress(ToolArgs):
    address1: str = Field(min_length=1, max_length=255, description="Street and number.")
    city: str = Field(min_length=1, max_length=255)
    country_code: str = Field(min_length=2, max_length=2, description="Two letters, e.g. SA.")
    address2: str | None = Field(default=None, max_length=255)
    province_code: str | None = Field(default=None, max_length=10)
    zip: str | None = Field(default=None, max_length=20, description="Postal code, where used.")
    first_name: str | None = Field(default=None, max_length=255)
    last_name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=30)


class ChangeArgs(ToolArgs):
    change: OrderChange
    customer_confirmed: bool = Field(
        description=(
            "True only after you told them exactly what will happen - a code goes to the "
            "email on the order, and the change is made once they give it here - and they "
            "said yes."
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
    address: NewAddress | None = Field(
        default=None, description="For change_address: the new address."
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
        if record.stale:
            return ToolOutcome(status=ToolStatus.REFUSED, code="order_changed_look_it_up_again")
        possible = list(record.changes_possible)
        if args.change.value not in possible:
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="change_not_allowed",
                facts={"changes_possible_here": possible, "only_the_store_can": True},
            )
        if not args.customer_confirmed:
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
        if args.change is OrderChange.CHANGE_ADDRESS and args.address is None:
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
                    {k: v for k, v in args.address.model_dump().items() if v}
                    if args.address is not None
                    else None
                ),
            )
        except OrderRefusedError as exc:
            return _refused(exc, context, changes_possible_here=possible)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        facts: dict[str, Any] = {"change": pending.change.value}
        if pending.price is not None:
            facts["price"] = pending.price.model_dump(exclude_none=True)
        if isinstance(pending, ChangeMade):
            # Proved by a contact of their own: made now, no code.
            facts.update(done=True, look_up_again_before_stating_status=True)
            if pending.status is not None:
                facts["status"] = pending.status
            return ToolOutcome(facts=facts, state=settle_order_change(work.staged, made=True))
        facts["code_sent_to"] = pending.sent_to
        if pending.expires_at is not None:
            facts["expires_at"] = pending.expires_at.isoformat()
        return ToolOutcome(facts=facts, state=hold_order_change(work.staged, pending))

    return ZoryTool(
        name="change_order",
        description=(
            "Make a change the order's changes_possible_here lists - cancel, change_address, "
            "edit (new quantities by line), return (lines, reason) - only after the customer "
            "said yes (customer_confirmed). done: it is made (a signed-in or phone-verified "
            "shopper whose contact is the order's needs no code). Otherwise the store emails a "
            "code to the address on the order (code_sent_to): ask for it and call "
            "confirm_order_change. A return is a request the store approves. An exchange, or a "
            "change not listed, is the store's team: contact_store."
        ),
        args=ChangeArgs,
        owners=FAYSAL,
        handler=change,
    )


def confirm_change_tool(schemas: ToolSchemas) -> ZoryTool[CodeArgs]:
    async def confirm(args: CodeArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        ready = _ready(context)
        if isinstance(ready, ToolOutcome):
            return ready
        service, shopper = ready
        pending = _record(work.staged).pending_change
        if pending is None:
            return ToolOutcome(status=ToolStatus.REFUSED, code="no_change_waiting")
        try:
            facts = await service.confirm_change(shopper, pending, code=args.code)
        except OrderRefusedError as exc:
            dead = exc.refusal in (
                "code_expired",
                "too_many_code_attempts",
                "change_request_not_found",
            )
            state = settle_order_change(work.staged, made=False) if dead else None
            return _refused(exc, context, state=state)
        except OrdersUnavailableError:
            return UNAVAILABLE_ORDERS
        return ToolOutcome(
            facts={**facts, "look_up_again_before_stating_status": True},
            state=settle_order_change(work.staged, made=True),
        )

    return ZoryTool(
        name="confirm_order_change",
        description=(
            "Give the store the code the customer received for the change waiting on it. done: "
            "the change is made (a return: status requested, the store approves or declines). "
            "code_incorrect: ask again; code_expired: start the change again. Look the order up "
            "again before stating its status."
        ),
        args=CodeArgs,
        owners=FAYSAL,
        handler=confirm,
    )


# ── asking the store's team ───────────────────────────────────────────────────


class RequestArgs(ToolArgs):
    kind: OrderRequest
    note: str = Field(
        min_length=3, max_length=MAX_NOTE_CHARS, description="What happened, in their words."
    )
    reply_channel: Literal["whatsapp", "email"]
    reply_contact: str = Field(
        min_length=3,
        max_length=MAX_CONTACT_CHARS,
        description=(
            "Their WhatsApp number with country code, or their email, for the store to answer."
        ),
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
        if args.kind.value not in record.support:
            return ToolOutcome(
                status=ToolStatus.REFUSED,
                code="request_not_possible_for_this_order",
                facts={"requests_to_the_store": list(record.support)},
            )
        if not args.customer_confirmed:
            return NOT_CONFIRMED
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
                reply_channel=args.reply_channel,
                reply_contact=args.reply_contact,
                items=items,
                preferred_date=args.preferred_date,
                session_id=context.session_id,
            )
        except OrderRefusedError as exc:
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
        return ToolOutcome(facts=facts)

    return ZoryTool(
        name="ask_store_about_order",
        description=(
            "Send a request only the store's people can settle - delivery_date, damaged, "
            "missing, warranty_claim, replacement_parts, installation - to the store's support "
            "team with the order, only for a kind requests_to_the_store lists and only after "
            "the customer said yes (customer_confirmed). Gather what happened, which lines, the "
            "date where it applies and where the store should answer first. Then say exactly "
            "what tell_them says, or give link_for_them; never more."
        ),
        args=RequestArgs,
        owners=FAYSAL,
        handler=request,
    )


def order_tools(schemas: ToolSchemas) -> list[ZoryTool[Any]]:
    return [
        look_up_tool(schemas),
        my_orders_tool(schemas),
        verify_phone_tool(schemas),
        confirm_phone_tool(schemas),
        ordered_product_tool(schemas),
        change_tool(schemas),
        confirm_change_tool(schemas),
        request_tool(schemas),
    ]
