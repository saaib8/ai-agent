"""A shopper's own order after purchase: the platform's answers become typed
records, Faysal's tools keep every rule, and the brief says who the shopper is
(CLAUDE.md 38)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
from app.agents.context import ToolContext
from app.agents.payloads import OrderShown, ProductShown
from app.agents.screen_actions import tap_of
from app.agents.tools.base import ToolOutcome, ZoryTool
from app.agents.tools.orders import (
    ChangeArgs,
    LineArgs,
    LineQuantity,
    LookUpArgs,
    RequestArgs,
    change_tool,
    confirm_change_tool,
    look_up_tool,
    my_orders_tool,
    ordered_product_tool,
    request_tool,
)
from app.agents.tools.shopping import NoArgs
from app.agents.views import TRACKING_HIDDEN, TRACKING_HIDDEN_VERIFY, order_brief, session_brief
from app.agents.work import ToolStatus, TurnWork
from app.core.config import StoreOrdersSettings
from app.core.exceptions import OrderRefusedError, OrdersUnavailableError
from app.integrations.zory_orders import ZoryOrdersClient
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.chat import ChatRequest
from app.schemas.furniture_finder import ShopperCredentials
from app.schemas.language import ReplyLanguage
from app.schemas.orders import (
    AddressField,
    AddressSent,
    NationalAddress,
    NewAddress,
    OrderAction,
    OrderChange,
    OrderLine,
    OrderRequest,
    OrderSummary,
    OrderSupportState,
    PendingOrderChange,
    ReadOrder,
    ReplyContact,
)
from app.schemas.retailer import RetailerContext
from app.services.agent_state import file_order_action, hold_order_change, remember_order
from app.services.orders import OrderService, presentation
from pydantic import BaseModel, SecretStr

from tests.unit.agents.fakes import CONTEXT, FakeHydration, _state, agent_services, tool_context

SHOPPER = ShopperCredentials(token=SecretStr("widget-token"), widget_key="ai-agent")
SCHEMAS = cast(Any, None)

SOFA_LINE = {
    "title": "Oslo Sofa",
    "variant": "Grey",
    "variant_id": "4401",
    "quantity": 1,
    "image_url": "https://cdn/sofa.jpg",
    "product": "0b6c-uuid",
    "available": True,
    "warranty_months": 12,
    "warranty_until": "2027-01-31",
}
CUSHION_LINE = {
    "title": "Cushion",
    "variant": None,
    "variant_id": None,
    "quantity": 2,
    "product": None,
    "available": False,
}
PARCEL = {
    "status": "in_transit",
    "carrier": "Aramex",
    "tracking_number": "123456",
    "tracking_url": "https://aramex.test/123456",
    "estimated_delivery_at": "2026-02-05T00:00:00+00:00",
}
PLATFORM_ORDER: dict[str, Any] = {
    "order": {
        "number": "#1052",
        "placed_at": "2026-01-31T10:00:00+00:00",
        "status": "shipped",
        "payment_status": "paid",
        "total": "1500.00",
        "currency": "SAR",
        "items": [SOFA_LINE, CUSHION_LINE],
        "shipments": [PARCEL],
        "refunds": [],
    },
    "can": {
        "cancel": True,
        "change_address": False,
        "edit": False,
        "return": True,
        "exchange": False,
    },
    "support": ["delivery_date", "damaged", "missing"],
}


class FakeRepository:
    def __init__(self, known: dict[str, int] | None = None) -> None:
        self.known = known if known is not None else {"0b6c-uuid": 10}
        self.asked: list[list[str]] = []

    async def ids_for_public_ids(self, public_ids: Any, context: RetailerContext) -> dict[str, int]:
        self.asked.append(list(public_ids))
        return {k: v for k, v in self.known.items() if k in public_ids}


class FakeClient:
    """The platform as the service sees it: canned answers, or a refusal."""

    def __init__(self, **answers: Any) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def _answer(self, step: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((step, body))
        answer = self.answers.get(step)
        if isinstance(answer, Exception):
            raise answer
        return cast(dict[str, Any], answer if answer is not None else {})

    async def lookup(
        self, shopper: Any, *, order_number: str, contact: str | None
    ) -> dict[str, Any]:
        return await self._answer("lookup", {"order_number": order_number, "contact": contact})

    async def mine(self, shopper: Any) -> dict[str, Any]:
        return await self._answer("mine", {})

    async def start_change(self, shopper: Any, body: dict[str, Any]) -> dict[str, Any]:
        return await self._answer("change", body)

    async def confirm_change(self, shopper: Any, *, request_id: str, code: str) -> dict[str, Any]:
        return await self._answer("confirm", {"request_id": request_id, "code": code})

    async def ticket(self, shopper: Any, body: dict[str, Any]) -> dict[str, Any]:
        return await self._answer("ticket", body)


def _service(client: FakeClient, repository: FakeRepository | None = None) -> OrderService:
    return OrderService(cast(Any, client), cast(Any, repository or FakeRepository()))


def refusal(code: str, detail: str = "No.", arabic: str = "لا.") -> OrderRefusedError:
    return OrderRefusedError(refusal=code, detail=detail, detail_arabic=arabic, status=404)


async def _record(client: FakeClient | None = None) -> OrderSupportState:
    service = _service(client or FakeClient(lookup=PLATFORM_ORDER))
    return await service.look_up(SHOPPER, CONTEXT, order_number="1052", contact="ali@example.com")


def _dump(model: BaseModel) -> str:
    return json.dumps(model.model_dump(mode="json"), ensure_ascii=False)


# ── the service ─────────────────────────────────────────────────────────────


async def test_the_platforms_order_becomes_a_record_tied_to_our_catalog() -> None:
    repository = FakeRepository()
    service = _service(FakeClient(lookup=PLATFORM_ORDER), repository)
    record = await service.look_up(SHOPPER, CONTEXT, order_number="1052", contact="ali@example.com")

    assert record.order is not None and record.order.number == "#1052"
    sofa, cushion = record.order.items
    assert (sofa.product_id, sofa.available, sofa.variant_id) == (10, True, "4401")
    assert sofa.warranty_until == "2027-01-31"
    # A line the catalog does not know is not "available" here whatever the platform said.
    assert (cushion.product_id, cushion.available, cushion.variant_id) == (None, False, None)
    assert repository.asked == [["0b6c-uuid"]]
    assert record.can == {
        "cancel": True,
        "change_address": False,
        "edit": False,
        "return": True,
        "exchange": False,
    }
    assert record.support == ("delivery_date", "damaged", "missing")
    assert record.contact == "ali@example.com"
    assert record.order.shipments[0].tracking_url == "https://aramex.test/123456"


async def test_the_order_card_names_lines_by_position_and_nothing_by_id() -> None:
    card = presentation(await _record())

    assert card is not None
    assert [(i.position, i.title, i.available) for i in card.items] == [
        (1, "Oslo Sofa", True),
        (2, "Cushion", False),
    ]
    assert card.changes_possible_here == ("cancel", "return")
    assert card.requests_to_the_store == ("delivery_date", "damaged", "missing")
    assert "4401" not in _dump(card) and "0b6c" not in _dump(card)
    assert presentation(OrderSupportState()) is None


async def test_a_change_is_sent_with_the_platforms_own_line_names() -> None:
    client = FakeClient(
        lookup=PLATFORM_ORDER,
        change={
            "request_id": "req-1",
            "sent_to": "a***@example.com",
            "expires_at": "2026-02-01T10:10:00+00:00",
            "price": {"new_total": "1200.00", "currency": "SAR", "to_refund": "300.00"},
        },
    )
    record = await _record(client)
    pending = await _service(client).start_change(
        SHOPPER,
        record,
        change=OrderChange.RETURN,
        items=(("4401", 1),),
        reason="too big",
        reason_code="too_big",
    )

    assert isinstance(pending, PendingOrderChange)
    assert client.calls[-1] == (
        "change",
        {
            "order_number": "#1052",
            "change": "return",
            "contact": "ali@example.com",
            "items": [{"variant_id": "4401", "quantity": 1}],
            "reason": "too big",
            "reason_code": "too_big",
        },
    )
    assert (pending.request_id, pending.sent_to) == ("req-1", "a***@example.com")
    assert pending.change is OrderChange.RETURN
    assert pending.price is not None and pending.price.to_refund == "300.00"
    assert pending.expires_at == datetime(2026, 2, 1, 10, 10, tzinfo=UTC)


async def test_a_proved_shopper_sends_no_contact() -> None:
    client = FakeClient(lookup=PLATFORM_ORDER, change={"request_id": "r"})
    service = _service(client)
    record = await service.look_up(SHOPPER, CONTEXT, order_number="1052", contact=None)
    await service.start_change(SHOPPER, record, change=OrderChange.CANCEL)
    assert "contact" not in client.calls[-1][1] and client.calls[0][1]["contact"] is None


# ── the client ──────────────────────────────────────────────────────────────


def _client(handler: Any) -> ZoryOrdersClient:
    return ZoryOrdersClient(
        StoreOrdersSettings(zory_base_url="https://zory.test"),
        transport=httpx.MockTransport(handler),
    )


async def test_the_client_runs_as_the_shopper_and_leaves_an_empty_contact_out() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"order": {"number": "#1"}, "can": {}, "support": []})

    answer = await _client(handler).lookup(SHOPPER, order_number="#1", contact=None)
    assert answer["order"]["number"] == "#1"
    (request,) = seen
    assert request.url.path == "/ecommerce-stores/orders/lookup/"
    assert request.headers["Authorization"] == "Bearer widget-token"
    assert request.headers["X-Zory-Widget-Key"] == "ai-agent"
    assert json.loads(request.content) == {"order_number": "#1"}


async def test_a_platform_refusal_keeps_its_code_and_words() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "code": "identity_required",
                "detail": "Sign in or verify.",
                "detail_arabic": "سجّل.",
            },
        )

    with pytest.raises(OrderRefusedError) as caught:
        await _client(handler).lookup(SHOPPER, order_number="#1", contact=None)
    assert caught.value.refusal == "identity_required"
    assert (caught.value.detail, caught.value.detail_arabic) == ("Sign in or verify.", "سجّل.")


async def test_a_stock_refusal_keeps_each_whole_line() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={
                "code": "not_enough_stock",
                "detail": "Not enough stock.",
                "lines": [
                    {"variant_id": "4401", "in_order": 2, "more_available": 0},
                    {"variant_id": "5502", "in_order": 1, "more_available": 1},
                    {"variant_id": 7, "in_order": 1, "more_available": 1},
                    {"variant_id": "8", "in_order": -1, "more_available": 1},
                    {"variant_id": "9", "in_order": 1, "more_available": True},
                    "not a line",
                ],
            },
        )

    with pytest.raises(OrderRefusedError) as caught:
        await _client(handler).start_change(SHOPPER, {"change": "edit"})
    assert caught.value.refusal == "not_enough_stock"
    assert caught.value.stock == (("4401", 2, 0), ("5502", 1, 1))


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(502, text="<html>bad gateway</html>"),
        httpx.Response(500, json={"detail": "crash"}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=[1, 2]),
    ],
)
async def test_anything_that_is_not_the_platforms_answer_is_an_outage(
    answer: httpx.Response,
) -> None:
    with pytest.raises(OrdersUnavailableError):
        await _client(lambda request: answer).mine(SHOPPER)


async def test_an_unreachable_platform_is_an_outage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(OrdersUnavailableError):
        await _client(handler).mine(SHOPPER)


# ── Faysal's tools ──────────────────────────────────────────────────────────


def _tools_context(
    client: FakeClient | None,
    *,
    shopper: Any = SHOPPER,
    identity: str | None = "anonymous",
    **extra: Any,
) -> ToolContext:
    services = agent_services(hydration=FakeHydration(available=(10,)))
    orders = _service(client) if client is not None else None
    return tool_context(
        replace(services, orders=orders), shopper=shopper, shopper_identity=identity, **extra
    )


async def _run(
    tool: ZoryTool[Any], args: BaseModel, context: ToolContext, work: TurnWork
) -> ToolOutcome:
    assert tool.handler is not None
    return await tool.handler(args, context, work)


def _calls(context: ToolContext) -> list[str]:
    return [step for step, _ in cast(Any, context.services.orders)._client.calls]


async def _looked_up(
    client: FakeClient | None = None, **context_extra: Any
) -> tuple[ToolContext, TurnWork]:
    client = client or FakeClient(lookup=PLATFORM_ORDER)
    context = _tools_context(client, **context_extra)
    work = TurnWork.starting(_state())
    outcome = await _run(
        look_up_tool(SCHEMAS),
        LookUpArgs(order_number="1052", contact="ali@example.com"),
        context,
        work,
    )
    assert outcome.status is ToolStatus.OK, outcome
    assert outcome.state is not None
    work.staged = outcome.state
    return context, work


def _staged(outcome: ToolOutcome) -> AgentStateV1:
    assert outcome.state is not None
    return outcome.state


async def test_without_the_platform_or_a_shopper_nothing_is_looked_up() -> None:
    args = LookUpArgs(order_number="1052", contact="ali@example.com")
    work = TurnWork.starting(_state())
    off = await _run(look_up_tool(SCHEMAS), args, _tools_context(None), work)
    assert (off.status, off.code) == (ToolStatus.REFUSED, "orders_not_available_here")
    console = await _run(
        look_up_tool(SCHEMAS), args, _tools_context(FakeClient(), shopper=None), work
    )
    assert (console.status, console.code) == (ToolStatus.REFUSED, "sign_in_required")


async def test_a_looked_up_order_is_kept_shown_and_told_without_ids() -> None:
    _, work = await _looked_up()
    record = work.staged.order_support
    assert record is not None and record.order is not None and record.order.number == "#1052"
    brief = order_brief(work.staged)
    assert brief is not None
    assert [(line.position, line.still_sold_here) for line in brief.lines] == [
        (1, True),
        (2, False),
    ]
    assert brief.changes_possible_here == ("cancel", "return")
    assert brief.only_the_store_can == ("change_address", "edit", "exchange")
    assert "4401" not in _dump(brief) and "ali@example.com" not in _dump(brief)


async def test_identity_required_names_the_two_ways_in() -> None:
    client = FakeClient(lookup=refusal("identity_required", "Sign in or verify your phone."))
    outcome = await _run(
        look_up_tool(SCHEMAS),
        LookUpArgs(order_number="1052"),
        _tools_context(client),
        TurnWork.starting(_state()),
    )
    assert (outcome.status, outcome.code) == (ToolStatus.REFUSED, "identity_required")
    # The two ways in are the brief's shopper_identity and the sign-in button code draws.
    assert outcome.facts == {"store_says": "Sign in or verify your phone."}


async def test_the_platforms_words_come_in_the_replys_language() -> None:
    client = FakeClient(lookup=refusal("order_not_found", "No order.", "لا يوجد طلب."))
    outcome = await _run(
        look_up_tool(SCHEMAS),
        LookUpArgs(order_number="1052", contact="x@y.z"),
        _tools_context(client, language=ReplyLanguage.AR),
        TurnWork.starting(_state()),
    )
    assert outcome.code == "order_not_found" and outcome.facts == {"store_says": "لا يوجد طلب."}


async def test_several_orders_come_with_what_is_in_each() -> None:
    """So "return the carpet" is the order that holds it, never "which order?"."""
    carpet = {"title": "white carpet", "variant": "", "quantity": 1}
    sofa = {"title": "Sofa", "variant": "", "quantity": 2}
    listed = {
        "orders": [
            {"number": "#1052", "status": "processing", "items": [sofa]},
            {"number": "#1040", "status": "delivered", "items": [carpet]},
        ]
    }
    context = _tools_context(FakeClient(mine=listed))
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, TurnWork.starting(_state()))
    told = ("#1052 (processing): 2 x Sofa", "#1040 (delivered): 1 x white carpet")
    assert outcome.facts is not None and outcome.facts["orders_in_short"] == list(told)
    brief = await session_brief(context.services, _staged(outcome), context)
    assert brief.orders_in_short == told


async def test_my_orders_lists_what_was_proved_before() -> None:
    listed = {
        "orders": [
            {"number": "#1052", "last_seen": "2026-02-01T00:00:00+00:00"},
            {"number": "#1040"},
        ]
    }
    context = _tools_context(FakeClient(mine=listed))
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, TurnWork.starting(_state()))
    assert outcome.facts == {"orders_on_record": ["#1052", "#1040"]} and outcome.payload is None
    brief = await session_brief(context.services, _staged(outcome), context)
    assert brief.orders_on_record == ("#1052", "#1040") and brief.shopper_identity == "anonymous"

    one = _tools_context(
        FakeClient(mine={"orders": [{"number": "#1052"}], "lookup": PLATFORM_ORDER})
    )
    found = await _run(my_orders_tool(SCHEMAS), NoArgs(), one, TurnWork.starting(_state()))
    assert isinstance(found.payload, OrderShown) and found.facts is not None
    assert found.facts["number"] == "#1052" and found.facts["orders_on_record"] == ["#1052"]

    empty = _tools_context(FakeClient(mine={"orders": []}))
    none = await _run(my_orders_tool(SCHEMAS), NoArgs(), empty, TurnWork.starting(_state()))
    assert none.code == "no_orders_on_record"


async def test_a_status_the_store_did_not_give_is_shown_nowhere() -> None:
    unread = {
        **PLATFORM_ORDER,
        "order": {**PLATFORM_ORDER["order"], "status": "", "payment_status": ""},
    }
    _, work = await _looked_up(FakeClient(lookup=unread))
    record = work.staged.order_support
    brief = order_brief(work.staged)
    assert record is not None and brief is not None
    card = presentation(record, ReplyLanguage.EN)
    assert card is not None
    assert (card.status, card.status_label, card.payment_status) == (None, None, None)
    assert "status" not in brief.model_dump(exclude_none=True)


async def test_an_order_shown_has_what_may_be_done_with_it_as_buttons() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    delivered = {
        **PLATFORM_ORDER,
        "can": {"cancel": False, "return": True},
        "support": ["damaged", "missing"],
    }
    context = _tools_context(FakeClient(lookup=delivered))
    work = TurnWork.starting(_state())
    args = LookUpArgs(order_number="1052", contact="ali@example.com")
    outcome = await _run(look_up_tool(SCHEMAS), args, context, work)

    def record(
        tool: str,
        payload: Any = None,
        facts: dict[str, Any] | None = None,
        status: ToolStatus = ToolStatus.OK,
        code: str | None = None,
    ) -> ToolRecord:
        return ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool=tool,
            status=status,
            code=code,
            payload=payload,
            facts=facts or {},
        )

    work.records.append(record("look_up_order", outcome.payload))
    state = _staged(outcome)
    built = screen(work, state, (), ReplyLanguage.EN)
    assert built is not None
    assert [c.label for c in built.choices] == ["Return items", "Item damaged", "Item missing"]
    assert built.choices[0].value == "I want to return items from order #1052"
    arabic = screen(work, state, (), ReplyLanguage.AR)
    assert arabic is not None and arabic.choices[0].label == "إرجاع منتجات"

    # A question of the reply's own, or a change not made, stands alone.
    asking = screen(work, state, (), ReplyLanguage.EN, asks=True)
    assert asking is not None and asking.choices == ()
    shown = list(work.records)
    for not_made in (
        record("change_order"),
        record("change_order", status=ToolStatus.REFUSED, facts={"change": "return"}),
        record("change_order", facts={"change": "return", "code_sent_to": "a***@example.com"}),
        record(
            "confirm_order_change",
            facts={"change": "return", "done": False, "only_asked_the_store": True},
        ),
        record("ask_store_about_order", facts={"done": True}),
    ):
        work.records[:] = [*shown, not_made]
        changed = screen(work, state, (), ReplyLanguage.EN)
        assert changed is not None and changed.choices == (), not_made

    # A change made: the others the order still allows, so nobody asks again.
    for made in ("change_order", "confirm_order_change"):
        work.records[:] = [*shown, record(made, facts={"change": "return", "done": True})]
        after = screen(work, state, (), ReplyLanguage.EN)
        assert after is not None
        assert [c.label for c in after.choices] == ["Item damaged", "Item missing"]

    # Refused, then made in the same turn: the last one decides.
    work.records[:] = [
        *shown,
        record("change_order", status=ToolStatus.REFUSED, code="lines_needed"),
        record("change_order", facts={"change": "return", "done": True}),
    ]
    retried = screen(work, state, (), ReplyLanguage.EN)
    assert retried is not None
    assert [c.label for c in retried.choices] == ["Item damaged", "Item missing"]


async def test_a_change_needs_the_customers_yes_and_a_change_the_platform_allows() -> None:
    context, work = await _looked_up()
    not_yet = await _run(
        change_tool(SCHEMAS),
        ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=False),
        context,
        work,
    )
    assert (not_yet.status, not_yet.code) == (ToolStatus.REFUSED, "needs_customer_yes")
    edit = ChangeArgs(
        change=OrderChange.EDIT,
        customer_confirmed=True,
        lines=[LineQuantity(position=1, quantity=0)],
    )
    not_allowed = await _run(change_tool(SCHEMAS), edit, context, work)
    assert not_allowed.code == "change_not_allowed"
    assert not_allowed.facts == {
        "changes_possible_here": ["cancel", "return"],
        "only_the_store_can": True,
    }
    # Nothing reached the platform.
    assert _calls(context) == ["lookup"]


async def test_a_return_names_lines_by_position_and_waits_on_the_code() -> None:
    client = FakeClient(
        lookup=PLATFORM_ORDER, change={"request_id": "req-1", "sent_to": "a***@example.com"}
    )
    context, work = await _looked_up(client)
    unnamed = ChangeArgs(
        change=OrderChange.RETURN,
        customer_confirmed=True,
        reason="too big",
        lines=[LineQuantity(position=2, quantity=1)],
    )
    assert (
        await _run(change_tool(SCHEMAS), unnamed, context, work)
    ).code == "line_cannot_be_named_to_the_store"
    named = unnamed.model_copy(
        update={"lines": [LineQuantity(position=1, quantity=1)], "reason_code": "too_big"}
    )
    outcome = await _run(change_tool(SCHEMAS), named, context, work)
    assert outcome.status is ToolStatus.OK
    assert outcome.facts == {"change": "return", "code_sent_to": "a***@example.com"}
    assert client.calls[-1][1]["items"] == [{"variant_id": "4401", "quantity": 1}]
    record = _staged(outcome).order_support
    assert record is not None and record.pending_change == PendingOrderChange(
        request_id="req-1", change=OrderChange.RETURN, sent_to="a***@example.com"
    )
    brief = await session_brief(context.services, _staged(outcome), context)
    assert brief.pending is not None and brief.pending.order_change is not None
    assert brief.pending.order_change.change == "return"


async def test_the_code_makes_the_change_and_the_order_is_then_stale() -> None:
    confirmed = {"change": "return", "order_number": "#1052", "done": True, "status": "requested"}
    client = FakeClient(lookup=PLATFORM_ORDER, confirm=confirmed)
    context, work = await _looked_up(client)
    work.staged = hold_order_change(
        work.staged,
        PendingOrderChange(request_id="req-1", change=OrderChange.RETURN, sent_to="a***"),
    )
    # No code entered in the card yet: nothing is sent.
    waiting = await _run(confirm_change_tool(SCHEMAS), NoArgs(), context, work)
    assert waiting.code == "code_not_entered_yet" and client.calls[-1][0] == "lookup"
    work.staged = file_order_action(work.staged, OrderAction(kind="code", code=" 123456 "))
    outcome = await _run(confirm_change_tool(SCHEMAS), NoArgs(), context, work)
    assert outcome.facts == {
        "change": "return",
        "done": False,
        "only_asked_the_store": True,
        "nothing_changed_yet": True,
        "look_up_again_before_stating_status": True,
    }
    assert client.calls[-1] == ("confirm", {"request_id": "req-1", "code": "123456"})
    state = _staged(outcome)
    record = state.order_support
    assert record is not None and (record.pending_change, record.stale, record.can) == (
        None,
        True,
        {},
    )
    brief = order_brief(state)
    assert brief is not None and brief.changed_since_read and brief.changes_possible_here == ()
    # Stale: another change waits for a fresh read.
    again = await _run(
        change_tool(SCHEMAS),
        ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True),
        context,
        TurnWork.starting(state),
    )
    assert again.code == "order_changed_look_it_up_again"


async def test_a_request_to_the_store_only_for_a_listed_kind_and_on_a_yes() -> None:
    client = FakeClient(
        lookup=PLATFORM_ORDER,
        ticket={
            "sent": True,
            "message": "Sent on WhatsApp.",
            "message_arabic": "أُرسل عبر واتساب.",
            "channel": "whatsapp",
        },
    )
    context, work = await _looked_up(client, language=ReplyLanguage.AR, session_id="chat-1")
    base: dict[str, Any] = {"note": "The leg arrived cracked"}
    not_listed = RequestArgs(kind=OrderRequest.INSTALLATION, customer_confirmed=True, **base)
    assert (await _run(request_tool(SCHEMAS), not_listed, context, work)).code == (
        "request_not_possible_for_this_order"
    )
    not_yet = RequestArgs(kind=OrderRequest.DAMAGED, customer_confirmed=False, **base)
    assert (await _run(request_tool(SCHEMAS), not_yet, context, work)).code == "needs_customer_yes"
    damaged = RequestArgs(
        kind=OrderRequest.DAMAGED,
        customer_confirmed=True,
        lines=[LineQuantity(position=1, quantity=1)],
        **base,
    )
    # Where to reply comes from the form, never from the chat.
    asked = await _run(request_tool(SCHEMAS), damaged, context, work)
    assert asked.code == "reply_contact_needed"
    work.staged = file_order_action(
        work.staged,
        OrderAction(
            kind="reply_contact", reply=ReplyContact(channel="whatsapp", contact="+966551234567")
        ),
    )
    sent = await _run(request_tool(SCHEMAS), damaged, context, work)
    assert sent.facts == {"sent": True, "kind": "damaged", "tell_them": "أُرسل عبر واتساب."}
    # Not kept beyond the request.
    record = _staged(sent).order_support
    assert record is not None and record.reply_on_file is None
    assert client.calls[-1] == (
        "ticket",
        {
            "order_number": "#1052",
            "kind": "damaged",
            "note": "The leg arrived cracked",
            "reply_channel": "whatsapp",
            "reply_contact": "+966551234567",
            "contact": "ali@example.com",
            "items": [{"variant_id": "4401", "quantity": 1}],
            "session_id": "chat-1",
        },
    )


async def test_a_line_still_sold_is_shown_and_put_in_focus() -> None:
    context, work = await _looked_up()
    shown = await _run(ordered_product_tool(SCHEMAS), LineArgs(position=1), context, work)
    assert shown.status is ToolStatus.OK and isinstance(shown.payload, ProductShown)
    assert shown.facts is not None
    assert (shown.facts["ordered_quantity"], shown.facts["warranty_until"]) == (1, "2027-01-31")
    assert _staged(shown).product_interaction.focused_product_id == 10
    # Shown on its own card, so focus holds in a chat where it is on no list.
    assert 10 in _staged(shown).product_interaction.seen_product_ids

    gone = await _run(ordered_product_tool(SCHEMAS), LineArgs(position=2), context, work)
    assert (gone.status, gone.code) == (ToolStatus.REFUSED, "no_longer_sold_here")
    assert gone.facts == {"line": "Cushion"}

    none = await _run(ordered_product_tool(SCHEMAS), LineArgs(position=3), context, work)
    assert none.code == "no_such_line" and none.facts == {"lines_on_order": 2}


# ── the brief and the request ───────────────────────────────────────────────


def test_remembering_an_order_replaces_the_last_and_its_waiting_code() -> None:
    order = ReadOrder(number="#1", items=(OrderLine(title="Sofa", quantity=1),))
    first = remember_order(_state(), OrderSupportState(order=order))
    held = hold_order_change(
        first, PendingOrderChange(request_id="r", change=OrderChange.CANCEL, sent_to="a***")
    )
    second = remember_order(
        held, OrderSupportState(order=order.model_copy(update={"number": "#2"}))
    )
    record = second.order_support
    assert record is not None and record.order is not None
    assert record.order.number == "#2" and record.pending_change is None


def test_the_gateway_may_say_who_the_shopper_is() -> None:
    request = ChatRequest(
        session_id="s1",
        store_id=50,
        message="where is my order?",
        shopper_identity="phone_verified",
    )
    assert request.shopper_identity == "phone_verified"
    with pytest.raises(ValueError):
        ChatRequest(session_id="s1", store_id=50, message="hi", shopper_identity="admin")
    assert OrderSummary(number="#1", items=("1 x Sofa",)).items == ("1 x Sofa",)


async def test_a_proved_shoppers_change_is_made_at_once_with_no_code() -> None:
    client = FakeClient(
        lookup=PLATFORM_ORDER, change={"change": "cancel", "order_number": "#1052", "done": True}
    )
    context, work = await _looked_up(client)
    outcome = await _run(
        change_tool(SCHEMAS),
        ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True),
        context,
        work,
    )
    assert outcome.status is ToolStatus.OK
    assert outcome.facts == {
        "change": "cancel",
        "done": True,
        "look_up_again_before_stating_status": True,
    }
    record = _staged(outcome).order_support
    assert record is not None and record.pending_change is None and record.stale is True


EDITABLE = {**PLATFORM_ORDER, "can": {**PLATFORM_ORDER["can"], "edit": True}}


async def _short(
    stock: tuple[tuple[str, int, int], ...], language: ReplyLanguage = ReplyLanguage.EN
) -> tuple[ToolOutcome, TurnWork]:
    """Asked for more of the sofa than the store has left."""
    short = OrderRefusedError(
        refusal="not_enough_stock", detail="Not enough stock.", status=409, stock=stock
    )
    context, work = await _looked_up(FakeClient(lookup=EDITABLE, change=short))
    context = replace(context, language=language)
    outcome = await _run(
        change_tool(SCHEMAS),
        ChangeArgs(
            change=OrderChange.EDIT,
            customer_confirmed=True,
            lines=[LineQuantity(position=1, quantity=4)],
        ),
        context,
        work,
    )
    return outcome, work


async def test_too_few_in_stock_says_how_many_more_by_line_and_offers_no_store_team() -> None:
    outcome, _ = await _short((("4401", 1, 1), ("unknown", 1, 5)))
    assert (outcome.status, outcome.code) == (ToolStatus.REFUSED, "not_enough_stock")
    assert outcome.facts["not_enough_stock"] == [
        {
            "position": 1,
            "title": "Oslo Sofa",
            "in_order": 1,
            "more_available": 1,
            "most_it_can_have": 2,
        }
    ]
    # Not one the store's team takes over: no contacts drawn for it.
    assert outcome.beside is None
    assert "not_enough_stock" in change_tool(SCHEMAS).description


async def test_a_button_adds_what_the_store_still_has_and_none_when_it_has_none() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    def shown(outcome: ToolOutcome, work: TurnWork, language: ReplyLanguage) -> Any:
        work.records.append(
            ToolRecord(
                agent=AgentPersona.FAYSAL,
                tool="change_order",
                status=outcome.status,
                code=outcome.code,
                facts=cast(Any, outcome.facts),
            )
        )
        return screen(work, work.staged, (), language, asks=True)

    outcome, work = await _short((("4401", 1, 1),))
    built = shown(outcome, work, ReplyLanguage.EN)
    assert built is not None
    assert [(c.label, c.value) for c in built.choices] == [
        ("Add 1 more", "Yes, add 1 more Oslo Sofa to order #1052, making it 2")
    ]

    outcome, work = await _short((("4401", 1, 1),), ReplyLanguage.AR)
    arabic = shown(outcome, work, ReplyLanguage.AR)
    assert arabic is not None and arabic.choices[0].label == "أضف 1"

    outcome, work = await _short((("4401", 2, 0),))
    none_left = shown(outcome, work, ReplyLanguage.EN)
    assert none_left is None or none_left.choices == ()


# ── what the review found ───────────────────────────────────────────────────


async def test_a_lookup_keeps_a_code_still_waiting_on_the_same_order() -> None:
    context, work = await _looked_up()
    work.staged = hold_order_change(
        work.staged,
        PendingOrderChange(request_id="req-1", change=OrderChange.RETURN, sent_to="a***"),
    )
    again = await _run(
        look_up_tool(SCHEMAS),
        LookUpArgs(order_number="1052", contact="ali@example.com"),
        context,
        work,
    )
    record = _staged(again).order_support
    assert record is not None and record.pending_change is not None
    # Another order read: its change waits for its own code.
    other = {**PLATFORM_ORDER, "order": {**PLATFORM_ORDER["order"], "number": "#1053"}}
    work.staged = _staged(again)
    cast(Any, context.services.orders)._client.answers["lookup"] = other
    moved = await _run(
        look_up_tool(SCHEMAS),
        LookUpArgs(order_number="1053", contact="ali@example.com"),
        context,
        work,
    )
    record = _staged(moved).order_support
    assert record is not None and record.pending_change is None


def test_the_order_survives_every_other_change_to_the_state() -> None:
    from app.schemas.agent_updates import AgentStateUpdate, ProductInteractionUpdate
    from app.services.agent_state import apply_update

    order = ReadOrder(number="#1", items=(OrderLine(title="Sofa", quantity=1),))
    state = remember_order(_state(), OrderSupportState(order=order))
    liked = apply_update(
        state, AgentStateUpdate(product_interaction=ProductInteractionUpdate(focused_product_id=10))
    )
    assert liked.order_support is not None and liked.order_support.order is not None


async def test_unusual_store_data_never_breaks_the_turn() -> None:
    odd = {
        **PLATFORM_ORDER,
        "order": {
            **PLATFORM_ORDER["order"],
            "items": [{**SOFA_LINE, "quantity": "2.0"}, {"title": "?", "quantity": None}],
        },
    }
    record = await _service(FakeClient(lookup=odd)).look_up(
        SHOPPER, CONTEXT, order_number="1052", contact="x@y.z"
    )
    assert record.order is not None and [i.quantity for i in record.order.items] == [2, 0]
    no_number = {**PLATFORM_ORDER, "order": {**PLATFORM_ORDER["order"], "number": ""}}
    with pytest.raises(OrdersUnavailableError):
        await _service(FakeClient(lookup=no_number)).look_up(
            SHOPPER, CONTEXT, order_number="1052", contact="x@y.z"
        )


async def test_asking_about_an_ordered_item_in_a_fresh_chat_is_a_plain_refusal() -> None:
    outcome = await _run(
        ordered_product_tool(SCHEMAS),
        LineArgs(position=1),
        _tools_context(FakeClient()),
        TurnWork.starting(_state()),
    )
    assert (outcome.status, outcome.code) == (ToolStatus.REFUSED, "no_order_on_record")


async def test_the_brief_says_whether_a_change_will_need_a_code() -> None:
    _, work = await _looked_up()
    brief = order_brief(work.staged)
    assert brief is not None and brief.change_needs_code is True
    proved = await _service(FakeClient(lookup={**PLATFORM_ORDER, "proved": True})).look_up(
        SHOPPER, CONTEXT, order_number="1052", contact=None
    )
    assert order_brief(remember_order(_state(), proved)).change_needs_code is False  # type: ignore[union-attr]


async def test_the_order_access_card_is_drawn_only_where_the_platform_asked_who_they_are() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    def work_with(code: str | None, tool: str = "look_up_order") -> TurnWork:
        work = TurnWork.starting(_state())
        work.record(
            ToolRecord(
                agent=AgentPersona.FAYSAL,
                tool=tool,
                status=ToolStatus.REFUSED if code else ToolStatus.OK,
                code=code,
            )
        )
        return work

    def card(work: TurnWork, identity: str | None) -> Any:
        built = screen(work, _state(), (), ReplyLanguage.AR, None, shopper_identity=identity)
        return built.order_access if built is not None else None

    asked = card(work_with("identity_required"), "anonymous")
    assert (
        asked is not None
        and asked.sign_in_label == "تسجيل الدخول إلى المتجر"
        and asked.email_label == "التحقق من البريد الإلكتروني المستخدم في طلبي"
        and asked.phone_label
    )
    assert card(work_with("identity_required"), "signed_in") is None
    assert card(work_with("orders_unavailable"), "anonymous") is None
    assert card(work_with(None, "store_policy"), "anonymous") is None

    # Asked to change an order they may only read: the same card, and one
    # already signed in is never offered to sign in again.
    guest = card(work_with("sign_in_or_verify_first", "change_order"), "anonymous")
    assert guest is not None and guest.sign_in_label and guest.email_label
    member = card(work_with("sign_in_or_verify_first", "change_order"), "signed_in")
    assert member is not None and member.sign_in_label is None and member.email_label


# ── the ways in follow the store's platform ─────────────────────────────────


async def test_the_platforms_ways_in_reach_the_facts_and_the_client() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "code": "identity_required",
                "detail": "Sign in.",
                "detail_arabic": "سجّل.",
                "ways_in": ["email", "teleport"],
            },
        )

    with pytest.raises(OrderRefusedError) as caught:
        await _client(handler).mine(SHOPPER)
    assert caught.value.ways_in == ("email",)

    refused = refusal("identity_required", "Sign in.")
    refused.ways_in = ("email",)
    outcome = await _run(
        my_orders_tool(SCHEMAS),
        NoArgs(),
        _tools_context(FakeClient(mine=refused)),
        TurnWork.starting(_state()),
    )
    assert outcome.facts == {"store_says": "Sign in.", "ways_in": ["email"]}


@pytest.mark.parametrize(
    "ways, email, phone",
    [
        (["email", "phone"], True, True),
        (["email"], True, False),
        (["phone"], False, True),
        ([], False, False),
        (None, True, True),
    ],
)
def test_the_card_offers_only_the_ways_the_store_supports(
    ways: list[str] | None, email: bool, phone: bool
) -> None:
    """An anonymous shopper always gets sign-in beside whatever email/phone the
    platform's ways_in supports - even an empty ways_in, since signing in does
    not depend on the platform finding orders by contact."""
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    work = TurnWork.starting(_state())
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="my_orders",
            status=ToolStatus.REFUSED,
            code="identity_required",
            facts={"ways_in": ways} if ways is not None else {},
        )
    )
    built = screen(work, _state(), (), ReplyLanguage.EN, None, shopper_identity="anonymous")
    access = built.order_access if built is not None else None
    assert access is not None and access.sign_in_label is not None
    assert (access.email_label is not None, access.phone_label is not None) == (email, phone)


@pytest.mark.parametrize(
    "tool, code",
    [
        ("my_orders", "identity_required"),
        ("change_order", "sign_in_or_verify_first"),
        ("my_orders", "no_orders_on_record"),
    ],
)
def test_a_store_with_no_sign_in_of_its_own_offers_a_guest_only_to_verify(
    tool: str, code: str
) -> None:
    """Zid and Magento give no sign-in the widget can trust (`store_sign_in`
    false): the card verifies an email or phone, and never signs in."""
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    def card(facts: dict[str, Any]) -> Any:
        work = TurnWork.starting(_state())
        work.record(
            ToolRecord(
                agent=AgentPersona.FAYSAL,
                tool=tool,
                status=ToolStatus.REFUSED,
                code=code,
                facts=facts,
            )
        )
        built = screen(work, _state(), (), ReplyLanguage.EN, None, shopper_identity="anonymous")
        return built.order_access if built is not None else None

    ways = {"ways_in": ["email", "phone"]}
    without = card({**ways, "store_sign_in": False})
    assert without is not None and without.sign_in_label is None
    assert without.email_label is not None and without.phone_label is not None
    # Every other store, and a platform that does not say: as before.
    with_it = card(ways)
    assert with_it is not None and with_it.sign_in_label is not None


async def test_a_store_with_no_sign_in_says_so_from_the_platform_to_the_facts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"code": "identity_required", "ways_in": ["email"], "store_sign_in": False},
        )

    with pytest.raises(OrderRefusedError) as caught:
        await _client(handler).mine(SHOPPER)
    assert caught.value.store_sign_in is False

    refused = refusal("identity_required", "Verify.")
    refused.ways_in, refused.store_sign_in = ("email",), False
    outcome = await _run(
        my_orders_tool(SCHEMAS),
        NoArgs(),
        _tools_context(FakeClient(mine=refused)),
        TurnWork.starting(_state()),
    )
    assert outcome.facts == {"store_says": "Verify.", "ways_in": ["email"], "store_sign_in": False}

    # An order read by its number: asked to change it, the guest is offered
    # only to verify, and the reply names no sign-in.
    client = FakeClient(lookup={**VIEW_ONLY, "store_sign_in": False})
    context, work, _ = await _viewed(client)
    args = ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True)
    asked = await _run(change_tool(SCHEMAS), args, context, work)
    assert asked.code == "sign_in_or_verify_first"
    assert asked.facts["sign_in_button_shown"] is False
    assert asked.facts["store_sign_in"] is False


def test_a_signed_in_shopper_is_never_offered_sign_in_even_with_no_ways_in() -> None:
    """The mirror of the test above: without the anonymous gate, an empty
    ways_in draws no card at all, and sign-in is never added for a shopper
    already signed in or phone-verified."""
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    def built_for(ways: list[str]) -> Any:
        work = TurnWork.starting(_state())
        work.record(
            ToolRecord(
                agent=AgentPersona.FAYSAL,
                tool="my_orders",
                status=ToolStatus.OK,
                code="no_orders_on_record",
                facts={"ways_in": ways},
            )
        )
        built = screen(work, _state(), (), ReplyLanguage.EN, None, shopper_identity="signed_in")
        return built.order_access if built is not None else None

    access = built_for(["email", "phone"])
    assert access is not None
    assert access.sign_in_label is None
    assert access.email_label is not None and access.phone_label is not None
    assert built_for([]) is None


# ── what the shopper hands over through the cards, never the chat ───────────


async def test_a_new_address_comes_from_the_form_and_is_forgotten_once_used() -> None:
    allows_address = {**PLATFORM_ORDER, "can": {**PLATFORM_ORDER["can"], "change_address": True}}
    client = FakeClient(lookup=allows_address, change={"change": "change_address", "done": True})
    context, work = await _looked_up(client)
    args = ChangeArgs(change=OrderChange.CHANGE_ADDRESS, customer_confirmed=True)
    needs = await _run(change_tool(SCHEMAS), args, context, work)
    assert needs.code == "address_needed"
    address = NewAddress(address1="King Fahd Rd 12", city="Riyadh", country_code="SA")
    work.staged = file_order_action(work.staged, OrderAction(kind="address", address=address))
    brief = order_brief(work.staged)
    assert brief is not None and brief.address_on_file is True
    assert "King Fahd" not in json.dumps(brief.model_dump(mode="json"))
    done = await _run(change_tool(SCHEMAS), args, context, work)
    assert done.facts is not None and done.facts["done"] is True
    assert client.calls[-1][1]["address"] == {
        "address1": "King Fahd Rd 12",
        "city": "Riyadh",
        "country_code": "SA",
    }
    record = _staged(done).order_support
    assert record is not None and record.address_on_file is None


@pytest.mark.parametrize("card", ["code", "address", "reply_contact"])
def test_closing_a_card_is_never_told_as_cancelling_the_order(card: str) -> None:
    """The button reads only "Cancel"."""
    tap = tap_of(
        ChatRequest(
            session_id="s-1",
            store_id=1,
            message="Cancel",
            order_action=OrderAction.model_validate({"kind": "cancel", "card": card}),
        )
    )
    assert tap is not None and tap.runs is None
    assert tap.event.button == f"closed_the_{card}_card_without_using_it"


def test_an_order_action_must_carry_what_its_kind_needs() -> None:
    with pytest.raises(ValueError):
        OrderAction(kind="code")
    with pytest.raises(ValueError):
        OrderAction(kind="code", code="12ab")
    with pytest.raises(ValueError):
        ChatRequest(
            session_id="s1",
            store_id=50,
            message="Code entered",
            order_action=OrderAction(kind="code", code="123456"),
            support_action={"kind": "contact_support"},
        )
    assert (
        ChatRequest(
            session_id="s1",
            store_id=50,
            message="Code entered",
            order_action=OrderAction(kind="code", code="123456"),
        ).order_action
        is not None
    )


def test_a_code_card_shows_while_a_change_waits_and_forms_where_a_tool_asked() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    order = ReadOrder(number="#1", items=(OrderLine(title="Sofa", quantity=1),))
    state = hold_order_change(
        remember_order(_state(), OrderSupportState(order=order)),
        PendingOrderChange(request_id="r", change=OrderChange.CANCEL, sent_to="a***@example.com"),
    )
    work = TurnWork.starting(state)
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="ask_store_about_order",
            status=ToolStatus.REFUSED,
            code="reply_contact_needed",
        )
    )
    built = screen(work, state, (), ReplyLanguage.AR, None, shopper_identity="signed_in")
    assert built is not None and built.order_code is not None and built.order_form is not None
    assert "a***@example.com" in built.order_code.label and built.order_form.kind == "reply_contact"
    entered = file_order_action(state, OrderAction(kind="code", code="123456"))
    again = screen(
        TurnWork.starting(entered),
        entered,
        (),
        ReplyLanguage.EN,
        None,
        shopper_identity="signed_in",
    )
    assert again is None or again.order_code is None
    cancelled = file_order_action(state, OrderAction(kind="cancel"))
    assert cancelled.order_support is not None and cancelled.order_support.pending_change is None


async def test_the_order_card_words_its_statuses() -> None:
    record = await _record()
    card = presentation(record, ReplyLanguage.AR)
    assert card is not None
    assert (card.status_label, card.payment_status_label) == ("تم الشحن", "مدفوع")
    assert card.shipments[0].status_label == "في الطريق"
    assert record.order is not None
    odd = record.model_copy(
        update={"order": record.order.model_copy(update={"status": "teleported"})}
    )
    odd_card = presentation(odd)
    assert odd_card is not None and odd_card.status_label is None


async def test_an_address_the_store_refuses_is_forgotten_and_its_form_drawn_again() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    allows_address = {**PLATFORM_ORDER, "can": {**PLATFORM_ORDER["can"], "change_address": True}}
    client = FakeClient(lookup=allows_address, change=refusal("invalid_address"))
    context, work = await _looked_up(client)
    address = NewAddress(address1="Nowhere 1", city="Riyadh", country_code="SA")
    work.staged = file_order_action(work.staged, OrderAction(kind="address", address=address))
    args = ChangeArgs(change=OrderChange.CHANGE_ADDRESS, customer_confirmed=True)
    refused = await _run(change_tool(SCHEMAS), args, context, work)
    assert refused.code == "invalid_address" and refused.facts is not None
    assert refused.facts["enter_again"] == "address"
    record = _staged(refused).order_support
    assert record is not None and record.address_on_file is None
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="change_order",
            status=ToolStatus.REFUSED,
            code=refused.code,
            facts=refused.facts,
        )
    )
    built = screen(work, _staged(refused), (), ReplyLanguage.EN, None, shopper_identity="signed_in")
    assert built is not None and built.order_form is not None and built.order_form.kind == "address"


NATIONAL_FIELDS = [
    {"name": name, "required": True}
    for name in (
        "short_address",
        "listed_city",
        "listed_district",
        "street",
        "building_number",
        "additional_number",
        "postal_code",
        "location",
    )
]


def test_the_address_form_asks_what_the_stores_platform_asks() -> None:
    from app.services.order_words import order_form

    asked = (
        AddressField(name="country_code", required=True),
        AddressField(name="region"),
        AddressField(name="doorbell"),
    )
    form = order_form("address", ReplyLanguage.EN, asked=asked)
    # An optional field not known here is left out.
    drawn = [(f.name, f.format, f.required) for f in form.fields]
    assert drawn == [("country_code", "country", True), ("region", "region", False)]
    # One it cannot do without, or nothing said: the usual address.
    usual = [f.name for f in order_form("address", ReplyLanguage.EN).fields]
    assert usual[:3] == ["country_code", "city", "address1"] and "region" not in usual
    needs = (*asked, AddressField(name="plot", required=True))
    assert [f.name for f in order_form("address", ReplyLanguage.AR, asked=needs).fields] == usual


async def test_a_store_that_takes_a_national_address_gets_its_whole_form_and_answer() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    can = {**PLATFORM_ORDER["can"], "change_address": True}
    allows = {**PLATFORM_ORDER, "can": can, "address_fields": NATIONAL_FIELDS}
    changed = {"change": "change_address", "done": True}
    client = FakeClient(lookup=allows, change=changed)
    context, work = await _looked_up(client)
    args = ChangeArgs(change=OrderChange.CHANGE_ADDRESS, customer_confirmed=False)
    needed = await _run(change_tool(SCHEMAS), args, context, work)
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="change_order",
            status=ToolStatus.REFUSED,
            code=needed.code,
            facts={},
        )
    )
    built = screen(work, work.staged, (), ReplyLanguage.AR, None, shopper_identity="signed_in")
    assert built is not None and built.order_form is not None
    fields = {f.name: f for f in built.order_form.fields}
    assert fields["listed_city"].format == "city" and fields["location"].format == "location"
    assert fields["postal_code"].length == 5 and fields["short_address"].length == 8
    assert "country_code" not in fields and fields["listed_district"].label == "الحي"

    national = {
        "city_id": 10,
        "district_id": 20,
        "district": "العليا",
        "short_address": "RHOA6045",
        "building_number": "6045",
        "additional_number": "2334",
        "latitude": 24.69,
        "longitude": 46.687,
    }
    address = {"address1": "King Fahd Rd", "city": "Riyadh", "country_code": "SA", "zip": "12222"}
    action = OrderAction.model_validate(
        {"kind": "address", "address": {**address, "national": national}}
    )
    work.staged = file_order_action(work.staged, action)
    done = await _run(change_tool(SCHEMAS), args, context, work)
    assert client.calls[-1][1]["address"] == {**address, "national": national}
    assert done.facts is not None and done.facts["done"] is True
    assert "only_asked_the_store" not in done.facts


def test_a_forms_cancel_leaves_the_change_waiting_on_its_code() -> None:
    order = ReadOrder(number="#1", items=(OrderLine(title="Sofa", quantity=1),))
    state = hold_order_change(
        remember_order(_state(), OrderSupportState(order=order)),
        PendingOrderChange(request_id="r", change=OrderChange.CANCEL, sent_to="a***@example.com"),
    )
    closed = file_order_action(state, OrderAction(kind="cancel", card="address"))
    assert closed.order_support is not None and closed.order_support.pending_change is not None
    dropped = file_order_action(state, OrderAction(kind="cancel", card="code"))
    assert dropped.order_support is not None and dropped.order_support.pending_change is None


def test_an_expired_codes_card_is_gone_and_the_brief_says_so() -> None:
    from app.agents.screen import presentation as screen

    order = ReadOrder(number="#1", items=(OrderLine(title="Sofa", quantity=1),))
    state = hold_order_change(
        remember_order(_state(), OrderSupportState(order=order)),
        PendingOrderChange(
            request_id="r",
            change=OrderChange.CANCEL,
            sent_to="a***@example.com",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        ),
    )
    built = screen(
        TurnWork.starting(state), state, (), ReplyLanguage.EN, None, shopper_identity="signed_in"
    )
    assert built is None or built.order_code is None
    from app.agents.views import _pending

    pending = _pending(state, {}, None)
    assert pending is not None and pending.order_change is not None
    assert pending.order_change.code_expired is True


def test_a_code_typed_on_an_arabic_keyboard_is_accepted() -> None:
    assert OrderAction(kind="code", code="١٢٣٤٥٦").code == "١٢٣٤٥٦"


async def test_a_change_the_store_does_not_allow_here_shows_its_contacts() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord
    from app.schemas.support import SupportContacts
    from app.services.support import SupportService

    class Contacts:
        async def for_store(self, context: Any) -> SupportContacts:
            return SupportContacts(email="help@example.test", whatsapp="966500000001")

    client = FakeClient(lookup=PLATFORM_ORDER, change=refusal("change_not_allowed"))
    context, work = await _looked_up(client)
    context = replace(
        context,
        services=replace(context.services, support=SupportService(cast(Any, Contacts()))),
    )
    args = ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True)
    refused = await _run(change_tool(SCHEMAS), args, context, work)
    assert refused.code == "change_not_allowed" and refused.facts is not None
    assert refused.facts["store_contacts_shown_beneath"] is True
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="change_order",
            status=refused.status,
            code=refused.code,
            beside=refused.beside,
        )
    )
    built = screen(work, work.staged, (), ReplyLanguage.EN, None, shopper_identity="signed_in")
    assert built is not None and built.support is not None
    assert [c.shows for c in built.support.channels] == ["+966500000001", "help@example.test"]


async def test_signed_in_with_no_linked_orders_is_asked_for_the_number() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    asked = OrderRefusedError(
        refusal="identity_required",
        detail="Who?",
        detail_arabic="من؟",
        status=403,
        ways_in=("email", "phone"),
    )
    client = FakeClient(mine=asked)
    context = _tools_context(client, identity="signed_in")
    work = TurnWork.starting(_state())
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, work)
    assert (outcome.status, outcome.code) == (ToolStatus.OK, "no_orders_on_record")
    assert outcome.facts is not None and outcome.facts["nothing_on_what_they_proved"] is True
    # Email and phone, never sign-in: they are signed in already.
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="my_orders",
            status=outcome.status,
            code=outcome.code,
            facts=dict(outcome.facts),
        )
    )
    built = screen(work, work.staged, (), ReplyLanguage.EN, None, shopper_identity="signed_in")
    assert built is not None and built.order_access is not None
    assert built.order_access.phone_label and built.order_access.email_label
    assert built.order_access.sign_in_label is None
    guest = await _run(
        my_orders_tool(SCHEMAS), NoArgs(), _tools_context(client), TurnWork.starting(_state())
    )
    assert guest.code == "identity_required"


async def test_nothing_on_what_they_proved_brings_the_card_back_with_no_order_number() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    client = FakeClient(mine={"orders": [], "ways_in": ["email", "phone"]})
    context = _tools_context(client, identity="phone_verified")
    work = TurnWork.starting(_state())
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, work)
    assert outcome.code == "no_orders_on_record" and outcome.facts is not None
    assert outcome.facts["ways_in"] == ["email", "phone"]
    # Signed in (here, phone-verified), so a known contact was actually
    # searched: the reply must say plainly that it found nothing.
    assert outcome.facts["nothing_on_what_they_proved"] is True
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="my_orders",
            status=outcome.status,
            code=outcome.code,
            facts=dict(outcome.facts),
        )
    )
    built = screen(work, work.staged, (), ReplyLanguage.EN, None, shopper_identity="phone_verified")
    assert built is not None and built.order_access is not None
    assert built.order_access.email_label and built.order_access.phone_label
    assert built.order_access.sign_in_label is None


async def test_nothing_found_twice_offers_the_store_beside_the_card() -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord
    from app.schemas.support import SupportContacts
    from app.services.support import SupportService

    class Contacts:
        async def for_store(self, context: Any) -> SupportContacts:
            return SupportContacts(email="help@example.test", whatsapp="966500000001")

    client = FakeClient(mine={"orders": [], "ways_in": ["email", "phone"]})
    context = _tools_context(client, identity="phone_verified")
    context = replace(
        context,
        services=replace(context.services, support=SupportService(cast(Any, Contacts()))),
    )
    work = TurnWork.starting(_state())
    first = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, work)
    assert first.beside is None and first.facts is not None
    assert "store_contacts_shown_beneath" not in first.facts
    assert first.state is not None
    work.staged = first.state
    second = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, work)
    assert second.facts is not None and second.facts["store_contacts_shown_beneath"] is True
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="my_orders",
            status=second.status,
            code=second.code,
            facts=dict(second.facts),
            beside=second.beside,
        )
    )
    built = screen(work, work.staged, (), ReplyLanguage.EN, None, shopper_identity="phone_verified")
    assert built is not None and built.order_access is not None and built.support is not None
    assert (built.order_access.try_again_label, built.order_access.contact_store_label) == (
        "Try again",
        "Contact the store",
    )


async def test_a_contact_the_card_found_no_orders_for_brings_try_again_or_the_store() -> None:
    from app.schemas.support import SupportContacts
    from app.services.support import SupportService

    class Contacts:
        async def for_store(self, context: Any) -> SupportContacts:
            return SupportContacts(email="help@example.test", whatsapp="966500000001")

    state = file_order_action(_state(), OrderAction(kind="contact_not_found"))
    assert state.order_support is not None and state.order_support.empty_searches == 1
    client = FakeClient(mine={"orders": [], "ways_in": ["email", "phone"]})
    context = _tools_context(client)
    context = replace(
        context,
        services=replace(context.services, support=SupportService(cast(Any, Contacts()))),
    )
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, TurnWork.starting(state))
    assert outcome.facts is not None and outcome.facts["store_contacts_shown_beneath"] is True


async def test_an_address_change_opens_its_form_with_no_yes_and_a_cancel_still_asks() -> None:
    allows = {**PLATFORM_ORDER, "can": {"cancel": True, "change_address": True}}
    client = FakeClient(lookup=allows, change={"change": "change_address", "done": True})
    context, work = await _looked_up(client)
    unasked = ChangeArgs(change=OrderChange.CHANGE_ADDRESS, customer_confirmed=False)
    assert (await _run(change_tool(SCHEMAS), unasked, context, work)).code == "address_needed"
    address = NewAddress(address1="King Fahd Rd 12", city="Riyadh", country_code="SA")
    work.staged = file_order_action(work.staged, OrderAction(kind="address", address=address))
    done = await _run(change_tool(SCHEMAS), unasked, context, work)
    assert done.facts is not None and done.facts["done"] is True

    cancel = ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=False)
    assert (await _run(change_tool(SCHEMAS), cancel, context, work)).code == "needs_customer_yes"


async def test_an_address_the_store_was_only_asked_for_is_never_told_as_changed() -> None:
    """Salla: the new address goes to the store as a note it applies itself."""
    allows = {**PLATFORM_ORDER, "can": {**PLATFORM_ORDER["can"], "change_address": True}}
    asked = {"change": "change_address", "done": True, "status": "requested"}
    client = FakeClient(lookup=allows, change=asked)
    context, work = await _looked_up(client)
    address = NewAddress(address1="King Fahd Rd 12", city="Riyadh", country_code="SA")
    work.staged = file_order_action(work.staged, OrderAction(kind="address", address=address))
    args = ChangeArgs(change=OrderChange.CHANGE_ADDRESS, customer_confirmed=False)
    told = await _run(change_tool(SCHEMAS), args, context, work)
    assert told.facts is not None
    assert (told.facts["done"], told.facts["only_asked_the_store"]) == (False, True)
    work.staged = _staged(told)

    # Read again, the order still says the store was only asked.
    again = await _run(
        look_up_tool(SCHEMAS),
        LookUpArgs(order_number="1052", contact="ali@example.com"),
        context,
        work,
    )
    brief = order_brief(_staged(again))
    assert brief is not None and brief.only_asked_the_store_for == ("change_address",)
    assert brief.changes_made_in_this_chat == ()
    card = presentation(cast(Any, _staged(again).order_support), ReplyLanguage.EN)
    assert card is not None and card.new_address == "King Fahd Rd 12, Riyadh, SA"
    assert card.new_address_label == "New address sent to the store"


async def test_a_changed_address_is_remembered_and_shown_on_the_card_not_to_the_agent() -> None:
    """Asked what the new address is, nobody says there is none: the card shows it."""
    allows = {**PLATFORM_ORDER, "can": {**PLATFORM_ORDER["can"], "change_address": True}}
    client = FakeClient(lookup=allows, change={"change": "change_address", "done": True})
    context, work = await _looked_up(client)
    address = NewAddress(
        address1="Raihanah Bint Zaid",
        address2="Flat 5",
        city="Riyadh",
        country_code="SA",
        zip="13337",
        national=NationalAddress(
            city_id=1,
            district_id=101,
            district="العارض",
            short_address="RRRD2929",
            building_number="2929",
            additional_number="8118",
            latitude=24.9,
            longitude=46.7,
        ),
    )
    work.staged = file_order_action(work.staged, OrderAction(kind="address", address=address))
    args = ChangeArgs(change=OrderChange.CHANGE_ADDRESS, customer_confirmed=False)
    work.staged = _staged(await _run(change_tool(SCHEMAS), args, context, work))

    again = await _run(
        look_up_tool(SCHEMAS),
        LookUpArgs(order_number="1052", contact="ali@example.com"),
        context,
        work,
    )
    state = _staged(again)
    brief = order_brief(state)
    assert brief is not None and brief.changes_made_in_this_chat == ("change_address",)
    assert brief.new_address_on_the_card is True
    assert "Raihanah" not in brief.model_dump_json() and "Raihanah" not in str(again.facts)
    assert state.order_support is not None
    card = presentation(state.order_support, ReplyLanguage.EN)
    assert card is not None and card.new_address_label == "New delivery address"
    assert card.new_address == "2929 Raihanah Bint Zaid, Flat 5, Riyadh 13337, RRRD2929, SA"


async def test_the_delivery_address_is_on_the_card_of_a_shopper_who_proved_the_order() -> None:
    answer = {**PLATFORM_ORDER, "proved": True, "delivery_address": "12 Olaya St, Riyadh, SA"}
    _, work = await _looked_up(FakeClient(lookup=answer))
    record = work.staged.order_support
    brief = order_brief(work.staged)
    assert record is not None and brief is not None
    card = presentation(record, ReplyLanguage.EN)
    assert card is not None and card.delivery_address == "12 Olaya St, Riyadh, SA"
    assert card.delivery_address_label == "Delivery address"
    assert brief.delivery_address_on_the_card is True
    assert "Olaya" not in _dump(brief)

    # Changed since it was read: the old one is not said to be the current one.
    changed = record.model_copy(
        update={"stale": True, "address_sent": AddressSent(text="1 New Rd", made=True)}
    )
    stale = presentation(changed, ReplyLanguage.EN)
    assert stale is not None and (stale.delivery_address, stale.new_address) == (None, "1 New Rd")
    # Read again, the store's own is the new one: drawn once.
    fresh = presentation(changed.model_copy(update={"stale": False}), ReplyLanguage.EN)
    assert fresh is not None and fresh.delivery_address and fresh.new_address is None


async def test_the_delivery_address_is_hidden_from_anyone_who_did_not_prove_the_order() -> None:
    answer = {**PLATFORM_ORDER, "proved": False, "delivery_address": "12 Olaya St, Riyadh, SA"}
    _, work = await _looked_up(FakeClient(lookup=answer))
    record = work.staged.order_support
    brief = order_brief(work.staged)
    assert record is not None and record.delivery_address is None and brief is not None
    card = presentation(record, ReplyLanguage.EN)
    assert card is not None and card.delivery_address is None
    assert brief.delivery_address_on_the_card is False
    assert brief.delivery_address_needs_their_own_contact is True


ADDRESS_NOW = {
    "short_address": "RHOA6045",
    "listed_city": "10",
    "listed_district": "20",
    "street": "Olaya St",
    "building_number": "6045",
    "additional_number": "23",  # not its length: left for the shopper
    "postal_code": "12611",
    "location": "24.69,46.68",  # never: a new address is pinned anew
}


async def _address_form(answer: dict[str, Any], *, stale: bool = False) -> dict[str, Any]:
    """The address form drawn for `answer`'s order, by field name."""
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    can = {**PLATFORM_ORDER["can"], "change_address": True}
    lookup = {**PLATFORM_ORDER, **answer, "can": can, "address_fields": NATIONAL_FIELDS}
    context, work = await _looked_up(FakeClient(lookup=lookup))
    args = ChangeArgs(change=OrderChange.CHANGE_ADDRESS, customer_confirmed=False)
    needed = await _run(change_tool(SCHEMAS), args, context, work)
    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="change_order",
            status=ToolStatus.REFUSED,
            code=needed.code,
            facts={},
        )
    )
    state = work.staged
    if stale and state.order_support is not None:
        record = state.order_support.model_copy(update={"stale": True})
        state = state.model_copy(update={"order_support": record})
    built = screen(work, state, (), ReplyLanguage.EN, None, shopper_identity="signed_in")
    assert built is not None and built.order_form is not None
    return {f.name: f.value for f in built.order_form.fields}


async def test_the_address_form_starts_from_where_the_order_goes_now() -> None:
    values = await _address_form({"proved": True, "address_now": ADDRESS_NOW})
    assert values == {
        "short_address": "RHOA6045",
        "listed_city": "10",
        "listed_district": "20",
        "street": "Olaya St",
        "building_number": "6045",
        "additional_number": None,
        "postal_code": "12611",
        "location": None,
    }
    _, work = await _looked_up(
        FakeClient(lookup={**PLATFORM_ORDER, "proved": True, "address_now": ADDRESS_NOW})
    )
    brief = order_brief(work.staged)
    assert brief is not None and "Olaya" not in _dump(brief) and "RHOA" not in _dump(brief)


async def test_the_address_form_starts_empty_unless_the_order_was_proved_and_is_unchanged() -> None:
    typed = await _address_form({"proved": False, "address_now": ADDRESS_NOW})
    assert not any(typed.values())
    changed = await _address_form({"proved": True, "address_now": ADDRESS_NOW}, stale=True)
    assert not any(changed.values())
    odd = await _address_form({"proved": True, "address_now": {"listed_city": "Riyadh", 7: "x"}})
    assert not any(odd.values())


# ── a guest, where the store shows tracking only to signed-in shoppers ──────

HIDDEN_TRACKING: dict[str, Any] = {
    **PLATFORM_ORDER,
    "order": {**PLATFORM_ORDER["order"], "status": None, "shipments": []},
    "proved": True,
    "view_only": False,
    "tracking_hidden": True,
}


async def test_a_guest_without_tracking_is_told_to_sign_in_and_still_changes_the_order() -> None:
    context = _tools_context(FakeClient(lookup=HIDDEN_TRACKING), identity="phone_verified")
    work = TurnWork.starting(_state())
    outcome = await _run(look_up_tool(SCHEMAS), LookUpArgs(order_number="1052"), context, work)
    assert outcome.status is ToolStatus.OK and isinstance(outcome.payload, OrderShown)
    assert outcome.payload.order.status is None and outcome.payload.order.shipments == ()
    brief = order_brief(_staged(outcome))
    assert brief is not None and brief.status is None and brief.shipments == ()
    assert brief.status_and_tracking == TRACKING_HIDDEN
    assert brief.changes_possible_here == ("cancel", "return")
    assert outcome.facts is not None and outcome.facts["status_and_tracking"] == TRACKING_HIDDEN


async def test_tracking_is_told_as_ever_where_the_store_shows_it() -> None:
    context = _tools_context(FakeClient(lookup={**PLATFORM_ORDER, "proved": True}))
    work = TurnWork.starting(_state())
    outcome = await _run(look_up_tool(SCHEMAS), LookUpArgs(order_number="1052"), context, work)
    brief = order_brief(_staged(outcome))
    assert brief is not None and brief.status == "shipped" and brief.status_and_tracking is None
    assert outcome.facts is not None and "status_and_tracking" not in outcome.facts


async def test_a_guests_orders_listed_without_status_are_said_to_need_sign_in() -> None:
    listed = {"orders": [{"number": "#1052", "status": None}], "tracking_hidden": True}
    context = _tools_context(FakeClient(mine=listed), identity="phone_verified")
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, TurnWork.starting(_state()))
    assert outcome.facts is not None and outcome.facts["status_and_tracking"] == TRACKING_HIDDEN
    shown = _tools_context(FakeClient(mine={"orders": [{"number": "#1052"}]}))
    plain = await _run(my_orders_tool(SCHEMAS), NoArgs(), shown, TurnWork.starting(_state()))
    assert plain.facts is not None and "status_and_tracking" not in plain.facts


# ── a guest with only the order's number ────────────────────────────────────

VIEW_ONLY: dict[str, Any] = {
    "order": PLATFORM_ORDER["order"],
    "proved": False,
    "view_only": True,
    "can": dict.fromkeys(PLATFORM_ORDER["can"], False),
    "support": [],
    "ways_in": ["email"],
}


async def _viewed(
    client: FakeClient, identity: str = "anonymous"
) -> tuple[ToolContext, TurnWork, ToolOutcome]:
    context = _tools_context(client, identity=identity)
    work = TurnWork.starting(_state())
    outcome = await _run(look_up_tool(SCHEMAS), LookUpArgs(order_number="1052"), context, work)
    work.staged = _staged(outcome)
    return context, work, outcome


async def test_a_guest_reads_an_order_by_its_number_and_is_offered_no_change() -> None:
    _, work, outcome = await _viewed(FakeClient(lookup=VIEW_ONLY))
    assert outcome.status is ToolStatus.OK and isinstance(outcome.payload, OrderShown)
    card = outcome.payload.order
    assert card.number == "#1052"
    assert (card.changes_possible_here, card.requests_to_the_store) == ((), ())
    brief = order_brief(work.staged)
    assert brief is not None and brief.view_only is True
    # Not "only the store can": they can, once they prove it.
    assert brief.only_the_store_can == () and brief.change_needs_code is False
    # An empty list reads as "cannot be changed": there is none, and what to do instead.
    assert outcome.facts["if_they_want_more_than_to_read_it"]
    assert "changes_possible_here" not in outcome.facts
    assert "requests_to_the_store" not in outcome.facts


async def test_a_guest_opening_an_order_without_tracking_is_told_to_sign_in_for_it() -> None:
    hidden = {
        **VIEW_ONLY,
        "order": {**VIEW_ONLY["order"], "status": None, "shipments": []},
        "tracking_hidden": True,
    }
    _, work, outcome = await _viewed(FakeClient(lookup=hidden))
    assert isinstance(outcome.payload, OrderShown) and outcome.payload.order.status is None
    brief = order_brief(work.staged)
    assert brief is not None and brief.view_only is True and brief.status is None
    assert brief.status_and_tracking == TRACKING_HIDDEN
    # Changes wait on proof exactly as before.
    assert outcome.facts is not None and outcome.facts["if_they_want_more_than_to_read_it"]


@pytest.mark.parametrize("tool", ["look_up_order", "my_orders"])
def test_a_guest_shown_an_order_without_tracking_is_offered_only_the_stores_sign_in(
    tool: str,
) -> None:
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    def built(identity: str, facts: dict[str, Any], then: str | None = None) -> Any:
        work = TurnWork.starting(_state())
        work.record(
            ToolRecord(agent=AgentPersona.FAYSAL, tool=tool, status=ToolStatus.OK, facts=facts)
        )
        if then is not None:
            work.record(
                ToolRecord(
                    agent=AgentPersona.FAYSAL,
                    tool=then,
                    status=ToolStatus.REFUSED,
                    code="not_enough_stock",
                )
            )
        shown = screen(work, _state(), (), ReplyLanguage.EN, None, shopper_identity=identity)
        return shown.order_access if shown is not None else None

    access = built("anonymous", {"status_and_tracking": TRACKING_HIDDEN})
    assert access is not None and access.sign_in_label is not None
    assert (access.email_label, access.phone_label) == (None, None)
    # A verified phone does not sign them in to the store: offered the same.
    verified = built("phone_verified", {"status_and_tracking": TRACKING_HIDDEN})
    assert verified is not None and verified.sign_in_label is not None
    assert verified.phone_label is None
    assert built("anonymous", {"status": "shipped"}) is None
    # A turn about a change is never about where the order is: no sign-in.
    hidden = {"status_and_tracking": TRACKING_HIDDEN}
    assert built("phone_verified", hidden, then="change_order") is None
    assert built("phone_verified", hidden, then="ask_store_about_order") is None
    going_on = {**hidden, "asked_before_they_proved_it": "a quantity change"}
    assert built("phone_verified", going_on) is None


# ── a store no shopper can sign in to (Odoo): verifying shows the status ─────

NO_SIGN_IN_HIDDEN: dict[str, Any] = {
    **VIEW_ONLY,
    "order": {**VIEW_ONLY["order"], "status": None, "shipments": []},
    "tracking_hidden": True,
    "ways_in": ["email", "phone"],
    "store_sign_in": False,
}


async def test_where_no_one_signs_in_a_hidden_status_is_told_to_verify_never_to_sign_in() -> None:
    _, work, outcome = await _viewed(FakeClient(lookup=NO_SIGN_IN_HIDDEN))
    brief = order_brief(work.staged)
    assert brief is not None and brief.status is None
    assert brief.status_and_tracking == TRACKING_HIDDEN_VERIFY
    assert (
        outcome.facts is not None and outcome.facts["status_and_tracking"] == TRACKING_HIDDEN_VERIFY
    )


def _access_beneath(work: TurnWork, outcome: ToolOutcome) -> Any:
    """The card drawn beneath a reply on the turn that read the order."""
    from app.agents.screen import presentation as screen
    from app.agents.work import ToolRecord

    work.record(
        ToolRecord(
            agent=AgentPersona.FAYSAL,
            tool="look_up_order",
            status=ToolStatus.OK,
            facts=outcome.facts,
        )
    )
    shown = screen(work, work.staged, (), ReplyLanguage.EN, None, shopper_identity="anonymous")
    return shown.order_access if shown is not None else None


async def test_where_no_one_signs_in_the_card_beneath_verifies_the_email_or_phone() -> None:
    _, work, outcome = await _viewed(FakeClient(lookup=NO_SIGN_IN_HIDDEN))
    access = _access_beneath(work, outcome)
    assert access is not None and access.sign_in_label is None
    assert access.email_label is not None and access.phone_label is not None


async def test_where_no_one_signs_in_listed_orders_without_status_are_told_to_verify() -> None:
    listed = {
        "orders": [{"number": "#1052", "status": None}],
        "tracking_hidden": True,
        "store_sign_in": False,
    }
    context = _tools_context(FakeClient(mine=listed), identity="phone_verified")
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, TurnWork.starting(_state()))
    assert (
        outcome.facts is not None and outcome.facts["status_and_tracking"] == TRACKING_HIDDEN_VERIFY
    )


async def test_where_the_store_has_a_sign_in_a_hidden_status_still_offers_it() -> None:
    hidden = {**NO_SIGN_IN_HIDDEN, "store_sign_in": True}
    _, work, outcome = await _viewed(FakeClient(lookup=hidden))
    brief = order_brief(work.staged)
    assert brief is not None and brief.status_and_tracking == TRACKING_HIDDEN
    access = _access_beneath(work, outcome)
    assert access is not None and access.sign_in_label is not None


async def test_a_guest_proves_the_order_before_anything_is_done_with_it() -> None:
    client = FakeClient(lookup=VIEW_ONLY)
    context, work, _ = await _viewed(client)
    asked = len(client.calls)
    for tool, args in (
        (change_tool(SCHEMAS), ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True)),
        (
            request_tool(SCHEMAS),
            RequestArgs(kind=OrderRequest.DAMAGED, note="The leg broke", customer_confirmed=True),
        ),
    ):
        outcome = await _run(tool, args, context, work)
        assert (outcome.status, outcome.code) == (ToolStatus.REFUSED, "sign_in_or_verify_first")
        assert outcome.facts == {"ways_in": ["email"], "sign_in_button_shown": True}
    assert len(client.calls) == asked


async def test_a_guest_who_has_signed_in_since_has_the_order_read_as_theirs() -> None:
    client = FakeClient(lookup=VIEW_ONLY)
    _, work, _ = await _viewed(client)
    client.answers["lookup"] = {**PLATFORM_ORDER, "proved": True}
    signed_in = _tools_context(client, identity="signed_in")
    args = ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True)
    outcome = await _run(change_tool(SCHEMAS), args, signed_in, work)
    assert outcome.status is ToolStatus.OK
    assert outcome.facts["nothing_done_yet_call_again"] is True
    record = _staged(outcome).order_support
    assert record is not None and record.proved and not record.view_only


async def test_an_order_not_placed_with_what_they_proved_still_waits_on_proof() -> None:
    client = FakeClient(lookup=VIEW_ONLY)
    _, work, _ = await _viewed(client)
    signed_in = _tools_context(client, identity="signed_in")
    args = ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True)
    outcome = await _run(change_tool(SCHEMAS), args, signed_in, work)
    assert outcome.code == "sign_in_or_verify_first"
    # Only the verification is asked for: nothing about what they proved before.
    assert outcome.facts == {"ways_in": ["email"], "sign_in_button_shown": False}


async def test_what_a_guest_asked_for_goes_on_once_they_have_proved_the_order() -> None:
    from app.schemas.support import SupportContacts
    from app.services.support import SupportService

    client = FakeClient(lookup=VIEW_ONLY)
    context, work, _ = await _viewed(client)
    args = ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True)
    work.staged = _staged(await _run(change_tool(SCHEMAS), args, context, work))

    # They verified: the order waiting is read as theirs, not offered as one of several.
    client.answers["lookup"] = {**PLATFORM_ORDER, "proved": True}
    client.answers["mine"] = {"orders": [{"number": "#1052"}, {"number": "#1060"}]}
    verified = _tools_context(client, identity="phone_verified")
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), verified, work)
    assert outcome.facts["asked_before_they_proved_it"] == "cancel"
    assert "#1060" not in json.dumps(outcome.facts)
    assert isinstance(outcome.payload, OrderShown) and outcome.payload.order.number == "#1052"
    record = _staged(outcome).order_support
    assert record is not None and record.proved and record.asked_before_proof is None

    # Not one of theirs: that is said first, so what they verified never reads as
    # refused, with the orders they did place and the store to contact.
    class Contacts:
        async def for_store(self, context: Any) -> SupportContacts:
            return SupportContacts(email="help@example.test", whatsapp="966500000001")

    verified = replace(
        verified,
        services=replace(verified.services, support=SupportService(cast(Any, Contacts()))),
    )
    client.answers["mine"] = {"orders": [{"number": "#1060"}, {"number": "#1061"}]}
    other = await _run(my_orders_tool(SCHEMAS), NoArgs(), verified, work)
    assert other.code == "sign_in_or_verify_first" and other.payload is None
    assert other.facts == {
        "orders_on_record": ["#1060", "#1061"],
        "order_is_not_under_what_they_verified": "#1052",
        "ways_in": ["email"],
        "store_contacts_shown_beneath": True,
    }
    # Offered by number: either can be opened next.
    listed = _staged(other).order_support
    assert listed is not None
    assert [o.number for o in listed.orders_listed] == ["#1060", "#1061"]
    # Told once: asking again for their orders shows them.
    work.staged = _staged(other)
    again = await _run(my_orders_tool(SCHEMAS), NoArgs(), verified, work)
    assert again.code is None and again.facts["orders_on_record"] == ["#1060", "#1061"]
    # Another number proved, still not its: told again.
    client.answers["mine"] = {"orders": [{"number": "#1070"}]}
    another = await _run(my_orders_tool(SCHEMAS), NoArgs(), verified, work)
    assert another.facts["order_is_not_under_what_they_verified"] == "#1052"


async def test_a_signed_in_shopper_reads_an_order_by_its_number_and_proves_it_once() -> None:
    """Not placed with their account: shown at once, verified only for a change,
    and the change goes on without the number asked for again."""
    client = FakeClient(lookup=VIEW_ONLY)
    context, work, shown = await _viewed(client, identity="signed_in")
    assert shown.status is ToolStatus.OK and isinstance(shown.payload, OrderShown)
    args = ChangeArgs(change=OrderChange.CANCEL, customer_confirmed=True)
    refused = await _run(change_tool(SCHEMAS), args, context, work)
    assert refused.code == "sign_in_or_verify_first"
    assert refused.facts["sign_in_button_shown"] is False
    work.staged = _staged(refused)

    # Read again before they proved it: what they asked for still waits.
    read = LookUpArgs(order_number="1052")
    work.staged = _staged(await _run(look_up_tool(SCHEMAS), read, context, work))

    client.answers["lookup"] = {**PLATFORM_ORDER, "proved": True}
    theirs = await _run(look_up_tool(SCHEMAS), read, context, work)
    assert theirs.facts["asked_before_they_proved_it"] == "cancel"
    record = _staged(theirs).order_support
    assert record is not None and record.asked_before_proof is None


async def test_their_orders_are_listed_after_reading_another_by_its_number() -> None:
    """Nothing was asked for on it, so nothing waits: no card, just their orders."""
    client = FakeClient(lookup=VIEW_ONLY)
    context, work, _ = await _viewed(client, identity="signed_in")
    client.answers["mine"] = {"orders": [{"number": "#1060"}, {"number": "#1061"}]}
    outcome = await _run(my_orders_tool(SCHEMAS), NoArgs(), context, work)
    assert outcome.status is ToolStatus.OK and outcome.code is None
    assert outcome.facts["orders_on_record"] == ["#1060", "#1061"]


async def test_a_signed_in_shopper_past_the_stores_limit_is_never_told_to_sign_in() -> None:
    client = FakeClient(lookup=refusal("identity_required", "Verify."))
    context = _tools_context(client, identity="signed_in")
    work = TurnWork.starting(_state())
    outcome = await _run(look_up_tool(SCHEMAS), LookUpArgs(order_number="1052"), context, work)
    assert outcome.code == "sign_in_or_verify_first"
    assert outcome.facts["sign_in_button_shown"] is False
