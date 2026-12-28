"""A shopper's own order after purchase, as the main platform reads it.

The facts are the platform's (Zory backend, `ecommerce_stores/core/orders*`),
never ours: the order is read live from the store the shopper's widget session
names, once the shopper has proved it is theirs. What is kept here is the order
as read, what the platform said may be changed, and what waits on a code -
never the address, email or phone (CLAUDE.md 38).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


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

PROVE_IT_FIRST = "sign_in_or_verify_first"
"""They may read the order, not act on it: the card to prove it is drawn."""

ORDER_TOOLS = frozenset(
    {
        "look_up_order",
        "my_orders",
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

WAYS_IN = ("email", "phone")
"""How a shopper may prove an order is theirs, as the platform names them."""


def ways_in_of(raw: object) -> tuple[str, ...]:
    """The ways in a platform answer names, only those known here."""
    return tuple(str(w) for w in raw if w in WAYS_IN) if isinstance(raw, list | tuple) else ()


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


def in_short(orders: Sequence[OrderSummary]) -> tuple[str, ...]:
    """What tells several orders apart, each as "#1052 (delivered): 2 x Oslo
    Sofa"; none for a single order, or one whose lines the platform did not send."""
    if len(orders) < 2:
        return ()
    return tuple(
        f"{o.number}{f' ({o.status})' if o.status else ''}: {', '.join(o.items)}"
        for o in orders
        if o.items
    )


class EditQuote(_Frozen):
    """What an edit costs, as the platform priced it."""

    new_total: str | None = None
    currency: str | None = None
    to_pay: str | None = None
    to_refund: str | None = None


class ChangeMade(_Frozen):
    """What the platform did at once - the shopper had proved the order by a
    contact of their own, so no code was needed. `status` "requested": it only
    asked the store, which has changed nothing yet - a return it still
    approves, or on Salla a new address it still applies itself."""

    change: OrderChange
    status: str | None = None
    price: EditQuote | None = None


class NationalAddress(_Frozen):
    """The rest of a Saudi National Address, where the store takes one whole:
    its city and district by the store platform's own ids, the codes on it and
    the pin. The platform checks each and refuses a wrong one, so the form
    comes back; these are only bounds."""

    city_id: int
    district_id: int
    district: str = Field(min_length=1, max_length=255)
    short_address: str = Field(max_length=20)
    building_number: str = Field(max_length=10)
    additional_number: str = Field(max_length=10)
    latitude: float
    longitude: float


class NewAddress(_Frozen):
    """A new delivery address, as the widget's form sent it - never typed into
    the chat, never shown to a model."""

    address1: str = Field(min_length=1, max_length=255)
    city: str = Field(min_length=1, max_length=255)
    country_code: str = Field(pattern=r"^[A-Za-z]{2}$")
    address2: str | None = Field(default=None, max_length=255)
    province_code: str | None = Field(default=None, max_length=100)
    zip: str | None = Field(default=None, max_length=20)
    first_name: str | None = Field(default=None, max_length=255)
    last_name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=30)
    national: NationalAddress | None = None


class AddressSent(_Frozen):
    """The new delivery address the shopper gave for the order in hand, after it
    was used: drawn on their order card, shown to no model. `made` False: the
    store was only asked for it and has changed nothing yet."""

    text: str
    made: bool


class ReplyContact(_Frozen):
    """Where the store's team should answer a request, as the widget's form sent it."""

    channel: Literal["whatsapp", "email"]
    contact: str = Field(min_length=3, max_length=MAX_CONTACT_CHARS)


class OrderAction(_Frozen):
    """What the widget's order cards send back with a turn, never as chat text
    (docs/widget-display-contract.md 6.4): the code emailed for a change, a new
    address, where the store should reply, the card dismissed - or
    `contact_not_found`: the email or phone they typed in the ways-in card has
    no orders here, so the reply offers to try again or contact the store."""

    kind: Literal["code", "address", "reply_contact", "cancel", "contact_not_found"]
    code: str | None = Field(default=None, pattern=r"^\s*\d{4,8}\s*$")
    address: NewAddress | None = None
    reply: ReplyContact | None = None
    card: Literal["code", "address", "reply_contact"] | None = None
    """Whose Cancel it was: a form's closes only that form; the code card's (or
    none named) drops the change waiting on its code."""

    @model_validator(mode="after")
    def _carries_what_its_kind_needs(self) -> OrderAction:
        needed = {"code": self.code, "address": self.address, "reply_contact": self.reply}
        if self.kind in needed and needed[self.kind] is None:
            raise ValueError(f"an order action of kind {self.kind} carries its value")
        return self


class PendingOrderChange(_Frozen):
    """A change whose code went to the order's email, waiting on the code."""

    request_id: str
    """The platform's request, for `confirm`. Shown to no model."""
    change: OrderChange
    sent_to: str
    """The order's email, masked by the platform."""
    expires_at: datetime | None = None
    price: EditQuote | None = None

    def expired(self, now: datetime) -> bool:
        """Whether its code can no longer be used."""
        return self.expires_at is not None and self.expires_at <= now


class AddressField(_Frozen):
    """A field of the address form, as the store's platform asks for it."""

    name: str
    required: bool = False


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
    address_fields: tuple[AddressField, ...] = ()
    """What the form for a new address asks, as the store's platform takes one."""
    delivery_address: str | None = None
    """Where the order goes now, on one line, for its card only - shown to no
    model. Only for a shopper who `proved` the order by their own contact."""
    address_now: dict[str, str] = Field(default_factory=dict)
    """Where the order goes now, as the address form's fields hold it
    (`{field: value}`), for the form to start from - shown to no model. Only
    for a shopper who `proved` the order by their own contact."""
    proved: bool = False
    """The shopper proved this order by a contact of their own (the platform's
    `proved`): a change is made at once, with no emailed code."""
    view_only: bool = False
    """Opened by its number alone, with nothing proving it theirs: to read, and
    nothing changed or asked of the store about it until they prove it."""
    tracking_hidden: bool = False
    """The store shows an order's status and parcels only to shoppers signed in
    to it, and this one is a guest: `order` comes without them. Changes and
    requests to the store go on as usual."""
    ways_in: tuple[str, ...] = ()
    """For a `view_only` order, how this store's platform lets them prove it:
    "email", "phone"."""
    store_sign_in: bool = True
    """False where the store's platform gives no sign-in the widget can trust
    (Zid, Magento): a guest is offered only to verify."""
    asked_before_proof: str | None = None
    """What they asked for on a `view_only` order - a change or a request to the
    store - so it goes on once they have signed in or verified."""
    told_not_theirs: bool = False
    """They proved an email or phone that order was not placed with, and were
    told so: asking again with the same orders found is a wish to see those."""
    stale: bool = False
    """A change was made here since the order was read: it is read again before
    its status is stated, and `can` is emptied until then."""
    pending_change: PendingOrderChange | None = None
    orders_listed: tuple[OrderSummary, ...] = ()
    asked_of_store: tuple[OrderChange, ...] = ()
    """Changes the store was only asked for on this order: not made until the
    store makes them, whatever is read of the order meanwhile."""
    changes_made: tuple[OrderChange, ...] = ()
    """Changes made to this order in this chat, so a later question about one
    is never answered as if nothing had changed."""
    address_sent: AddressSent | None = None
    """The last new address used for this order, for its card only."""
    empty_searches: int = 0
    """How many times in a row a search for their orders found none: from the
    second, the store's contacts are offered beside the card to try again."""
    code_entered: str | None = None
    """The code the shopper typed into the code card for the change waiting on
    it - shown to no model; `confirm_order_change` sends it."""
    address_on_file: NewAddress | None = None
    """The new address the shopper filled in on the address form, for
    `change_order` - shown to no model, gone once the change is made."""
    reply_on_file: ReplyContact | None = None
    """Where the store should reply, from the reply form, for
    `ask_store_about_order` - shown to no model, gone once it is sent."""

    @property
    def changes_possible(self) -> tuple[str, ...]:
        """What `change_order` may do now, as the platform said when it was read."""
        return tuple(c.value for c in OrderChange if self.can.get(c.value))


class OrdersFound(_Frozen):
    """A list of the shopper's orders found by their own contacts: the
    summaries, and the one order read whole when it was the only one."""

    orders: tuple[OrderSummary, ...] = ()
    order: OrderSupportState | None = None
    ways_in: tuple[str, ...] = ()
    """With no orders: the contacts this store can find orders by ("email",
    "phone"), for proving another one."""
    store_sign_in: bool = True
    """As `OrderSupportState.store_sign_in`."""
    tracking_hidden: bool = False
    """The orders come without their status: the store shows it only to
    shoppers signed in to it (`OrderSupportState.tracking_hidden`)."""


# ── what a client draws ───────────────────────────────────────────────────────


class OrderItemView(_Frozen):
    position: int = Field(ge=1)
    title: str
    variant: str | None = None
    quantity: int
    image_url: str | None = None
    available: bool = False
    warranty_until: str | None = None


class OrderShipmentView(OrderShipment):
    status_label: str | None = None
    """The status in the reply's language, where it is one the platform names."""


class OrderPresentation(_Frozen):
    """The shopper's order as an order card beneath the reply
    (docs/widget-display-contract.md 6.2). Nothing in it is an id of the
    store's: a line is always its `position`."""

    number: str
    placed_at: str | None = None
    status: str | None = None
    status_label: str | None = None
    """The status in the reply's language; absent for one the platform does not name."""
    payment_status: str | None = None
    payment_status_label: str | None = None
    total: str | None = None
    currency: str | None = None
    items: tuple[OrderItemView, ...] = ()
    shipments: tuple[OrderShipmentView, ...] = ()
    refunds: tuple[OrderRefund, ...] = ()
    delivery_address: str | None = None
    """Where the store has the order going now, on one line; only for a shopper
    signed in or verified with the order's own email or phone."""
    delivery_address_label: str | None = None
    new_address: str | None = None
    """The delivery address the shopper entered here for this order, on one line."""
    new_address_label: str | None = None
    """What became of it, in the reply's language: made, or sent to the store."""
    changes_possible_here: tuple[str, ...] = ()
    requests_to_the_store: tuple[str, ...] = ()


class OrderCodePresentation(_Frozen):
    """A card for the code emailed for a change, beneath every reply while the
    change waits on it (widget contract 6.4): the widget sends what is typed as
    `order_action` `code`, never as chat text."""

    sent_to: str
    expires_at: str | None = None
    label: str
    submit_label: str
    cancel_label: str


class OrderFormField(_Frozen):
    name: str
    label: str
    required: bool = False
    format: Literal[
        "text",
        "country",
        "region",
        "phone",
        "choice",
        "city",
        "district",
        "location",
        "digits",
        "code",
    ] = "text"
    """`region`, `city` and `district` are chosen from the store platform's own lists,
    which the widget reads itself; `location` is a pin on a map; `digits` takes
    exactly `length` digits, `code` exactly `length` letters and digits."""
    choices: tuple[tuple[str, str], ...] = ()
    """For `choice`: (value, label) pairs."""
    length: int | None = None
    value: str | None = Field(default=None, max_length=255)
    """What the field starts with: the order's current address, for a shopper
    who proved it. For `city` and `district`, the place's id on the list."""


class OrderFormPresentation(_Frozen):
    """A form beneath the reply for what an order change or a request to the
    store needs from the shopper - a new address, or where the store should
    reply (widget contract 6.4). Its answers come back as `order_action`."""

    kind: Literal["address", "reply_contact"]
    title: str
    fields: tuple[OrderFormField, ...]
    submit_label: str
    cancel_label: str


class OrderAccessPresentation(_Frozen):
    """How a shopper gets to their orders, drawn as a card beneath the reply:
    sign in to the store (only for one who has proved nothing yet), or verify
    the email or the phone the order was placed with by a code - never the
    order number, which proves nobody. The agent signs nobody in and never
    sees the contact or the code: the widget opens the store's own sign-in, or
    calls the platform's endpoints itself, and the next turn comes already
    signed in or with that contact proved (docs/widget-display-contract.md
    6.3)."""

    reason: Literal["orders"] = "orders"
    sign_in_label: str | None = Field(default=None, min_length=1, max_length=60)
    """Only for a shopper who has proved nothing yet; never for one already
    signed in or phone-verified - they are never asked to sign in again."""
    email_label: str | None = Field(default=None, min_length=1, max_length=60)
    """Absent where the store's platform cannot find orders by email."""
    phone_label: str | None = Field(default=None, min_length=1, max_length=60)
    """Absent where the store's platform cannot find orders by phone."""
    try_again_label: str | None = Field(default=None, min_length=1, max_length=60)
    """With `contact_store_label`, after searches that found nothing: the card
    first offers these two, "Try again" opening the ways above and "Contact the
    store" opening the store's buttons (`ChatPresentation.support`)."""
    contact_store_label: str | None = Field(default=None, min_length=1, max_length=60)
