"""What every agent is told about the session, each turn (CLAUDE.md 17.2).

Everything the customer has touched or said - the screen, the cart, every
budget on record, the running search, the room, what they liked, their taste,
what is waiting on their answer - and nothing of the catalogue beyond it. It is
a projection of `AgentStateV1` read fresh from the catalog, never written back.

No product id, URL or store appears: products are named by their place on the
screen, in the cart, in the liked list or in an offer, exactly as the customer
sees them (CLAUDE.md 17.1). Money is summed by code, so a total an agent says is
a total code made.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.discovery import DimensionConstraintKind, ProductSort
from app.schemas.geometry import RoomMeasurementRole
from app.schemas.seating_solution import SeatingShape
from app.taxonomy.dimensions import DimensionRole, FloorSide


class _Brief(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BriefProduct(_Brief):
    """One product as its card shows it."""

    card: int | None = Field(default=None, ge=1)
    in_cart: int | None = Field(default=None, ge=1)
    """How many of it their cart already holds, when it holds it: it is never
    offered to be added again - more only when they ask (2026-12-30)."""
    name: str
    name_ar: str | None = None
    """The store's Arabic name, when the reply is in Arabic - the name the
    customer's card shows (CLAUDE.md 25)."""
    kind: str | None
    price: str
    currency: str
    colour: str | None = None
    styles: tuple[str, ...] | None = None
    seats: int | None = None
    size_cm: dict[str, str] | None = None
    main_material: str | None = None
    """The one material the store records - many pieces have more than one, so
    it is said as the main material, never as all it is made of."""
    weight_kg: str | None = None
    """The weight the store lists, as the card shows it - so "under 3 kg" is
    read from the cards, never from a closer look at each."""
    was_price: str | None = None
    saving: str | None = None
    percent_off: int | None = None
    """A checked reduction: the old price, the saving on one and the whole
    percent."""
    features: dict[str, str] | None = None
    """What it is listed with, by feature; one asked for that the store does
    not say is "not listed" - never a no (CLAUDE.md 39)."""


class CartLine(BriefProduct):
    pick: int = Field(ge=1)
    """Its place in the cart - what a `picked` reference names."""
    quantity: int = Field(ge=1)
    line_total: str
    line_saving: str | None = None
    """The saving on the whole line - `saving` times the quantity, worked out in
    code, so "you save 600 on three" is a figure the facts hold."""
    room: str | None = None
    """The room it was bought for, when it is one of a room's pieces."""


class MoneyTotal(_Brief):
    currency: str
    amount: str


class CartBrief(_Brief):
    lines: tuple[CartLine, ...] = ()
    items: int = Field(default=0, ge=0)
    totals: tuple[MoneyTotal, ...] = ()
    """One per currency, never converted."""
    not_priced: int | None = Field(default=None, ge=1)
    """Products in the cart the catalog did not return just now - still in
    the cart, but left out of the lines and the totals. Never "an empty cart"."""


class Budget(_Brief):
    """A money bound on record, and what it bounds - a kind's is the budget they
    gave for that kind, brought back when they search it again."""

    applies_to: Literal["search", "room", "seating", "kind"]
    kind: str | None = None
    """With `applies_to` kind: the kind, in customer words."""
    currency: str
    at_least: str | None = None
    at_most: str | None = None


class SizeBrief(_Brief):
    measures: DimensionRole
    side: FloorSide | None = None
    kind: DimensionConstraintKind
    min_cm: str | None = None
    max_cm: str | None = None
    target_cm: str | None = None


class SizePair(_Brief):
    first_cm: str
    second_cm: str


class SearchBrief(_Brief):
    """The search the cards on screen came from, exactly as it ran."""

    kind: str
    also_showing: tuple[str, ...] | None = None
    """Types code searched beside the one asked for (sofa sets beside sofas)."""
    only_this_type: bool | None = None
    colours_required: tuple[str, ...] | None = None
    styles_required: tuple[str, ...] | None = None
    colours_preferred: tuple[str, ...] | None = None
    styles_preferred: tuple[str, ...] | None = None
    features_required: tuple[str, ...] | None = None
    features_preferred: tuple[str, ...] | None = None
    wording: str | None = None
    """Their descriptive words, which rank by meaning and filter nothing."""
    seats_at_least: int | None = None
    seats_at_most: int | None = None
    head_count: int | None = None
    """How many usually sit there: orders, never filters."""
    sizes: tuple[SizeBrief, ...] | None = None
    size_pair: SizePair | None = None
    sort: ProductSort | None = None


class RoomSizeBrief(_Brief):
    measures: RoomMeasurementRole
    cm: str
    label: str | None = None


class WallBrief(_Brief):
    """A wall as they described it: its length and what is on it."""

    wall: str
    cm: str | None = None
    has: tuple[str, ...] | None = None
    note: str | None = None


class RoomBrief(_Brief):
    """The room being designed - what they told us, and the plan once built."""

    room: str
    kind: str | None = None
    size: tuple[RoomSizeBrief, ...] | None = None
    size_known: bool | None = None
    """Its length and width are on record."""
    size_declined: bool | None = None
    """They would rather not give its size: do not ask again."""
    palette: tuple[str, ...] | None = None
    """The room's colours as designed."""
    purpose: str | None = None
    already_own: tuple[str, ...] | None = None
    """What they said they already have for this room: designed around,
    never bought."""
    """What the room is mostly for, in their words."""
    layout_idea: str | None = None
    """How Nora arranged it, in her words."""
    walls: tuple[WallBrief, ...] | None = None
    head_count: int | None = None
    pieces_chosen: tuple[str, ...] | None = None
    colours: tuple[str, ...] | None = None
    styles: tuple[str, ...] | None = None
    built_around_picks: tuple[int, ...] | None = None
    """Cart places of the picks the room was built around."""
    in_cart: bool | None = None
    plan: dict[str, Any] | None = None
    """The built room as the room engine reports it: pieces by card, totals."""
    placements: list[dict[str, Any]] | None = None
    """Where Nora would put each piece on their walls, and why - words only."""
    next_sizes: list[dict[str, Any]] | None = None
    """The designer's sizes for the pieces the room wants next: search at one
    with `designer_size`."""


class FinishedRoomBrief(_Brief):
    room: str
    cart_picks: tuple[int, ...] = ()


class TasteBrief(_Brief):
    """What they said they like and would rather avoid. It orders, never filters."""

    colours: tuple[str, ...] | None = None
    styles: tuple[str, ...] | None = None
    materials: tuple[str, ...] | None = None
    avoid_colours: tuple[str, ...] | None = None
    avoid_styles: tuple[str, ...] | None = None
    avoid_materials: tuple[str, ...] | None = None
    shopping_for_room: str | None = None


class RememberedBudget(_Brief):
    currency: str
    at_least: str | None = None
    at_most: str | None = None


class RememberedKindBudgetBrief(_Brief):
    """A budget they gave for a kind in an earlier chat here."""

    kind: str
    currency: str
    at_least: str | None = None
    at_most: str | None = None


class RememberedRoomBrief(_Brief):
    """A room they told us about, or had designed, in an earlier chat here."""

    room: str
    kind: str | None = None
    size: tuple[RoomSizeBrief, ...] | None = None
    size_declined: bool | None = None
    walls: tuple[WallBrief, ...] | None = None
    budget: RememberedBudget | None = None
    """What they set for it then - confirmed before it is used again."""
    head_count: int | None = None
    purpose: str | None = None
    already_own: tuple[str, ...] | None = None
    palette: tuple[str, ...] | None = None
    """The colours and styles Nora designed it in - the room's, not their taste."""
    designed_pieces: int | None = None
    """How many products its last design had."""
    cart_picks: tuple[int, ...] | None = None
    """Cart places of its designed products still in the cart."""
    in_cart: bool | None = None
    finished: bool | None = None


class NoteBrief(_Brief):
    topic: str
    said: str
    """In their words - quoted or followed, never a source of figures."""


class AboutThemBrief(_Brief):
    """What they told us about their home and life, and their first name -
    from this chat and earlier ones. It guides, never filters."""

    first_name: str | None = None
    notes: tuple[NoteBrief, ...] | None = None
    """Numbered by place (1 = the first) - what note_about_them forget names."""


class SignalBrief(_Brief):
    kind: str
    what: str | None = None
    about: str | None = None
    product: str | None = None
    """The product it is about, by name."""


class SignalsBrief(_Brief):
    """How they said they feel in this chat - react to it; none of it is from
    earlier chats."""

    noted: tuple[SignalBrief, ...] = ()


class KnownFromBefore(_Brief):
    """They chatted with us before in this store. Their rooms from then are
    here; their taste, sizes and notes from then are already in taste,
    saved_sizes and about_them."""

    returning: Literal[True] = True
    rooms: tuple[RememberedRoomBrief, ...] | None = None
    budgets: tuple[RememberedKindBudgetBrief, ...] | None = None
    """What they said they would spend on a kind then - said back only when
    they ask about their budget, never used unless they say it still holds."""
    just_signed_in: Literal[True] | None = None
    """They signed in during this chat and their account brought what it knew:
    this reply welcomes them back, once."""


class SavedSizes(_Brief):
    """Sizes they gave for a type, brought back when they search it again."""

    kind: str
    sizes: tuple[SizeBrief, ...] = ()
    size_pair: SizePair | None = None


class SeatingPiece(_Brief):
    name: str
    kind: str | None
    seats: int | None = None
    quantity: int = Field(ge=1)
    price: str
    currency: str
    was_price: str | None = None
    percent_off: int | None = None


class SeatingOption(_Brief):
    option: int = Field(ge=1)
    shape: SeatingShape
    pieces: tuple[SeatingPiece, ...]
    total: str | None = None
    turned_down: bool | None = None


class SeatingBrief(_Brief):
    seats: int
    budget: str | None = None
    currency: str | None = None
    options: tuple[SeatingOption, ...] = ()
    chosen: SeatingOption | None = None


class OverBudgetOffer(_Brief):
    """A dearer piece held until they say yes - nothing in the room has changed."""

    room_piece: int | None = None
    adding_piece: str | None = None
    product: BriefProduct | None = None
    room_total_if_accepted: str | None = None
    currency: str | None = None
    stage: str


class GoalMember(_Brief):
    pick: int = Field(ge=1)
    """Its place in the cart."""
    name: str
    kind: str | None
    seats: int | None = None
    quantity: int = Field(ge=1)


class GoalBrief(_Brief):
    """A goal and how far it has come - counted by code, judged by the agent."""

    goal: int = Field(ge=1)
    kind: str
    status: str
    summary: str
    room: str | None = None
    for_kind: str | None = None
    seats: int | None = None
    seats_covered: int | None = None
    """Seats its members in the cart give, from their recorded seat counts."""
    seats_left: int | None = None
    count: int | None = None
    """For a piece: how many they want."""
    pieces_covered: int | None = None
    """For a piece: how many of its kind are in the cart for it."""
    pieces_left: int | None = None
    members: tuple[GoalMember, ...] = ()


class PlannedKindBrief(_Brief):
    kind: str
    colours: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    pushed_down: tuple[str, ...] = ()
    sized_to_the_piece: bool | None = None


class DesignerPlanBrief(_Brief):
    """What Nora planned to go with their newest pick: the kinds, and the look
    each search of them leans to - a chip's page and their own words alike
    (CLAUDE.md 10.3)."""

    beside: str
    kinds: tuple[PlannedKindBrief, ...]


class OrderLineBrief(_Brief):
    """One line of the shopper's order, named by its place on it."""

    position: int = Field(ge=1)
    name: str
    variant: str | None = None
    quantity: int
    warranty_until: str | None = None
    still_sold_here: bool = False
    """The store still lists it: ordered_product_details can show it, and Sara
    can add it to the cart again from there."""


class OrderShipmentBrief(_Brief):
    status: str | None = None
    carrier: str | None = None
    tracking_number: str | None = None
    tracking_url: str | None = None
    shipped_at: str | None = None
    estimated_delivery_at: str | None = None
    delivered_at: str | None = None


class OrderRefundBrief(_Brief):
    amount: str | None = None
    currency: str | None = None
    refunded_at: str | None = None


class OrderBrief(_Brief):
    """The order after purchase this chat is about, as it was read from the
    store - never the contact it was proved with (CLAUDE.md 38)."""

    number: str
    placed_at: str | None = None
    status: str | None = None
    """Absent where the store gave none the platform can read: said to be
    unavailable, never guessed."""
    payment_status: str | None = None
    total: str | None = None
    currency: str | None = None
    lines: tuple[OrderLineBrief, ...] = ()
    shipments: tuple[OrderShipmentBrief, ...] = ()
    refunds: tuple[OrderRefundBrief, ...] = ()
    view_only: bool = False
    """Opened by its number alone: they may read it."""
    if_they_want_more_than_to_read_it: str | None = None
    """What to do then, on a `view_only` order: said here because an empty list
    of changes reads as "cannot be changed", which nobody knows yet."""
    status_and_tracking: str | None = None
    """Why `status` and `shipments` are absent for a guest, where the store
    shows them only to signed-in shoppers; None otherwise."""
    changes_possible_here: tuple[str, ...] | None = ()
    """What change_order may do now, as the platform said when it was read; None
    on a `view_only` order, where it is not known until they prove it."""
    address_on_file: bool = False
    """The shopper filled in a new address on the form: change_order uses it."""
    reply_contact_on_file: str | None = None
    """"whatsapp" or "email": where the store should reply, from the form."""
    change_needs_code: bool = True
    """Whether a change waits on a code emailed to the order's address - False
    for a shopper who proved the order by a contact of their own: say so
    before their yes."""
    only_the_store_can: tuple[str, ...] = ()
    """Changes the platform knows but will not make here: the store's team."""
    requests_to_the_store: tuple[str, ...] | None = ()
    """What ask_store_about_order may send about it; None as above."""
    changed_since_read: bool = False
    """A change was made here since: look it up again before saying its status."""
    changes_made_in_this_chat: tuple[str, ...] = ()
    """Changes made to it in this chat: done, and never denied later."""
    only_asked_the_store_for: tuple[str, ...] = ()
    """Changes the store was asked for in this chat and makes itself: never said
    to be done."""
    new_address_on_the_card: bool = False
    """The order card beneath the reply shows the new address they entered; no
    agent is shown it."""
    delivery_address_on_the_card: bool = False
    """The order card shows where the order goes now; no agent is shown it."""
    delivery_address_needs_their_own_contact: bool = False
    """It is hidden: they opened the order without being signed in or verified
    with its own email or phone."""


class OrderChangeBrief(_Brief):
    """A change whose code went to the order's email, waiting on the code."""

    change: str
    code_sent_to: str
    expires_at: str | None = None
    code_entered: bool = False
    """The shopper entered the code in the card: confirm_order_change sends it."""
    code_expired: bool = False
    """Its code can no longer be used and its card is gone: offer to send a new one."""


class PendingBrief(_Brief):
    seating: SeatingBrief | None = None
    over_budget_offer: OverBudgetOffer | None = None
    options_on_screen_for_room_piece: int | None = None
    order_change: OrderChangeBrief | None = None


class RoomInDoubt(_Brief):
    """A cart piece whose room is not known while another room is in the cart
    (CLAUDE.md 36) - asked before designing a room around it."""

    pick: int = Field(ge=1)
    name: str
    kind: str | None = None


class RoomsInDoubt(_Brief):
    ask_about: tuple[RoomInDoubt, ...]
    known: dict[str, tuple[str, ...]] = {}
    """What is already known to be in each room ("bedroom": bed, nightstand)."""


class PictureBrief(_Brief):
    """The newest room picture the customer was shown, and what was in it."""

    shows: str
    """`one product`, `the room package` or `pieces from the catalogue`."""
    pieces: tuple[BriefProduct, ...]
    """Numbered as the picture lists them - what a `picture_piece` reference
    names - each with how many were drawn when more than one."""
    quantities: dict[str, int] | None = None
    """By piece number, where more than one of it was drawn."""
    room: str | None = None
    """The room it was drawn in - its type, style and size - or `their own photo`."""
    view: str | None = None


class PhotoBrief(_Brief):
    """The photo sent in this chat - what it is, never the picture
    (docs/photos-and-cart-pictures-plan.md D2, D3)."""

    sent_now: bool
    """It came with this message - "this" in their words is this photo."""
    is_room: Literal["yes", "no", "not known"]
    """The room check's answer. "not known" is never "not a room"."""
    can_show: Literal["the designed room", "the cart", "nothing"]
    """What could be drawn into it, when it is a room."""
    pieces_found: tuple[str, ...] | None = None
    """What the finder found in it, numbered as `find_in_photo`'s `number`
    names them ("2: carpet"), once it looked - in the detector's words."""


class PlanRoomBrief(_Brief):
    """One room of their floor plan, as read from it (app/schemas/floor_plan.py)."""

    number: int
    """What `use_plan_room` names it by."""
    label: str
    """Its name on the plan."""
    length_cm: str | None = None
    width_cm: str | None = None
    """The sizes written on the plan, the longer first - absent when the plan
    writes none, never measured off the drawing."""
    area_m2: str | None = None
    """Length times width in square metres, worked out in code - absent when a
    size is."""
    doors_on: tuple[str, ...] | None = None
    windows_on: tuple[str, ...] | None = None
    """The sides with a door or window, as the plan is drawn."""
    in_use: bool | None = None
    """This is the room on record - the one being designed and fitted."""


class FloorPlanBrief(_Brief):
    """The floor plan they sent in this chat - its rooms, never the picture."""

    sent_now: bool
    """It came with this message - "this" in their words is the plan."""
    rooms: tuple[PlanRoomBrief, ...] = ()
    rooms_area_m2: str | None = None
    """The rooms' areas added up, in square metres - only the rooms with both
    sizes written; walls and unlabelled space are not in it."""
    rooms_without_size: int | None = None
    """How many rooms have no size written, so are not in rooms_area_m2."""
    can_look: bool
    """look_at_floor_plan can answer more about it (the picture is kept)."""


class KindsGridBrief(_Brief):
    """The cards on screen are a grid of kinds beside one piece - one product
    per kind that goes with it - not a list of products, so nothing pages from
    it. "I don't like these", "show more", "I already have these": Nora plans
    other kinds for that piece and Salman shows them, the kinds already offered
    left out; a kind they name is its own page (known issue 46)."""

    beside: str
    beside_in_cart: int | None = None
    """Its place in their cart (picked_ordinal), when it is in it."""
    kinds_shown: tuple[str, ...]
    offered_before: tuple[str, ...] | None = None
    """Kinds earlier grids beside it showed - left out too."""


class SessionBrief(_Brief):
    language: str
    store_currency: str | None = None
    rooms_store_can_design: tuple[str, ...] | None = None
    """The reviewed rooms this store stocks every must-have of - the rooms to
    offer when they want one designed (room_pieces_v1.yaml must_have)."""
    rooms_store_cannot_design: dict[str, tuple[str, ...]] | None = None
    """The reviewed rooms it cannot, each with what it has none of ("home
    office": office table, office chair) - said at once if they ask for one."""
    catalog_unavailable: bool | None = None
    cards_on_screen: tuple[BriefProduct, ...] = ()
    cards_shown_first: int | None = None
    """How many of cards_on_screen the screen shows first, Show more revealing
    the rest - set only when some are still behind it. Recommend among those;
    a later card only when they name it."""
    grid_of_kinds: KindsGridBrief | None = None
    comparison_columns: tuple[BriefProduct, ...] | None = None
    in_focus: BriefProduct | None = None
    cart: CartBrief = CartBrief()
    budgets: tuple[Budget, ...] | None = None
    search: SearchBrief | None = None
    goals: tuple[GoalBrief, ...] | None = None
    rooms_in_doubt: RoomsInDoubt | None = None
    """Cart pieces whose room is unknown while the cart holds another room's."""
    """What they are working toward, and how far each has come."""
    room: RoomBrief | None = None
    finished_rooms: tuple[FinishedRoomBrief, ...] | None = None
    liked: tuple[BriefProduct, ...] | None = None
    """Numbered by their place in the liked list - what a `liked` reference names."""
    turned_down: tuple[BriefProduct, ...] | None = None
    """What they turned down, in the order they did - what a `turned_down_product`
    reference names. Every search leaves these out until they like one, add
    it or ask to see it again."""
    seen_before: tuple[BriefProduct, ...] | None = None
    """The latest products shown to them, in the order they saw them, in this
    chat or an earlier one - what a `seen_before` reference names."""
    picture_on_screen: PictureBrief | None = None
    """The newest room picture they were shown, however it was asked for."""
    photo_on_record: PhotoBrief | None = None
    """The photo they sent in this chat, when there is one."""
    floor_plan: FloorPlanBrief | None = None
    """The floor plan they sent in this chat, when there is one - Nora's."""
    taste: TasteBrief | None = None
    signals: SignalsBrief | None = None
    about_them: AboutThemBrief | None = None
    known_from_before: KnownFromBefore | None = None
    """What they told us in earlier chats in this store."""
    designer_plan: DesignerPlanBrief | None = None
    """Nora's plan beside their newest pick, while it is their newest: a
    planned kind is searched in its look without asking about the look."""
    saved_sizes: tuple[SavedSizes, ...] | None = None
    shopper_identity: str | None = None
    """Who the shopper is to the store: `anonymous`, `signed_in` or
    `phone_verified` (CLAUDE.md 38). An anonymous shopper is offered a sign-in
    or a phone check before an order is looked up; the others give only the
    order number. None where no gateway said (orders cannot be looked up)."""
    orders_on_record: tuple[str, ...] | None = None
    """Order numbers the platform listed for this shopper - proved before, or
    placed with their verified phone - each a look_up_order with no contact."""
    orders_in_short: tuple[str, ...] | None = None
    """Each of several orders with its status and lines, so "the carpet I
    ordered" is known for the order that holds it."""
    order: OrderBrief | None = None
    pending: PendingBrief | None = None

    def context(self) -> dict[str, Any]:
        """The brief as the model reads it: JSON, with nothing empty."""
        return self.model_dump(mode="json", exclude_none=True)
