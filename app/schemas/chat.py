"""The public shape of one chat exchange.

Small on purpose. Everything a client renders already exists as an
application-built, customer-safe type; this module adds the envelope around
them and nothing else. Recreating a product DTO here would be a second place
that decides what a customer may see (CLAUDE.md 20.4).

What is deliberately absent from the response is longer than what is present:
no agent state, no decision, no grounding envelope, no retailer context, no
product ids, no prices the application did not compute, no model or prompt
identifiers, and nothing about Redis.

`session_revision` is the one runtime token a client does see. It is not
`bundle_revision`, not a search revision and not agent-state identity - it
counts persisted turns, and its purpose is to let a client say *this is the
session my screen was drawn from* on the next request.
"""

from __future__ import annotations

import re
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_turn import CustomerResponse, RoomSwapContext
from app.schemas.bundle_action import BundleActionRequest
from app.schemas.bundle_presentation import GroundedBundlePresentation
from app.schemas.card_labels import CardLabels
from app.schemas.cart import MAX_STORE_CART_LINES, CartView, StoreCartLine
from app.schemas.catalog_scope import CatalogScoped
from app.schemas.chat_photo import MAX_CHAT_PHOTO_CHARS
from app.schemas.comparison import ProductComparisonResult
from app.schemas.fit_form import FitForm, FitFormAction
from app.schemas.furniture_finder import PhotoPieces
from app.schemas.grounding import GroundedProduct
from app.schemas.language import ReplyLanguage
from app.schemas.orders import (
    OrderAccessPresentation,
    OrderAction,
    OrderCodePresentation,
    OrderFormPresentation,
    OrderPresentation,
    ShopperIdentity,
)
from app.schemas.picks import LikedView, PickView
from app.schemas.product_action import ProductActionRequest
from app.schemas.product_brief import BriefChip, ProductBrief
from app.schemas.product_form import ProductForm, ProductFormAction
from app.schemas.reply_choice import ReplyChoice
from app.schemas.room_form import RoomForm, RoomFormAction
from app.schemas.search_action import SearchActionRequest
from app.schemas.support import SupportActionRequest, SupportPresentation
from app.schemas.turn_facts import TurnFacts
from app.schemas.visualization import RoomRenderPresentation, VisualizationAccess

MAX_MESSAGE_CHARS = 2000
"""A message, not a transcript. Long enough for a detailed request about a
room; short enough that a pasted document cannot become a prompt."""

_SESSION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
"""The same rule the session store enforces when it builds a key.

Checked here as well, so a malformed id is a transport validation failure the
caller can act on rather than an error discovered deeper in.
"""


class ChatRequest(CatalogScoped):
    """One customer message, and where it belongs.

    No authentication fields: the shopper's identity is the gateway's, forwarded
    as headers it verified; `shopper_identity` only says what it found
    (CLAUDE.md 25, 38).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str = Field(min_length=1, max_length=128)
    store_id: int = Field(ge=1)
    message: str = Field(default="", max_length=MAX_MESSAGE_CHARS)
    """What they said. Blank only when a photo is sent on its own."""

    photo: str | None = Field(default=None, min_length=1, max_length=MAX_CHAT_PHOTO_CHARS)
    """A photo sent with the message, base64 JPEG - prepared by the gateway
    (upright, metadata removed) before it reaches us. Checked, room-checked
    once and kept for the chat; later messages refer to the kept photo and
    never send it again (docs/photos-and-cart-pictures-plan.md D2)."""

    bundle_action: BundleActionRequest | None = None
    """A deterministic room edit the customer drove from the screen.

    When present, the turn is a structured action — swap this piece for that
    option — and no decision model is consulted: the customer's clicks are the
    decision (CLAUDE.md 3.6). `message` still carries a short human description
    of the action for the conversation record, but its content does not route
    the turn.
    """

    search_action: SearchActionRequest | None = None
    """A deterministic follow-up on a product search the customer drove from
    the screen — "show me different options", or "not this one".

    Like `bundle_action`, no decision model is consulted: the customer tapped a
    control, so the turn re-runs the search in progress while excluding what was
    already shown (or the one product turned down), giving retrieval a memory it
    otherwise lacks (CLAUDE.md 3.6). At most one of `bundle_action` and
    `search_action` is present on a turn.
    """

    product_action: ProductActionRequest | None = None
    """A deterministic action on the customer's picks - ask about one, compare
    two, or show the companions a chip offered.

    Like the others, no decision model is consulted: the customer tapped a
    control, and a pick is named by its position in their picks, resolved
    server-side (CLAUDE.md 3.6, 20.2).
    """

    support_action: SupportActionRequest | None = None
    """The shopper asked to reach the store's own support - a "Contact support"
    button, or the platform sending them there. Deterministic like the others:
    no decision model runs, and the store's channels come from its own
    contacts (CLAUDE.md 3.6). Refused where the support agent is off.
    """

    room_form_action: RoomFormAction | None = None
    order_action: OrderAction | None = None
    """What the widget's order cards send back - the code emailed for a change,
    a new address, where the store should reply, or the card dismissed - never
    as chat text, so none of it reaches the transcript or a model
    (CLAUDE.md 38, widget contract 6.4)."""
    """The answers to the room form, sent with one tap on Design it - the
    budget, the room's size and its look, each a key the form offered or the
    shopper's own words (docs/room-form-plan.md). The budget and size are
    saved before any agent runs; the turn then goes to Nora."""

    product_form_action: ProductFormAction | None = None
    """The answers to Sara's product form, sent with one tap on its button -
    each question's options tapped, its boxes or the shopper's own words, read
    back against the form the session remembers (docs/product-form-plan.md).
    The turn goes straight to Sara, who searches with them."""

    fit_form_action: FitFormAction | None = None
    """The answers to Nora's fit form - Check fit with the room and its length
    and width, or Skip for now (docs/fit-form-plan.md). The room and its size
    are saved before any agent runs; the turn then goes to Nora, who measures."""

    visualization: VisualizationAccess = None
    """Whether this shopper may have a room drawn, as the backend's gateway
    worked it out for this request - one of five fixed values: `allowed`,
    `sign_up_required`, `limit_reached`, `not_included`, `store_unavailable`
    (`VisualizationAnswer`). The gateway sets it and overwrites whatever the
    widget sent. Never a reason to refuse the message: an unknown value is read
    as no picture. Omitted - the console, a direct call - draws locally and on
    stage, and not in production (`visualization.allowed_without_gateway`).
    Every picture a turn draws checks it before any image is paid for
    (docs/visualization-in-chat-plan.md D1, D2)."""

    furniture_finder: VisualizationAccess = None
    """Whether this shopper may use the Furniture Finder, as the gateway worked
    it out from the finder's own check - the same five values as
    `visualization`, read the same way, overwriting what the widget sent
    (docs/photos-and-cart-pictures-plan.md D7)."""

    shopper_identity: ShopperIdentity | None = None
    """Who the shopper is, as the gateway read it from their widget session:
    `anonymous` (a browser id with nothing proved), `signed_in` (a store
    account, a Continue-with-Salla sign-in or a verified email) or
    `phone_verified` (an anonymous shopper who proved a phone for their
    orders). Faysal offers sign-in or a phone check before an order lookup only
    to an anonymous shopper (CLAUDE.md 38). None where the request came without
    a gateway (the console): orders cannot be looked up then anyway."""

    locale: ReplyLanguage | None = None
    """The storefront's language, when it has one. It answers only a turn
    nothing in the conversation decided - a first message such as "3000" - and
    is never stored: the customer's own words decide the session's language
    (docs/arabic-replies-plan.md). Ignored where Arabic replies are off."""

    store_cart: tuple[StoreCartLine, ...] | None = Field(
        default=None, max_length=MAX_STORE_CART_LINES
    )
    """What is in the store's own cart right now, as the widget just read it
    from the storefront page (on Salla, Twilight's cart).

    The shopper can change that cart on the store's own page - remove a rug,
    change a quantity, add something themselves - and only the page can see
    it. Sent, our cart is made to match it before the agents start
    (`app/services/store_cart_mirror.py`), so "what's in my cart?" answers
    what is really there.

    Omitted (None) means the client did not read it: our cart stays as it is.
    An empty list means the store's cart is empty: ours is emptied too."""

    include_facts: bool = False
    """Return what this turn did (`ChatResponse.facts`) for the analytics built
    from saved chats. The backend's gateway sets it only behind its own setting
    and takes the facts off before the reply reaches the shopper's widget."""

    expected_session_revision: int | None = Field(default=None, ge=0)
    """The session revision the client's screen was rendered from.

    Optional. Omitted means *use whatever is stored now*, which is right for a
    plain chat box with nothing on screen to go stale.

    Supplied, it is checked before any provider work begins. A client showing
    products from revision 5 that says "keep the second one" after another turn
    committed revision 6 is pointing at a list that has changed, and resolving
    the ordinal against the newer session would act on a product they never
    saw. Rejecting costs nothing; guessing costs the customer the wrong sofa.

    It never reaches either reasoning model.
    """

    @field_validator("session_id")
    @classmethod
    def _session_id_is_addressable(cls, value: str) -> str:
        """Restricted rather than escaped.

        `:` separates the parts of a session key, so an unrestricted id could
        name a key inside another retailer's namespace.
        """
        if not _SESSION_ID.fullmatch(value):
            raise ValueError("session_id may contain letters, digits, dot, dash and underscore")
        return value

    @model_validator(mode="after")
    def _a_message_has_content(self) -> Self:
        if not self.message.strip() and self.photo is None:
            raise ValueError("a message cannot be blank")
        return self

    @model_validator(mode="after")
    def _one_structured_action_at_most(self) -> Self:
        """A turn is a room edit, a search follow-up or a picks action - one.

        Each takes its own deterministic path, so a turn carrying two would
        have one silently ignored - a defect the client should hear about at
        the boundary rather than discover from surprising results.
        """
        carried = [
            action
            for action in (
                self.bundle_action,
                self.search_action,
                self.product_action,
                self.support_action,
                self.room_form_action,
                self.order_action,
                self.product_form_action,
                self.fit_form_action,
            )
            if action is not None
        ]
        if len(carried) > 1:
            raise ValueError("a turn carries at most one structured action")
        return self


class PieceChoice(BaseModel):
    """One piece of a room, as a chip the customer ticks or unticks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1, max_length=40)
    selected: bool
    essential: bool = False


class PiecePicker(BaseModel):
    """The pieces a room may hold, to tick and send together.

    Only pieces the store stocks, the usual ones already ticked (CLAUDE.md
    10.3). Sending it is an ordinary message naming the ticked pieces, so a
    typed answer and a tapped one take the same path.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    pieces: tuple[PieceChoice, ...] = Field(min_length=1)
    submit_label: str = Field(min_length=1, max_length=40)
    choose_for_me: ReplyChoice
    submit_message: str = Field(default="I'd like these pieces: {pieces}", min_length=1)
    """The message the submit button sends, in the reply's language: the
    ticked pieces' labels fill `{pieces}`, joined by `piece_separator`."""
    piece_separator: str = Field(default=", ", min_length=1)


class ChatPresentation(BaseModel):
    """What a client draws beside the assistant's words.

    Every field is an existing application-rendered type. The response model
    writes prose and cites `grounding_ref` handles; it does not produce any of
    this, which is what keeps a stated price and a rendered price the same
    number (CLAUDE.md 20.4, 25).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    products: tuple[GroundedProduct, ...] = ()
    """Search results, or the single product a detail turn was about.

    One field for both because a client renders them the same way - a list of
    cards - and the assistant's own words say which it is. Order is the order
    the turn established; a client must not re-sort it, because "the second
    one" is resolved against this sequence next turn.
    """

    product_source: Literal["search", "selection", "liked", "detail", "room_options"] | None = None
    more_options: Literal[False] = False
    """Always false, the old "different options" button: kept so a widget that
    still reads it draws none. Show similar options and Show different options
    are gone too (2026-12-29): a chat search ends on Show more and the cards'
    chips (docs/follow-up-questions-plan.md)."""
    shown_first: int | None = Field(default=None, ge=1)
    """A product search in the chat: draw this many of `products` first, and a
    Show more button revealing as many more each tap, gone once all show
    (`labels.show_more`). None: draw them all (docs/show-more-plan.md)."""
    kind_cards: bool = False
    """True on that grid: each product stands for its kind. A client draws it
    small - its image and its kind's name, no price or buttons - and a tap sends
    `product_action` `companion` for that kind, as its kind chip does."""
    kind_names: dict[str, str] = Field(default_factory=dict)
    """With `kind_cards`: each card's kind in the customer's words and the
    reply's language ("Rugs", not the catalog's "carpet"), by
    `commerce.subcategory` - the name a client writes on the small card."""
    options_for_piece: int | None = Field(default=None, ge=1)
    """For room options: the room piece they are for, by its card's place."""
    """Which of those `products` is.

    "room_options" are the alternatives for one piece of the room
    (`options_for_piece`): each card's action is "Use this" - a swap into the
    room in that piece's place (`bundle_action` swap) - never Select, which
    would put it in the cart.

    "liked" is their liked list (♡): each card can be selected, unliked or
    asked more like of, named by its place in the liked list.

    Only search results are the list "the second one" counts into. The
    customer's own picks and a single product are shown as cards too, but a
    control that acts on a position - "Not this one", a tick - would act on
    the result list behind them, which is not what the customer is looking at.
    A client offers those controls on search results only.
    """

    list_revision: int | None = Field(default=None, ge=1)
    """Which result list these cards are, when they are search results.

    A tick names it, so a card can still be picked after newer results have
    replaced it - a customer shown what goes with their sofa can still tick a
    second sofa to compare. Typed positions always mean the latest list.
    """

    best_match: bool = False
    """The first card is the closest to what the customer described - their
    colours, styles or chosen feel ordered the list. Only then is it labelled
    so; a price sort or an unordered list has no best match."""

    brief: ProductBrief | None = None
    """A card of questions for a product search: first, before anything is
    searched, or folded beside results to narrow them (CLAUDE.md 10.4)."""

    narrow_down: ProductBrief | None = None
    """Every option for the results on screen, opened showing what the
    search uses."""

    brief_chips: tuple[BriefChip, ...] = ()
    """What the search on screen is using, each removable with ✕."""

    focus: GroundedProduct | None = None
    """The pick the customer asked about, shown above what goes with it.

    Drawn from the catalog like any card. It is not one of `products` and has
    no position among them: the companions are the list on screen.
    """

    comparison: ProductComparisonResult | None = None
    room: GroundedBundlePresentation | None = None
    render: RoomRenderPresentation | None = None
    """A picture of the room package, when this turn made one."""

    seating_bundles: tuple[GroundedBundlePresentation, ...] = ()
    """Composed seating combinations, when a seat count no single piece met was
    recovered by pairing pieces (CLAUDE.md 27).

    A tuple rather than one `room`, because the planner offers a few
    alternatives and a client draws each as its own package. Every one is an
    existing `GroundedBundlePresentation`, so the same cards, prices and totals
    render with nothing new to build. Empty when the closest combination was
    over budget - then the reply owns the shortfall and there is nothing to draw.
    """

    chosen_seating: GroundedBundlePresentation | None = None
    """The seating combination they just chose, drawn as one package with how
    many of each piece - their picks show each product once."""

    choices: tuple[ReplyChoice, ...] = ()
    """Answers to the question just asked, when the application knows them -
    the shapes a seating question offers. Empty for every other turn."""

    piece_picker: PiecePicker | None = None
    """The room's pieces as chips, when the room question asks for them."""

    swap_context: RoomSwapContext | None = None
    """The room piece a shown list of alternatives is for. Set when the customer
    asked for cheaper options for an over-budget swap, so a client sends a `swap`
    for that piece when one is selected rather than picking a fresh product -
    which is what keeps a room edit from cross-selling a piece it already holds
    (CLAUDE.md 27)."""

    room_addition: str | None = None
    """The finishing touch the cards are a page of, for the room still being
    designed: each card's button is "Add to room", sending `bundle_action`
    `add_to_room` with its place in the list, never a pick (CLAUDE.md 10.3)."""
    room_in_cart: bool = Field(default=False, exclude_if=lambda v: not v)
    """The room on record is in their cart: every room package drawn before
    this reply is a record of how it was designed, no longer edited
    (CLAUDE.md 36)."""

    order: OrderPresentation | None = None
    """The shopper's own order after purchase, once they proved it is theirs:
    its status, parcels, refunds and lines, as the platform read it from the
    store (CLAUDE.md 38). Drawn as an order card; a client without one shows the
    reply alone, which already says what matters."""

    order_access: OrderAccessPresentation | None = None
    order_code: OrderCodePresentation | None = None
    """The card for the code emailed for a change, while the change waits on it."""
    order_form: OrderFormPresentation | None = None
    """A form for a new address or where the store should reply, when a change
    or a request needs it."""
    """For an anonymous shopper who wants their orders: a card with the two ways
    in, the store's sign-in and a phone verified by code - both the widget's own
    calls, never the chat's (CLAUDE.md 38, widget contract 6.3)."""

    support: SupportPresentation | None = None
    """The store's own support channels beneath the reply - WhatsApp, email -
    on a turn about the store, built from the contacts its owner set. Never
    written by a model."""

    room_form: RoomForm | None = None
    """The room form beneath Nora's reply: the budget, the room's size and its
    look, each with chips and a box to type, and one Design it button. Built by
    code from the store's data in the reply's language (docs/room-form-plan.md)."""

    product_form: ProductForm | None = None
    """Sara's product form beneath her reply: up to three questions about the
    kind - the budget, and options or size boxes from what the store stocks -
    and one button. Built by code in the reply's language
    (docs/product-form-plan.md)."""

    fit_form: FitForm | None = None
    """Nora's fit form beneath her reply: which room (only while unknown), the
    room's length and width, a note, Check fit and Skip for now. Built by code
    in the reply's language (docs/fit-form-plan.md)."""

    photo_pieces: PhotoPieces | None = None
    """The photo they sent with what the finder outlined in it, on a turn that
    looked in it - drawn above the cards; tapping a piece finds products like it."""

    def is_empty(self) -> bool:
        """Whether there is anything to draw.

        An answer, a clarification or a design question produces text and no
        cards, and sending an empty object rather than nothing would have every
        client check the same fields to discover that.
        """
        return (
            not self.products
            and self.focus is None
            and self.comparison is None
            and self.room is None
            and self.render is None
            and not self.seating_bundles
            and self.chosen_seating is None
            and not self.choices
            and self.piece_picker is None
            and self.brief is None
            and self.support is None
            and self.room_form is None
            and self.product_form is None
            and self.fit_form is None
            and self.photo_pieces is None
            and self.order is None
            and self.order_access is None
            and self.order_code is None
            and self.order_form is None
        )


class WorkflowView(BaseModel):
    """Who handled the turn: every agent that worked on it, in order."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    owner: AgentPersona
    handoffs: tuple[AgentPersona, ...] = ()


class ChatResponse(BaseModel):
    """One turn as the caller receives it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str
    session_revision: int = Field(ge=1)
    """The revision this turn committed. Always at least one: a response is
    returned only after the turn was persisted, so there is no successful
    exchange that leaves the session at zero."""

    response: CustomerResponse
    presentation: ChatPresentation | None = None

    picks: tuple[PickView, ...] | None = None
    """The customer's picks after this turn, in the order they picked them.

    The server is the source of truth for what is picked, so every chat turn
    reports it and a client draws its tray and ticks from it. None where a
    response does not report picks at all (a photo pick, a render), which
    means *unchanged*, not *empty*.
    """

    liked: tuple[LikedView, ...] | None = None
    """Their liked list after this turn, in the order they liked them. None
    means unchanged, or the buttons are switched off."""

    cart: CartView | None = Field(default=None, exclude_if=lambda v: v is None)
    """Their cart after this turn - the picks with how many of each, the
    totals, and what this turn changed for the store's own cart
    (CLAUDE.md 36). None means unchanged, as for `picks`."""

    reply_language: ReplyLanguage | None = None
    """The language this reply is in, so a client can set the page direction.
    None where Arabic replies are off: English, as always."""

    agent: AgentPersona = AgentPersona.SARA
    """The agent who wrote this reply: Sara (shopping), Salman (sales), Nora
    (interior design) or Faysal (the store's support)."""

    workflow: WorkflowView | None = Field(default=None, exclude_if=lambda v: v is None)
    """Which agents worked on this turn, in order, ending with the one who
    replied - so a client can show a handoff ("Sara → Salman")."""

    labels: CardLabels | None = Field(default=None, exclude_if=lambda v: v is None)
    can_visualize: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    """Whether this shopper may have a room drawn now. False: the widget hides
    every "See it in a room" and room-picture button, so none is offered only
    to be refused. Omitted where the answer is not known (replies outside a
    chat turn)."""
    """The words a client draws around the products - card buttons, the picks
    tray, the compare bar, catalogue tiles - in the reply's language, so a
    widget never keeps its own English copy (`app/services/card_labels.py`)."""

    facts: TurnFacts | None = Field(default=None, exclude_if=lambda v: v is None)
    """What this turn did - who worked, which tools ran and what they reported,
    each step's time - built by code, only when the request asked for it
    (`ChatRequest.include_facts`). Absent otherwise, so a reply without the
    flag is exactly what it was before (`app/services/turn_facts.py`)."""
