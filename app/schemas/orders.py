"""A shopper's own order after purchase, as the main platform reads it.

The facts are the platform's (Zory backend, `ecommerce_stores/core/orders*`),
never ours: the order is read live from the store the shopper's widget session
names, once the shopper has proved it is theirs. What is kept here is the order
as read, what the platform said may be changed, and what waits on a code -
never the address, email or phone (CLAUDE.md 38).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class OrderChange(StrEnum):
    """A change the platform can make here: at once for a shopper who proved the
    order by a contact of their own, else once the order's email confirms it."""

    CANCEL = "cancel"
    CHANGE_ADDRESS = "change_address"
    EDIT = "edit"
    RETURN = "return"


EXCHANGE = "exchange"
"""The platform knows exchanges but needs replacement variants nothing here
can name: the store's team does them (`contact_store`)."""

KNOWN_CHANGES = frozenset({*(c.value for c in OrderChange), EXCHANGE})
"""Every change the platform may say yes or no to."""

ORDER_TOOLS = frozenset(
    {
        "look_up_order",
        "my_orders",
        "verify_phone_for_orders",
        "confirm_phone_code",
        "ordered_product_details",
        "change_order",
        "confirm_order_change",
        "ask_store_about_order",
    }
)
"""Faysal's order tools: a turn in which one ran is a turn about an order, so
an anonymous shopper is offered the store's sign-in beside the reply."""


class OrderRequest(StrEnum):
    """A request only the store's people can settle, sent to its support team."""

    DELIVERY_DATE = "delivery_date"
    DAMAGED = "damaged"
    MISSING = "missing"
    WARRANTY_CLAIM = "warranty_claim"
    REPLACEMENT_PARTS = "replacement_parts"
    INSTALLATION = "installation"


ShopperIdentity = Literal["anonymous", "signed_in", "phone_verified"]
"""Who the shopper is, as the gateway read it from their widget session."""

ReturnReason = Literal[
    "changed_my_mind",
    "not_as_described",
    "wrong_item",
    "damaged",
    "too_small",
    "too_big",
    "style",
    "color",
    "arrived_late",
    "other",
]
"""Why items go back, as the platforms' fixed lists have it (`core.order_actions.REASON_CODES`)."""

MAX_NOTE_CHARS = 500
MAX_REASON_CHARS = 300
MAX_ORDER_NUMBER_CHARS = 40
MAX_CONTACT_CHARS = 254


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class OrderLine(_Frozen):
    """One line of the order. `variant_id` and the product ids name the line to
    the platform and to our catalog; they are kept for the tools and shown to
    no model, which names a line by its place on the order."""

    title: str
    variant: str | None = None
    quantity: int = Field(ge=0)
    image_url: str | None = None
    available: bool = False
    """The store still lists it here: it can be shown and ordered again."""
    warranty_until: str | None = None
    variant_id: str | None = None
    product_id: int | None = None


class OrderShipment(_Frozen):
    status: str | None = None
    carrier: str | None = None
    tracking_number: str | None = None
    tracking_url: str | None = None
    shipped_at: str | None = None
    estimated_delivery_at: str | None = None
    delivered_at: str | None = None


class OrderRefund(_Frozen):
    amount: str | None = None
    currency: str | None = None
    refunded_at: str | None = None


class ReadOrder(_Frozen):
    """The order as the platform showed it: no address, email or phone."""

    number: str
    placed_at: str | None = None
    status: str | None = None
    payment_status: str | None = None
    total: str | None = None
    currency: str | None = None
    items: tuple[OrderLine, ...] = ()
    shipments: tuple[OrderShipment, ...] = ()
    refunds: tuple[OrderRefund, ...] = ()


class OrderSummary(_Frozen):
    """An order in one line, from a list of the shopper's orders."""

    number: str
    placed_at: str | None = None
    status: str | None = None
    payment_status: str | None = None
    total: str | None = None
    currency: str | None = None
    items: tuple[str, ...] = ()
    """Each line as "2 x Oslo Sofa (Grey)"."""


class EditQuote(_Frozen):
    """What an edit costs, as the platform priced it."""

    new_total: str | None = None
    currency: str | None = None
    to_pay: str | None = None
    to_refund: str | None = None


class ChangeMade(_Frozen):
    """A change the platform made at once - the shopper had proved the order by
    a contact of their own, so no code was needed (`status` "requested" for a
    return the store still approves)."""

    change: OrderChange
    status: str | None = None
    price: EditQuote | None = None


class PendingOrderChange(_Frozen):
    """A change whose code went to the order's email, waiting on the code."""

    request_id: str
    """The platform's request, for `confirm`. Shown to no model."""
    change: OrderChange
    sent_to: str
    """The order's email, masked by the platform."""
    expires_at: datetime | None = None
    price: EditQuote | None = None


class PendingPhoneCheck(_Frozen):
    """A code sent to a phone the shopper says their orders were placed with."""

    challenge_id: str
    """The platform's challenge, for `verify`. Shown to no model."""
    sent_to: str
    """The phone, masked by the platform."""
    expires_at: datetime | None = None


class OrderSupportState(_Frozen):
    """What this chat knows of the shopper's orders after purchase.

    `order` is the one in hand, once proved; `contact` the email or phone it
    was proved with, for the platform's next call about it (a proved shopper
    needs none, so it may be None) - shown to no model. `orders_listed` are the
    orders the platform listed for them (their verified phone, or those proved
    before), by number.
    """

    order: ReadOrder | None = None
    contact: str | None = None
    can: dict[str, bool] = Field(default_factory=dict)
    support: tuple[str, ...] = ()
    proved: bool = False
    """The shopper proved this order by a contact of their own (the platform's
    `proved`): a change is made at once, with no emailed code."""
    stale: bool = False
    """A change was made here since the order was read: it is read again before
    its status is stated, and `can` is emptied until then."""
    pending_change: PendingOrderChange | None = None
    phone_check: PendingPhoneCheck | None = None
    orders_listed: tuple[OrderSummary, ...] = ()

    @property
    def changes_possible(self) -> tuple[str, ...]:
        """What `change_order` may do now, as the platform said when it was read."""
        return tuple(c.value for c in OrderChange if self.can.get(c.value))


class OrdersFound(_Frozen):
    """A list of the shopper's orders (their own contacts, or a phone just
    proved): the summaries, the one order read whole when it was the only one,
    and `store_unavailable` - the platform's code when the store could not be
    read for them (the phone is verified all the same)."""

    orders: tuple[OrderSummary, ...] = ()
    order: OrderSupportState | None = None
    store_unavailable: str | None = None


# ── what a client draws ───────────────────────────────────────────────────────


class OrderItemView(_Frozen):
    position: int = Field(ge=1)
    title: str
    variant: str | None = None
    quantity: int
    image_url: str | None = None
    available: bool = False
    warranty_until: str | None = None


class OrderPresentation(_Frozen):
    """The shopper's order as an order card beneath the reply
    (docs/widget-display-contract.md 6.2). Nothing in it is an id of the
    store's: a line is always its `position`."""

    number: str
    placed_at: str | None = None
    status: str | None = None
    payment_status: str | None = None
    total: str | None = None
    currency: str | None = None
    items: tuple[OrderItemView, ...] = ()
    shipments: tuple[OrderShipment, ...] = ()
    refunds: tuple[OrderRefund, ...] = ()
    changes_possible_here: tuple[str, ...] = ()
    requests_to_the_store: tuple[str, ...] = ()


class OrderAccessPresentation(_Frozen):
    """The two ways in for an anonymous shopper asking about an order, drawn as
    a card beneath the reply: the store's own sign-in, or a phone verified by
    code. The agent signs nobody in and never sees the code: the widget opens
    the store sign-in, or calls the platform's phone endpoints itself, and the
    next turn comes as a signed-in or phone-verified shopper
    (docs/widget-display-contract.md 6.3)."""

    reason: Literal["orders"] = "orders"
    sign_in_label: str = Field(min_length=1, max_length=60)
    phone_label: str = Field(min_length=1, max_length=60)
