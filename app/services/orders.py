"""A shopper's own order after purchase: read, changed and asked about through
the main platform, as that shopper (CLAUDE.md 38).

The service turns the platform's answers into typed records for the session and
the screen, and ties each order line to our catalog by the product's public id,
so a line the store still sells can be shown and ordered again. It never
decides what the platform may do: `can` and the ticket kinds are the platform's
answers, carried as they came.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.core.exceptions import OrdersUnavailableError
from app.core.logging import get_logger
from app.integrations.zory_orders import ZoryOrdersClient
from app.repositories.products import ProductRepository
from app.schemas.furniture_finder import ShopperCredentials
from app.schemas.language import ReplyLanguage
from app.schemas.orders import (
    KNOWN_CHANGES,
    AddressField,
    ChangeMade,
    EditQuote,
    OrderChange,
    OrderItemView,
    OrderLine,
    OrderPresentation,
    OrderRefund,
    OrderRequest,
    OrdersFound,
    OrderShipment,
    OrderShipmentView,
    OrderSummary,
    OrderSupportState,
    PendingOrderChange,
    ReadOrder,
    ways_in_of,
)
from app.schemas.retailer import RetailerContext
from app.services.order_words import (
    ORDER_STATUS,
    PAYMENT_STATUS,
    SHIPMENT_STATUS,
    delivery_address_label,
    new_address_label,
    status_label,
)

logger = get_logger(__name__)

JsonObject = dict[str, Any]


class OrderService:
    def __init__(self, client: ZoryOrdersClient, repository: ProductRepository) -> None:
        self._client = client
        self._repository = repository

    # ── reading ────────────────────────────────────────────────────────────

    async def look_up(
        self,
        shopper: ShopperCredentials,
        retailer: RetailerContext,
        *,
        order_number: str,
        contact: str | None,
    ) -> OrderSupportState:
        """The order as the platform read it, proved for this shopper.

        Raises `OrderRefusedError` with the platform's code (`order_not_found`,
        `identity_required`, ...) and `OrdersUnavailableError` on an outage.
        """
        answer = await self._client.lookup(shopper, order_number=order_number, contact=contact)
        return await self._record(answer, retailer, contact=contact)

    async def _record(
        self, answer: Mapping[str, Any], retailer: RetailerContext, *, contact: str | None
    ) -> OrderSupportState:
        """A `{order, can, support}` answer as the session keeps it."""
        can = answer.get("can")
        support = answer.get("support")
        return OrderSupportState(
            order=await self._read_order(answer.get("order"), retailer),
            contact=contact or None,
            can={
                str(k): bool(v)
                for k, v in (can.items() if isinstance(can, Mapping) else ())
                if str(k) in KNOWN_CHANGES
            },
            support=tuple(
                str(k)
                for k in (support if isinstance(support, list) else ())
                if str(k) in {r.value for r in OrderRequest}
            ),
            address_fields=tuple(
                AddressField(name=str(row["name"]), required=bool(row.get("required")))
                for row in answer.get("address_fields") or ()
                if isinstance(row, Mapping) and row.get("name")
            ),
            proved=bool(answer.get("proved")),
            view_only=bool(answer.get("view_only")),
            tracking_hidden=answer.get("tracking_hidden") is True,
            ways_in=ways_in_of(answer.get("ways_in")),
            store_sign_in=answer.get("store_sign_in") is not False,
            # The platform gives it only for an order they proved; held to here too.
            delivery_address=_text(answer.get("delivery_address"))
            if answer.get("proved")
            else None,
            address_now=_address_now(answer) if answer.get("proved") else {},
        )

    async def my_orders(
        self, shopper: ShopperCredentials, retailer: RetailerContext
    ) -> OrdersFound:
        """The shopper's orders without them naming one: those placed with the
        contacts they proved, then those proved by number before; one order
        comes read whole (`OrdersFound`)."""
        return await self._listed(await self._client.mine(shopper), retailer)

    async def _listed(self, answer: Mapping[str, Any], retailer: RetailerContext) -> OrdersFound:
        """A `{orders, lookup?}` answer as typed."""
        lookup = answer.get("lookup")
        return OrdersFound(
            orders=tuple(
                _summary(row) for row in answer.get("orders") or () if isinstance(row, Mapping)
            ),
            order=(
                await self._record(lookup, retailer, contact=None)
                if isinstance(lookup, Mapping)
                else None
            ),
            ways_in=ways_in_of(answer.get("ways_in")),
            store_sign_in=answer.get("store_sign_in") is not False,
            tracking_hidden=answer.get("tracking_hidden") is True,
        )

    # ── changing ───────────────────────────────────────────────────────────

    async def start_change(
        self,
        shopper: ShopperCredentials,
        record: OrderSupportState,
        *,
        change: OrderChange,
        items: tuple[tuple[str, int], ...] = (),
        reason: str | None = None,
        reason_code: str | None = None,
        address: Mapping[str, Any] | None = None,
    ) -> PendingOrderChange | ChangeMade:
        """Ask the platform for `change`: made at once for a shopper who proved the
        order by a contact of their own (`ChangeMade`), else a code goes to the
        order's email and the change waits on it (`PendingOrderChange`)."""
        if record.order is None:
            raise ValueError("no order on record")
        body: JsonObject = {"order_number": record.order.number, "change": change.value}
        if record.contact:
            body["contact"] = record.contact
        if items:
            body["items"] = [{"variant_id": v, "quantity": q} for v, q in items]
        if reason is not None:
            body["reason"] = reason
        if reason_code is not None:
            body["reason_code"] = reason_code
        if address is not None:
            body["address"] = dict(address)
        answer = await self._client.start_change(shopper, body)
        if answer.get("done"):
            status = answer.get("status")
            return ChangeMade(
                change=change,
                status=status if isinstance(status, str) else None,
                price=_quote(answer.get("price")),
            )
        return PendingOrderChange(
            request_id=str(answer.get("request_id") or ""),
            change=change,
            sent_to=str(answer.get("sent_to") or ""),
            expires_at=_when(answer.get("expires_at")),
            price=_quote(answer.get("price")),
        )

    async def confirm_change(
        self, shopper: ShopperCredentials, pending: PendingOrderChange, *, code: str
    ) -> JsonObject:
        """`{done, status?, price?}` once the code is right."""
        answer = await self._client.confirm_change(
            shopper, request_id=pending.request_id, code=code.strip()
        )
        facts: JsonObject = {"change": pending.change.value, "done": bool(answer.get("done"))}
        if isinstance(answer.get("status"), str):
            facts["status"] = answer["status"]
        quote = _quote(answer.get("price"))
        if quote is not None:
            facts["price"] = quote.model_dump(exclude_none=True)
        return facts

    # ── asking the store ───────────────────────────────────────────────────

    async def send_request(
        self,
        shopper: ShopperCredentials,
        record: OrderSupportState,
        *,
        kind: OrderRequest,
        note: str,
        reply_channel: str,
        reply_contact: str,
        items: tuple[tuple[str, int], ...] = (),
        preferred_date: str | None = None,
        session_id: str | None = None,
    ) -> JsonObject:
        """`{sent, message, message_arabic, fallback_url?}` from the platform."""
        if record.order is None:
            raise ValueError("no order on record")
        body: JsonObject = {
            "order_number": record.order.number,
            "kind": kind.value,
            "note": note,
            "reply_channel": reply_channel,
            "reply_contact": reply_contact,
        }
        if record.contact:
            body["contact"] = record.contact
        if items:
            body["items"] = [{"variant_id": v, "quantity": q} for v, q in items]
        if preferred_date:
            body["preferred_date"] = preferred_date
        if session_id:
            body["session_id"] = session_id
        return await self._client.ticket(shopper, body)

    # ── reading the platform's shapes ──────────────────────────────────────

    async def _read_order(self, raw: Any, retailer: RetailerContext) -> ReadOrder:
        if not isinstance(raw, Mapping) or not raw.get("number"):
            raise OrdersUnavailableError(step="lookup", reason="order_without_number")
        items_raw = [i for i in (raw.get("items") or ()) if isinstance(i, Mapping)]
        public_ids = [str(i["product"]) for i in items_raw if i.get("product")]
        ours = await self._repository.ids_for_public_ids(public_ids, retailer) if public_ids else {}
        items = []
        for item in items_raw:
            product_id = ours.get(str(item["product"])) if item.get("product") else None
            items.append(
                OrderLine(
                    title=str(item.get("title") or ""),
                    variant=_text(item.get("variant")),
                    quantity=_count(item.get("quantity")),
                    image_url=_text(item.get("image_url")),
                    available=bool(item.get("available")) and product_id is not None,
                    warranty_until=_text(item.get("warranty_until")),
                    variant_id=_text(item.get("variant_id")),
                    product_id=product_id,
                )
            )
        return ReadOrder(
            number=str(raw["number"]),
            placed_at=_text(raw.get("placed_at")),
            status=_text(raw.get("status")),
            payment_status=_text(raw.get("payment_status")),
            total=_text(raw.get("total")),
            currency=_text(raw.get("currency")),
            items=tuple(items),
            shipments=tuple(
                OrderShipment(**_known(s, OrderShipment))
                for s in (raw.get("shipments") or ())
                if isinstance(s, Mapping)
            ),
            refunds=tuple(
                OrderRefund(**_known(r, OrderRefund))
                for r in (raw.get("refunds") or ())
                if isinstance(r, Mapping)
            ),
        )


def presentation(
    record: OrderSupportState, language: ReplyLanguage | None = None
) -> OrderPresentation | None:
    """The order card a client draws, its statuses worded in the reply's
    language; None while no order is in hand."""
    order = record.order
    if order is None:
        return None
    sent = record.address_sent
    # A change made here since it was read leaves it out of date.
    goes_to = None if record.stale else record.delivery_address
    if goes_to and sent and sent.made:
        # The store's own is the new one now: said once.
        sent = None
    return OrderPresentation(
        number=order.number,
        placed_at=order.placed_at,
        status=order.status,
        status_label=status_label(ORDER_STATUS, order.status, language),
        payment_status=order.payment_status,
        payment_status_label=status_label(PAYMENT_STATUS, order.payment_status, language),
        total=order.total,
        currency=order.currency,
        items=tuple(
            OrderItemView(
                position=n,
                title=item.title,
                variant=item.variant,
                quantity=item.quantity,
                image_url=item.image_url,
                available=item.available,
                warranty_until=item.warranty_until,
            )
            for n, item in enumerate(order.items, start=1)
        ),
        shipments=tuple(
            OrderShipmentView(
                **s.model_dump(), status_label=status_label(SHIPMENT_STATUS, s.status, language)
            )
            for s in order.shipments
        ),
        refunds=order.refunds,
        delivery_address=goes_to,
        delivery_address_label=delivery_address_label(language) if goes_to else None,
        new_address=sent.text if sent else None,
        new_address_label=new_address_label(made=sent.made, language=language) if sent else None,
        changes_possible_here=record.changes_possible,
        requests_to_the_store=record.support,
    )


def _summary(row: Mapping[str, Any]) -> OrderSummary:
    lines = []
    for item in row.get("items") or ():
        if not isinstance(item, Mapping):
            continue
        title = str(item.get("title") or "")
        variant = _text(item.get("variant"))
        suffix = f" ({variant})" if variant else ""
        lines.append(f"{_count(item.get('quantity')) or 1} x {title}{suffix}")
    return OrderSummary(
        number=str(row.get("number") or ""),
        placed_at=_text(row.get("placed_at")),
        status=_text(row.get("status")),
        payment_status=_text(row.get("payment_status")),
        total=_text(row.get("total")),
        currency=_text(row.get("currency")),
        items=tuple(lines),
    )


def _quote(raw: Any) -> EditQuote | None:
    if not isinstance(raw, Mapping):
        return None
    return EditQuote(**_known(raw, EditQuote))


def _known(raw: Mapping[str, Any], model: type[Any]) -> dict[str, str | None]:
    """The fields `model` has, each as text or None - a key the platform adds
    later is left out rather than refused."""
    return {name: _text(raw.get(name)) for name in model.model_fields}


def _count(value: Any) -> int:
    """A quantity as the platform wrote it - "2", 2, "2.0" - never below zero;
    an unreadable one is zero rather than a broken turn."""
    try:
        return max(0, int(float(str(value).strip())))
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


MAX_ADDRESS_NOW_FIELDS = 20


def _address_now(answer: Mapping[str, Any]) -> dict[str, str]:
    """The platform's `address_now` - where the order goes, by the address
    form's fields - held to short text by field name; {} for anything else."""
    now = answer.get("address_now")
    if not isinstance(now, Mapping):
        return {}
    kept: dict[str, str] = {}
    for name, value in list(now.items())[:MAX_ADDRESS_NOW_FIELDS]:
        if (
            isinstance(name, str)
            and name.isidentifier()
            and len(name) <= 40
            and isinstance(value, str)
            and 0 < len(value.strip()) <= 255
        ):
            kept[name] = value.strip()
    return kept


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
