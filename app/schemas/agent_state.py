"""Structured working memory for the future reasoning agents.

What belongs here is what a conversation needs to *remember*: the customer's
stated preferences, the task in progress, which products have been referred to,
and the system's own commercial read. Nothing else.

Three boundaries hold the design together, and each exists because crossing it
would create a second copy of something that already has an owner.

* **State remembers references; PostgreSQL remembers facts.** A product id here,
  never a name, price or URL. A remembered price is a wrong price.
* **Retailer scope is not state.** `store_id` lives on `RetailerContext`,
  supplied by application code, so no agent can change which catalog it sees.
* **Raw conversation is not state.** Messages belong to the conversation-history
  layer and reach an agent beside this object, never inside it.

Every model is frozen: a new state is built through the real constructors by
the reducer in `app/services/agent_state.py`, so every invariant is re-checked
on every transition rather than trusted to hold.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.acquisition import BundleAcquisition
from app.schemas.chat_photo import ChatPhotoState
from app.schemas.design import (
    MAX_DIRECTION_AVOID,
    MAX_DIRECTION_COLOURS,
    MAX_DIRECTION_STYLES,
    MAX_NEXT_SIZES,
    MAX_PLACEMENTS,
    MAX_REGULAR_SEATING_COUNT,
    DesignPriority,
    NextSize,
    PieceDesign,
    Placement,
)
from app.schemas.design_intent import (
    MAX_DESIGN_INTENT_CHARS,
    normalise_design_intent,
)
from app.schemas.discovery import (
    MAX_EXCLUDED_PRODUCT_IDS,
    DimensionConstraint,
    PlanarDimensionConstraint,
    PriceConstraint,
    ProductSearchRequest,
    SeatingCapacityConstraint,
)
from app.schemas.fit_form import FitFormRecord
from app.schemas.floor_plan import FloorPlanState
from app.schemas.geometry import MAX_WALL_NOTES, RoomGeometry, WallNote
from app.schemas.language import ReplyLanguage
from app.schemas.orders import OrderSupportState
from app.schemas.product_form import ProductFormRecord
from app.schemas.query import (
    ConstraintSemantics,
    ConstraintStrength,
    DimensionConstraintSemantics,
    PlanarDimensionSemantics,
    RankingLean,
    SemanticPreference,
    validate_dimension_correspondence,
)
from app.schemas.room_form import RoomFormRecord
from app.schemas.seating_solution import SeatingRequirements, SeatingShape
from app.schemas.visualization import RenderSource, RenderView, RoomType

AGENT_STATE_VERSION: Literal["agent_state_v5"] = "agent_state_v5"
"""The state contract. Change the shape, change this.

V2 replaced the room bundle's two id tuples with typed lines. V3 made the
furnishing plan itself durable and renamed a bundle line's `need_index` to
`need_id` - an execution-local position becoming a lasting identity. V4 adds
the room's regular seating requirement, which is a durable customer fact a
later turn must not have to re-ask for.

Each is a shape change a reader could get wrong, so the version moves with it.
A new field with an empty default is not: every v5 session still reads exactly
as it was written, and moving the version would turn each live conversation
into an unreadable one. `CustomerPreferenceState.measurements_by_type` was
added that way.

A session written by an older version is refused rather than coerced: the store
validates through this contract, and an unreadable session is a controlled
failure (M13 7). No migration is written, because the product has not launched
and inventing one would be maintaining a path nobody has travelled."""

_RETIRED_STATE_FIELDS = frozenset(
    {"product_brief", "taste", "room_check", "inside_sizes", "derived_commerce"}
)
_RETIRED_ROOM_FIELDS = frozenset(
    {"questions_asked", "questions_done", "palette_left_to_us", "finishing_order"}
)
"""Fields no code reads any more. Dropped when a stored session is read, never
written again; the version does not move, since every v5 session still reads."""

MAX_SEMANTIC_INTENT_CHARS = 200
"""A quality phrase is a few words. This bound is the only thing standing
between a durable search property and a smuggled transcript."""

MAX_ROOM_WORDS = 40
"""A room is named in a few words, never described."""


def _no_duplicates(values: tuple[int, ...], field: str) -> tuple[int, ...]:
    if len(values) != len(set(values)):
        raise ValueError(f"{field} must not contain duplicate product ids")
    return values


class SavedMeasurements(BaseModel):
    """The sizes and the budget a customer gave for one product type.

    A measurement belongs to the kind of product it was said about: 60 cm for a
    side table says nothing about a coffee table, and 220 cm for a sofa nothing
    about an armchair. A budget too: 4,000 for a sofa says nothing about a rug.
    So a change of product type leaves the old type's sizes and budget here, and
    coming back to that type brings them back - each only where the new search
    states none of its own.

    Kept exactly as the search executed them - constraints beside the strength
    each was stated with - so a restored size or budget is the same
    requirement, not a re-reading of it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    commerce_subcategory: str = Field(min_length=1)
    dimensions: tuple[DimensionConstraint, ...] = ()
    dimension_semantics: tuple[DimensionConstraintSemantics, ...] = ()
    planar_dimensions: PlanarDimensionConstraint | None = None
    planar_semantics: PlanarDimensionSemantics | None = None
    price: PriceConstraint | None = Field(default=None, exclude_if=lambda v: v is None)
    """Their budget for this kind, in the store's currency."""
    price_min_strength: ConstraintStrength | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    price_max_strength: ConstraintStrength | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _sizes_and_strengths_correspond(self) -> Self:
        wanted = sorted(constraint.role for constraint in self.dimensions)
        recorded = sorted(entry.role for entry in self.dimension_semantics)
        if wanted != recorded:
            raise ValueError("every saved dimension needs exactly one recorded strength")
        if (self.planar_dimensions is None) != (self.planar_semantics is None):
            raise ValueError("a saved planar pair and its strength travel together")
        if not self.dimensions and self.planar_dimensions is None and self.price is None:
            raise ValueError("saved measurements must hold at least one size or a budget")
        return self

    @property
    def has_sizes(self) -> bool:
        return bool(self.dimensions) or self.planar_dimensions is not None


NoteTopic = Literal["household", "home", "practical", "likes", "delivery"]
"""What a note about them is about: who lives there (kids, pets, an elderly
parent), the home itself (rented, no drilling, a small lift), practical needs
(no assembly, higher seats), likes beyond colour and style, and the city they
want delivery to."""

MAX_NOTES = 10
MAX_NOTE_CHARS = 120
MAX_FIRST_NAME_CHARS = 40


class ShopperNote(BaseModel):
    """One thing they told us about their home or life, in a few of their own
    words - it guides what the agents choose and say, and filters nothing."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    topic: NoteTopic
    words: str = Field(min_length=1, max_length=MAX_NOTE_CHARS)

    def key(self) -> tuple[str, str]:
        return (self.topic, " ".join(self.words.casefold().split()))


class CustomerPreferenceState(BaseModel):
    """What the customer actually said they like, reusable across tasks.

    Only expressed preferences. A speculative inference that became durable
    state would be indistinguishable from something they told us.

    No global budget: a budget belongs to the task that has one, so there is
    exactly one per scope rather than three that can disagree. A material they
    like is a preference like a colour (family `material`), and one they would
    rather avoid is pushed down - neither filters (CLAUDE.md 5).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    semantic_preferences: tuple[SemanticPreference, ...] = ()

    measurements_by_type: tuple[SavedMeasurements, ...] = ()
    """At most one entry per product type, written only by the application
    after a search the customer asked for has run (see
    `app.services.agent_state.remember_measurements`). No agent proposes it."""

    room: str | None = Field(
        default=None, min_length=1, max_length=MAX_ROOM_WORDS, exclude_if=lambda v: v is None
    )
    """The room they are shopping for, as they named it or tapped it ("living
    room", "majlis"). It is what they said, so it is never asked again; it
    tells the designer what belongs beside a piece, and filters nothing - no
    product records a room."""

    avoid_colours: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    avoid_styles: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    avoid_materials: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    """What they said they would rather avoid, in answer to a taste question:
    pushed down in every later search, never hidden. Written only by the
    application from a tapped or typed answer."""

    notes: tuple[ShopperNote, ...] = Field(
        default=(), max_length=MAX_NOTES, exclude_if=lambda v: not v
    )
    """What they told us about their home and life (`note_about_them`),
    oldest first. Guides, never filters."""
    first_name: str | None = Field(
        default=None, min_length=1, max_length=MAX_FIRST_NAME_CHARS, exclude_if=lambda v: v is None
    )
    """Their first name, as they gave it - to greet them, nothing else."""

    @field_validator("measurements_by_type")
    @classmethod
    def _one_entry_per_type(
        cls, value: tuple[SavedMeasurements, ...]
    ) -> tuple[SavedMeasurements, ...]:
        types = [saved.commerce_subcategory for saved in value]
        if len(types) != len(set(types)):
            raise ValueError("measurements_by_type holds one entry per product type")
        return value

    def measurements_for(self, commerce_subcategory: str | None) -> SavedMeasurements | None:
        if commerce_subcategory is None:
            return None
        return next(
            (
                saved
                for saved in self.measurements_by_type
                if saved.commerce_subcategory == commerce_subcategory
            ),
            None,
        )


class ActiveSearchState(BaseModel):
    """The product discovery task in progress.

    Deliberately `ResolvedSearch` minus `semantic_text`, plus `revision`.
    Composed rather than wrapped, so the per-turn field cannot arrive by
    inheritance.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    request: ProductSearchRequest
    semantics: ConstraintSemantics = ConstraintSemantics()
    semantic_preferences: tuple[SemanticPreference, ...] = ()

    semantic_intent: str | None = None
    """Durable fuzzy wording that no structured field can hold - cosy, elegant,
    sleek.

    `SemanticPreference` covers colour and style only, so a quality word has no
    attribute family to be filed under and would otherwise vanish between
    turns: "show me cheaper ones" after "cosy modern sofas" would quietly
    become a search for modern sofas.

    It is never executable truth. Nothing filters on it, and no service reads
    its contents to make a decision.
    """

    customer_words: str | None = Field(default=None, exclude_if=lambda v: v is None)
    """The customer's own words for this search, kept so "show me more" ranks
    the next page the same way. A new search replaces them."""

    in_threes: bool = Field(default=False, exclude_if=lambda v: not v)
    """A product search in the chat (Sara's `search_products`): it finds more
    and the screen shows them a few at a time, Show more revealing the rest -
    its pages alike (docs/show-more-plan.md). Every other list shows all it
    finds at once."""

    one_per_kind: bool = Field(default=False, exclude_if=lambda v: not v)
    """The list on screen is a grid of one product per kind (what goes with a
    pick), not this search's page: nothing pages from it, so a later search for
    one of its kinds - tapped or typed - starts whole, its card's product
    included, since a card there cannot be bought from the grid itself."""

    kinds_for: int | None = Field(default=None, exclude_if=lambda v: v is None)
    """With one_per_kind: the piece the grid of kinds goes with."""

    kinds_shown: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    """With one_per_kind: the kinds the grid shows, in its order."""

    kinds_passed_over: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    """Kinds earlier grids for the same piece showed before this one: a grid
    asked for again beside that piece - "I don't like these" - leaves out every
    kind already offered, so each grid brings new ones (known issue 46)."""

    ordered_by_pick: bool = False
    """The cards were chosen to go with a pick - the designer's kind, or a
    kind tapped beneath the pick - and lean on its look, not on anything the
    customer described, so none is labelled their best match (CLAUDE.md
    10.4). Kept through "show me more" and "not this one", which only page the
    same set; any change of criteria is theirs, and starts unmarked."""
    from_product: bool = Field(default=False, exclude_if=lambda v: not v)
    """Seeded from a product's own look and seats - "more like this one" - not
    from what the customer said, so a room never takes its colours or its seat
    count as theirs (phase 6)."""

    seat_preference: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None)
    """How many usually sit there, as an ordering - see
    `ResolvedSearch.seat_preference`. Kept through paging and refinements."""

    lean: RankingLean | None = Field(default=None, exclude_if=lambda v: v is None)
    """A designer's direction for a suggested piece - see `RankingLean`. Kept
    through paging and refinements, so "show me more" leans the same way."""

    without_taste: bool = Field(default=False, exclude_if=lambda v: not v)
    """They asked to set their usual taste aside for this search ("for this
    one, ignore my taste"): neither what they said they like or avoid nor the
    look of what they liked orders it or its pages. Their taste stays saved."""

    revision: int = Field(ge=0)
    """Identifier of the most recently committed search result set.

    Zero means no results have been committed yet - criteria exist, nothing has
    been presented. One is the first presented result set, two the second.

    Not a version counter for this object: changing the criteria does not
    execute anything. It advances only when results are committed, which is why
    no update contract can set it and only
    :func:`~app.services.agent_state.commit_search_results` moves it.
    """

    @field_validator("semantic_intent")
    @classmethod
    def _normalise_intent(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if len(trimmed) > MAX_SEMANTIC_INTENT_CHARS:
            raise ValueError(
                f"semantic_intent must be at most {MAX_SEMANTIC_INTENT_CHARS} characters"
            )
        return trimmed

    @model_validator(mode="after")
    def _check_dimensions(self) -> Self:
        validate_dimension_correspondence(self.request, self.semantics)
        return self


MAX_EARLIER_LISTS = 6
"""How many result lists before the current one stay tickable. A few
screens back is where a customer still looks; past that, a list is history."""

MAX_LIKED = 50
"""The schema's ceiling on the liked list; configuration may keep fewer."""

MAX_EXPLORED = 10
"""How many More like this taps are remembered as a taste signal - the newest."""


MAX_TURNED_DOWN = 30
"""Products they turned down that later searches leave out - the newest kept."""

MAX_SEEN = 50
"""Products shown to them that can be found again - the newest kept."""

SEEN_NAMED = 12
"""How many of the latest products shown are named in every brief, and so can
be referred to: enough to find "the one from before", few enough to keep each
turn small."""

MAX_CART_QUANTITY = 100
"""The schema's ceiling on how many of one product the cart holds;
configuration may allow fewer (`customer_agent.cart_max_quantity`)."""


class PickRoom(BaseModel):
    """Where a cart product belongs, known from a fact - never guessed from its
    kind (CLAUDE.md 36): the room the customer said it is for, or a piece of a
    room design; or the piece it was added beside (its suggestions), so it
    shares that piece's room once it is known."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    product_id: int
    room: str | None = Field(default=None, min_length=1, max_length=40)
    """The room in customer words, lower case ("bedroom", "majlis")."""
    with_product: int | None = None
    """The piece it was added beside - a nightstand from the bed's suggestions."""

    @model_validator(mode="after")
    def _says_something(self) -> PickRoom:
        if self.room is None and self.with_product is None:
            raise ValueError("a pick's place names a room or the piece it goes with")
        return self


class CartQuantity(BaseModel):
    """How many of one product in their cart, where it is more than one.

    A pick is one of it unless a line here says otherwise, so a session that
    never set a quantity stores nothing new - and every saved session still
    reads exactly as it was written.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    product_id: int = Field(ge=1)
    quantity: int = Field(ge=2, le=MAX_CART_QUANTITY)


class PresentedList(BaseModel):
    """A result list that was on screen before the current one, in order."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    revision: int = Field(ge=1)
    """The search revision it was committed at - the number its cards carry."""

    product_ids: tuple[int, ...] = Field(min_length=1)


class ProductInteractionState(BaseModel):
    """Which products the conversation has referred to.

    References only. Order in `presented_product_ids` is what lets a later
    layer resolve "the second one", so it is a tuple rather than a set by
    design.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    presented_product_ids: tuple[int, ...] = ()
    presented_search_revision: int | None = None
    focused_product_id: int | None = None
    selected_product_ids: tuple[int, ...] = ()
    """Their cart: what they selected, in the order they added it. Selecting a
    product adds it to the cart (CLAUDE.md 36)."""

    cart_quantities: tuple[CartQuantity, ...] = Field(default=(), exclude_if=lambda v: not v)
    pick_rooms: tuple[PickRoom, ...] = Field(default=(), exclude_if=lambda v: not v)
    """The room each cart product is for, where a fact says so; an untagged
    product's room is unknown. A product that leaves the cart takes its tag."""
    """How many of each cart product, where more than one - a room's two
    armchairs, "make it 2". Every line names a selected product. Defaulted
    and left out while unused, so every saved session still reads."""

    liked_product_ids: tuple[int, ...] = Field(
        default=(), max_length=MAX_LIKED, exclude_if=lambda v: not v
    )
    """Products the customer tapped ♡ on, oldest first: a taste signal, kept
    apart from the picks. Only the screen likes - a typed "I like this one"
    is a pick (docs/designer-led-shopping-plan.md, phase 3)."""

    explored_product_ids: tuple[int, ...] = Field(
        default=(), max_length=MAX_EXPLORED, exclude_if=lambda v: not v
    )
    """Products they asked for more like, newest last - a quiet taste signal
    beside likes and picks (phase 5)."""

    earlier_lists: tuple[PresentedList, ...] = Field(default=(), max_length=MAX_EARLIER_LISTS)
    """Result lists shown before the current one, oldest first.

    For ticks only. A tick names the list its card is on, and a customer who
    picked a sofa and was shown what goes with it must still be able to tick a
    second sofa to compare - the sofas are no longer the current list, but they
    are still on their screen. Typed positions ("the second one") always mean
    the current list, and nothing but a tick reads these.
    """

    turned_down_product_ids: tuple[int, ...] = Field(
        default=(), max_length=MAX_TURNED_DOWN, exclude_if=lambda v: not v
    )
    """Products they turned down ("not this one"), newest last: every later
    search leaves them out, until they like one, add it or ask to see it again.
    Kept with the shopper across chats, like the cart."""

    seen_product_ids: tuple[int, ...] = Field(
        default=(), max_length=MAX_SEEN, exclude_if=lambda v: not v
    )
    """Products shown to them, newest last, so "the sofa I saw before" can be
    found again. Never leaves anything out. Kept with the shopper across chats."""

    last_added_product_id: int | None = Field(default=None, exclude_if=lambda v: v is None)
    """The product most recently put in the cart - by a tap or an agent, re-added
    included - while it is still there: the piece a cross-sell is for when a
    saved plan is reused (CLAUDE.md 10.3). Left out while unset, so every saved
    session still reads."""

    compared_product_ids: tuple[int, ...] = ()
    """The products of the comparison currently on screen, in column order.

    A comparison puts a **second numbering** in front of the customer. Sofas 3
    and 5 of a list of five become columns one and two, and "the second one"
    then has two truthful answers. Recorded separately because it has to be
    separately addressable: without it, a column can only be named by its
    position in the underlying list, which is not the number the customer is
    looking at (M15 1).

    It outlives the list it was drawn from on purpose. A comparison stays on
    screen while a later search replaces the results behind it, and "the one
    from the comparison" has to keep meaning the same product when it does.

    Cleared when a new comparison replaces it, never merged: two comparisons
    at once would recreate the ambiguity this exists to remove.
    """

    compared_search_revision: int | None = Field(default=None, exclude_if=lambda v: v is None)
    """The list on screen when the comparison was made. While it is still the
    current list, the comparison is the newest thing on their screen."""

    @field_validator(
        "presented_product_ids",
        "selected_product_ids",
        "liked_product_ids",
        "explored_product_ids",
        "turned_down_product_ids",
        "seen_product_ids",
        "compared_product_ids",
    )
    @classmethod
    def _unique(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        return _no_duplicates(value, "product id list")

    @model_validator(mode="after")
    def _quantities_are_for_the_cart(self) -> Self:
        named = [line.product_id for line in self.cart_quantities]
        if len(named) != len(set(named)):
            raise ValueError("each cart product has one quantity")
        if not set(named) <= set(self.selected_product_ids):
            raise ValueError("a quantity names a product in the cart")
        return self

    def quantity_of(self, product_id: int) -> int:
        """How many of this product the cart holds: one unless a line says more."""
        for line in self.cart_quantities:
            if line.product_id == product_id:
                return line.quantity
        return 1

    @model_validator(mode="after")
    def _earlier_lists_are_earlier(self) -> Self:
        revisions = [entry.revision for entry in self.earlier_lists]
        if len(revisions) != len(set(revisions)):
            raise ValueError("each earlier list is one revision")
        current = self.presented_search_revision
        if current is not None and any(revision >= current for revision in revisions):
            raise ValueError("an earlier list must come before the current one")
        return self

    @model_validator(mode="after")
    def _focus_is_known(self) -> Self:
        """A focus on a product nobody has seen cannot be resolved.

        Selected and compared products count as known: a customer may reach
        one by a path other than the current result list, so neither is
        required to be a subset of what is presented. So do the cards of the
        earlier lists still on screen: "I like the second sofa" under the
        suggestions for another piece points at a sofa they can still see
        (CLAUDE.md 36). A new search lets go of any focus not chosen.
        """
        if self.focused_product_id is None:
            return self
        if not self.knows(self.focused_product_id):
            raise ValueError("focused_product_id must be a presented or selected product")
        return self

    def knows(self, product_id: int) -> bool:
        """Whether the customer has met this product here, so it may be the
        one in focus."""
        return (
            product_id in self.presented_product_ids
            or product_id in self.selected_product_ids
            or product_id in self.compared_product_ids
            or any(product_id in entry.product_ids for entry in self.earlier_lists)
            # Found again from what they turned down or saw before.
            or product_id in self.turned_down_product_ids
            or product_id in self.seen_product_ids
        )


class BundleItemStatus(StrEnum):
    """What a bundle line's presence means for the next optimisation.

    Two states, because a third would behave like one of these. "Accepted"
    either survives re-optimisation - in which case it is `LOCKED` under
    another name - or it does not, in which case it is `SUGGESTED`. "Rejected"
    is not a state of an active line at all: a rejected product leaves the
    bundle. "Replaced" is event history, and V1 stores current state.
    """

    SUGGESTED = "suggested"
    """The application proposed it. A later optimisation may replace it."""

    LOCKED = "locked"
    """The customer asked to keep it. Preserved until they say otherwise, and
    never unlocked automatically (CLAUDE.md 10)."""


class BundleItemState(BaseModel):
    """One line of the room bundle: a reference, and what it means.

    **References, never facts.** No name, price, currency, url, image,
    dimension, colour, style, category, rank or relaxation depth. PostgreSQL
    is product truth and a remembered price is a wrong price; everything here
    is either an identifier or something the customer decided.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    line_id: int = Field(ge=1)
    """Stable application identity for this line.

    Needed because a product id is not unique here: the same product may fill
    two roles, and a lock covering no current need has no need to name it by.
    Application-assigned, never model-authored, and never catalog identity.
    """

    product_id: int = Field(ge=1)
    quantity: int = Field(ge=1)
    """Units of this product. Multiplies price and asserts nothing about stock."""

    acquisition: BundleAcquisition
    status: BundleItemStatus

    need_id: int | None = Field(default=None, ge=1)
    """The durable design need this line fills, or None.

    An identity, not a position. `BundleLine.need_index` and
    `UnmetNeed.need_index` remain execution-local plan-order indexes that mean
    nothing once their `InteriorDesignResult` is gone; this is what the
    application allocated so a later turn can still say which role a piece
    plays.

    `None` is ordinary and has two causes: a piece the customer asked to keep
    that the current plan has no place for, and a lock carried across a plan
    replacement, whose old role no longer exists.

    Not unique: a plan may want several of one kind, and two lines may fill one
    need.
    """


class RoomDesignNeedState(BaseModel):
    """One product type the current furnishing plan calls for.

    The durable half of a `DesignCategoryNeed`. It exists because a bundle line
    pointing at plan position 2 means nothing once that plan has been discarded,
    and every later refinement - replacing a piece, remembering a rejection,
    naming a missing role - has to know which need is being talked about.

    Plan-owned, never customer-owned. Nothing here is attributed to the
    customer: `design_preferences` on the room is what *they* said, and this is
    what the specialist concluded about one role.

    No product fact of any kind. `rejected_product_ids` is the single exception
    and is an application-only exclusion list, not a catalog value.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    need_id: int = Field(ge=1)
    commerce_category: str = Field(min_length=1)
    commerce_subcategory: str | None = Field(default=None, min_length=1)
    priority: DesignPriority
    quantity: int = Field(ge=1)
    seating_capacity: SeatingCapacityConstraint | None = None

    semantic_intent: str | None = Field(default=None, max_length=MAX_DESIGN_INTENT_CHARS)
    """This role's qualitative character, as the specialist described it.

    **A deliberate amendment to M12C.1**, which kept this transient. The rule
    it protected was that a ranking hint must not become durable *customer
    preference* state, indistinguishable from something they said. Kept here it
    is plan-owned, cleared when the plan is replaced, and absent from
    `CustomerPreferenceState` and `RoomProjectState.design_preferences` - so
    that rule still holds.

    It is persisted because replacing "the visually light reading chair" on a
    later turn would otherwise fall back to the bare product type plus the
    room's preferences, losing precisely the per-need ranking M12C.1 was
    created to add - and re-running the specialist to recover it is what
    ordinary substitution must not do.
    """

    design: PieceDesign | None = Field(default=None, exclude_if=lambda v: v is None)
    """Nora's decisions for this role - its name, other types, look, size,
    share and wall - so a swap, a removal or a re-costing keeps the piece she
    designed rather than its bare type. Plan-owned like the rest of the need.
    A need saved before it is read as the bare type."""

    rejected_product_ids: tuple[int, ...] = ()
    """Products the customer turned down **for this role**.

    Application-only and never model-visible. Scoped to the need rather than
    kept globally, so refusing one sofa says nothing about lamps and nothing
    about the next room. It dies with the need: a replaced plan starts clean
    rather than carrying a dislike forward into an unrelated design.

    Bounded by the same ceiling a search already applies to exclusions, so
    there is one answer to "how many" rather than two.
    """

    @field_validator("semantic_intent")
    @classmethod
    def _intent_is_ranking_prose_only(cls, value: str | None) -> str | None:
        """The same rule the specialist's own field applies."""
        return normalise_design_intent(value)

    @field_validator("rejected_product_ids")
    @classmethod
    def _exclusions_are_bounded_and_distinct(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(product_id < 1 for product_id in value):
            raise ValueError("a product id is 1 or greater")
        if len(value) != len(set(value)):
            raise ValueError("a product is rejected at most once for a need")
        if len(value) > MAX_EXCLUDED_PRODUCT_IDS:
            raise ValueError(f"a need may exclude at most {MAX_EXCLUDED_PRODUCT_IDS} products")
        return value


MAX_ROOM_ANCHORS = 12
"""How many picked products a room may be built around. A room, not a catalogue:
more than a dozen named pieces is not a room to design around."""


MAX_ROOM_NOTE_CHARS = 500


class RoomProjectState(BaseModel):
    """A whole-room task's customer-supplied requirements.

    Everything here is something the customer said, including the room
    measurements: `geometry` holds figures they stated, never one inferred from
    a photograph, a room type or a design model's guess.

    Still deliberately short of a floor plan. Slots, layouts, coordinates and
    scores are not here, and a room described only as "my living room" is a
    perfectly ordinary state - partial knowledge, not missing data.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _retired(cls, data: Any) -> Any:
        """Fields the scripted room interview kept, dropped on reading - so a
        session saved before they were retired still reads, unchanged."""
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in _RETIRED_ROOM_FIELDS}
        return data

    room_type: str | None = None
    """Free-text customer context. **Never a catalog filter**: there is no
    approved room-type vocabulary, so letting this reach SQL would be an
    invented taxonomy value (CLAUDE.md 14.3)."""

    geometry: RoomGeometry | None = None
    """Room measurements the customer stated, in centimetres.

    Durable because the conversation is: someone gives their room size in one
    turn and asks whether a sofa fits three turns later. Only ever what they
    said - nothing inferred, nothing a design model proposed - so an absent
    measurement means they have not given it, not that it is unknown to us.
    """

    budget: PriceConstraint | None = None
    design_preferences: tuple[SemanticPreference, ...] = ()

    regular_seating_count: int | None = Field(default=None, ge=1, le=MAX_REGULAR_SEATING_COUNT)
    """How many people regularly use this room, when the customer has said.

    A **room requirement**, not a product quantity and not a shopping list. It
    records that five people use the living room; it decides nothing about what
    is bought. Whether that becomes a sectional, a sofa and two chairs, or two
    sofas is the design specialist's reasoning against this retailer's catalog
    (CLAUDE.md 10.1).

    Durable because it must survive the turns between being said and being
    used: a customer who says "family of five" while giving a budget must not
    be asked again two turns later when the room is finally planned. History
    alone cannot carry it - history is trimmed.

    Only from what they actually said. Never inferred from a room type, a
    product's seating capacity, how many pieces are in the bundle, or anything
    else about their behaviour.
    """

    room_kind: str | None = Field(default=None, max_length=40)
    """Which room template this is - a key of the room registry - when it is one
    the registry knows ("living_room", "bedroom"). `None` for any other room,
    which is planned the way it always was."""

    pieces: tuple[str, ...] | None = Field(default=None, max_length=30)
    """The pieces the customer chose for this room, as registry keys.

    `None` until they answer; "choose for me" is recorded as the essential and
    recommended pieces, so it is an answer like any other. Only keys of this
    room's template, checked before they are stored (CLAUDE.md 10.3)."""

    palette: tuple[str, ...] = Field(default=(), max_length=5, exclude_if=lambda v: not v)
    """The room's colours as Nora designed it - each piece leans to its own
    colours, then these. Apart from `design_preferences` on purpose: a simple
    search never leans to a room's palette."""
    palette_styles: tuple[str, ...] = Field(default=(), max_length=2, exclude_if=lambda v: not v)
    size_declined: bool = Field(default=False, exclude_if=lambda v: not v)
    """They would rather not give the room's size: it is not asked again."""
    purpose: str | None = Field(default=None, max_length=MAX_ROOM_NOTE_CHARS)
    """What the room is mostly for, in their words ("hosting guests")."""
    already_own: tuple[str, ...] = Field(default=(), max_length=12, exclude_if=lambda v: not v)
    """Kinds of piece they told us they already have for this room ("my desk
    and chair"), approved types: designed around and never bought, and
    counted as present when the room's must-haves are checked. Recorded only
    on their word, never offered."""
    layout_idea: str | None = Field(default=None, max_length=MAX_ROOM_NOTE_CHARS)
    """How Nora arranged it, in her words ("an L in the corner by the window,
    a second sofa facing the TV") - so every later turn describes the same
    arrangement. Words only, never figures."""

    seats_carried: bool = Field(default=False, exclude_if=lambda v: not v)
    """The head count was carried from shopping, not given for this room - so
    the seats their picks provide are still confirmed when they ask to build
    around them (CLAUDE.md 10.3)."""
    anchor_product_ids: tuple[int, ...] = Field(default=(), max_length=MAX_ROOM_ANCHORS)
    """Products the customer asked to build this room around - "around these",
    "around my picks" - saved until the room is built.

    Saved the moment they ask, before the room's questions, so a budget question
    in between cannot lose them. Only picks that belong in this kind of room
    (its registry pieces); when the room is built they become locked lines, and
    the optimiser counts their seats, fills their slots and charges their price
    against the budget (CLAUDE.md 10.3, 27). Cleared once locked, and when the
    room kind changes."""

    in_cart: bool = Field(default=False, exclude_if=lambda v: not v)
    """The whole room went into their cart ("Add all to cart"). From then on
    the cart is the room: the package is a record of how it was designed, no
    longer edited, and what they pick next is for this room (CLAUDE.md 36)."""

    layout: tuple[WallNote, ...] = Field(
        default=(), max_length=MAX_WALL_NOTES, exclude_if=lambda v: not v
    )
    """The room's walls as the customer described them - what is on each -
    for placing pieces. Defaulted, so every saved session still reads."""

    placements: tuple[Placement, ...] = Field(
        default=(), max_length=MAX_PLACEMENTS, exclude_if=lambda v: not v
    )
    """Where Nora would put each piece in their room - her judgement, words
    only, kept so every agent can say where a piece goes."""

    next_sizes: tuple[NextSize, ...] = Field(
        default=(), max_length=MAX_NEXT_SIZES, exclude_if=lambda v: not v
    )
    """The designer's latest sizes for the pieces this room wants next - kept
    so any agent searches at her size on a later turn, never at one it made
    up. Her judgement, not a fact the customer gave."""

    picks_before_cart: tuple[int, ...] = Field(
        default=(), max_length=200, exclude_if=lambda v: not v
    )
    """What was in their cart, beside the room's own pieces, when the room went
    in - so anything picked after it is known to be for this room."""

    @field_validator("anchor_product_ids")
    @classmethod
    def _anchors_are_distinct_products(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(product_id < 1 for product_id in value):
            raise ValueError("a product id is 1 or greater")
        if len(value) != len(set(value)):
            raise ValueError("a room is built around a product at most once")
        return value

    @field_validator("pieces")
    @classmethod
    def _pieces_are_distinct(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("a piece is chosen at most once")
        return value

    design_needs: tuple[RoomDesignNeedState, ...] = ()
    """The furnishing plan currently being worked on, in the specialist's own
    order. Empty until a room has been planned."""

    next_design_need_id: int = Field(default=1, ge=1)
    """The id the next design need will receive.

    A counter, like `next_bundle_line_id` and for the same reason: a reused id
    would let a stale reference to a discarded role quietly bind to a new one.
    A plan replacement therefore issues entirely fresh ids and old references
    fail closed.
    """

    bundle_items: tuple[BundleItemState, ...] = ()
    """The room bundle, one line per selection.

    Distinct from `ProductInteractionState.selected_product_ids`, which is a
    browsing shortlist - two different ideas that must not share a name.

    Lines rather than ids because an id cannot say how many, whether it is
    being bought, or whether the customer asked to keep it. Order is the
    bundle's own and carries no ranking.
    """

    next_bundle_line_id: int = Field(default=1, ge=1)
    """The id the next line will receive.

    A counter rather than `max(line_id) + 1`, because the latter reuses an id
    after the highest line is removed - and a reused id makes a stale reference
    silently resolve to a different product.
    """

    bundle_revision: int = Field(default=0, ge=0)
    """How many times the bundle's content has changed.

    Zero means nothing has ever been committed. Application-owned, exactly like
    `ActiveSearchState.revision`: no update contract can set it, and it moves
    only when the lines actually differ.
    """

    @model_validator(mode="after")
    def _need_ids_are_unique_and_never_reused(self) -> Self:
        ids = [need.need_id for need in self.design_needs]
        if len(ids) != len(set(ids)):
            raise ValueError("a design need id identifies exactly one need")
        if ids and self.next_design_need_id <= max(ids):
            raise ValueError("next_design_need_id must exceed every need id already issued")
        return self

    @model_validator(mode="after")
    def _every_line_names_a_need_that_exists(self) -> Self:
        """A line may name no need; it may not name one that is not there.

        `None` is ordinary - an anchor the plan has no place for, or a lock
        carried across a replacement. A dangling id is not: it would resolve to
        nothing on the turn that tried to refine it.
        """
        known = {need.need_id for need in self.design_needs}
        for line in self.bundle_items:
            if line.need_id is not None and line.need_id not in known:
                raise ValueError("a bundle line cannot name a design need that is gone")
        return self

    @model_validator(mode="after")
    def _line_ids_are_unique_and_never_reused(self) -> Self:
        ids = [item.line_id for item in self.bundle_items]
        if len(ids) != len(set(ids)):
            raise ValueError("a bundle line id identifies exactly one line")
        if ids and self.next_bundle_line_id <= max(ids):
            raise ValueError("next_bundle_line_id must exceed every line id already issued")
        return self

    @property
    def locked_product_ids(self) -> tuple[int, ...]:
        """Products the customer asked to keep, in bundle order.

        Derived, never stored: a second tuple could disagree with the lines it
        summarises. Deliberately a property rather than a computed field, so it
        cannot serialise as a rival source of truth.

        A product locked on two lines appears once - callers want the set of
        products to preserve, not a count of units.
        """
        return tuple(
            dict.fromkeys(
                item.product_id
                for item in self.bundle_items
                if item.status is BundleItemStatus.LOCKED
            )
        )

    def count(self, status: BundleItemStatus) -> int:
        return sum(1 for item in self.bundle_items if item.status is status)

    def count_acquisition(self, acquisition: BundleAcquisition) -> int:
        return sum(1 for item in self.bundle_items if item.acquisition is acquisition)


class OfferedCombinationLine(BaseModel):
    """One piece of a combination shown to the customer: a reference, and how
    many. Never a name or a price - those are read fresh (see module docs)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    product_id: int = Field(ge=1)
    quantity: int = Field(ge=1)


class OfferedCombination(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shape: SeatingShape
    lines: tuple[OfferedCombinationLine, ...] = Field(min_length=1)


class SeatingOfferState(BaseModel):
    """A seat count no single piece meets, and what was asked and shown for it.

    The shape question is asked once per seat count: `shape_asked` is what
    stops it being asked again, whatever the customer does next. Application-
    owned - the decision can only name which offered shape it heard.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    target_seats: int = Field(ge=2, le=MAX_REGULAR_SEATING_COUNT)
    offered_shapes: tuple[SeatingShape, ...] = ()
    shape_asked: bool = False
    chosen_shape: SeatingShape | None = None
    shown: tuple[OfferedCombination, ...] = ()
    """The combinations on screen, in order, so "the second option" means
    what the customer saw."""
    chosen: OfferedCombination | None = None
    """The combination they chose, with its quantities - its products are also
    among their picks, which carry no quantity."""
    excluded: tuple[OfferedCombination, ...] = Field(default=(), max_length=60)
    """Combinations already shown and paged past, or turned down, for this
    seat count - never shown again, so "show more" always means new ones."""
    avoid_type: str | None = Field(default=None, max_length=64)
    """A multi-seat type the customer turned down for this seat count ("not
    an L-shape, a simple sofa") - never a piece of their combinations."""
    budget_amount: Decimal | None = Field(default=None, gt=0, exclude_if=lambda v: v is None)
    """The budget the combinations were held to, so the next page is too."""
    currency: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)
    shape: SeatingShape | None = Field(default=None, exclude_if=lambda v: v is None)
    requirements: SeatingRequirements | None = Field(default=None, exclude_if=lambda v: v is None)
    """The colours, styles, type and sizes every piece was held to, so the next
    page is held to them too."""

    @model_validator(mode="after")
    def _choice_was_offered(self) -> Self:
        if self.chosen_shape is not None and self.chosen_shape not in self.offered_shapes:
            raise ValueError("a chosen shape must be one that was offered")
        return self


class SwapBudgetOfferStage(StrEnum):
    """Which question a held over-budget swap is waiting on.

    A swap that lands over budget is never applied silently: the customer is
    asked, and their answer moves through at most these two questions.
    """

    STRETCH = "stretch"
    """ "It runs a little over - shall we stretch the budget to fit it?" """

    ALTERNATIVES = "alternatives"
    """They declined the stretch; "shall I show cheaper options for that piece?" """


class SwapBudgetOfferState(BaseModel):
    """A piece swapped for a dearer one that pushed the room over budget.

    Held, not applied: the room in state is still the one before the swap, so a
    "no" leaves it exactly as it was, every other piece untouched (CLAUDE.md 27).
    Everything needed to re-derive the proposal on a "yes" is a reference the
    server verifies again - the piece by its position among the room cards, the
    chosen product by id - never a price or a name it might remember wrongly
    (CLAUDE.md 10, 19).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_ordinal: int | None = Field(default=None, ge=1)
    """The swapped piece's position among the room cards it was chosen from.
    None for a piece being added."""

    added_piece: str | None = Field(default=None, min_length=1)
    """The room registry's piece a finishing touch is being added as, when the
    held change is an addition rather than a swap."""

    chosen_product_id: int = Field(ge=1)
    """The product the customer picked: for the swapped piece, or to add."""

    bundle_revision: int = Field(ge=0)
    """The room revision the offer was made against, so a room that moved on
    underneath it is caught rather than edited from a stale reference."""

    stage: SwapBudgetOfferStage = SwapBudgetOfferStage.STRETCH

    room_total: Decimal | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)
    room_currency: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)
    """What the room would total with the change, as the optimiser costed it -
    so a later turn can say it without working it out."""

    removed_pieces: tuple[int, ...] = Field(default=(), exclude_if=lambda v: not v)
    added_product_ids: tuple[int, ...] = Field(default=(), exclude_if=lambda v: not v)
    """A whole change held as one (`change_room`): the pieces it takes out, by
    their place among the room cards, and every product it puts in. One yes
    applies all of it."""

    @model_validator(mode="after")
    def _a_swap_or_an_addition(self) -> Self:
        if (self.bundle_ordinal is None) == (self.added_piece is None):
            raise ValueError("a held change swaps a piece or adds one, never both")
        if self.removed_pieces and not self.added_product_ids:
            raise ValueError("a held change that takes pieces out puts one in")
        return self

    @property
    def is_change(self) -> bool:
        return bool(self.added_product_ids)


class PurchaseStage(StrEnum):
    EXPLORING = "exploring"
    CONSIDERING = "considering"
    HIGH_PURCHASE_INTENT = "high_purchase_intent"


class RoomSwapState(BaseModel):
    """A room piece being swapped, and the options shown for it: while the
    room and that search are unchanged, choosing one of them - tapped, typed,
    or after comparing them - swaps it into the room, never into the cart
    (CLAUDE.md 27)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_ordinal: int = Field(ge=1)
    role: str = Field(min_length=1, max_length=60)
    bundle_revision: int = Field(ge=0)
    request: ProductSearchRequest
    """The options search: paging it keeps the swap, another search ends it."""


class FinishedRoom(BaseModel):
    """A room they designed, put in their cart and said they were done with:
    which products in the cart are its, so its lines stay labelled with it and
    "which room next?" leaves it out (CLAUDE.md 36)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    room_kind: str | None = Field(default=None, max_length=40)
    room_words: str = Field(min_length=1, max_length=60)
    """The room in customer words ("living room")."""
    product_ids: tuple[int, ...] = Field(default=(), max_length=200)


MAX_FINISHED_ROOMS = 10


MAX_CROSS_SELL_KINDS = 4
"""The kinds one cross-sell grid samples - one card each."""


class CrossSellKindPlan(BaseModel):
    """One kind Nora chose to show beside a finished pick, and how its card
    should lean: approved colours and styles, what to push down, and its
    longer side as a share of the pick's. Ranking only - nothing is hidden
    (CLAUDE.md 10.3)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str = Field(min_length=1, max_length=64)
    colours: tuple[str, ...] = Field(default=(), max_length=MAX_DIRECTION_COLOURS)
    styles: tuple[str, ...] = Field(default=(), max_length=MAX_DIRECTION_STYLES)
    avoid_colours: tuple[str, ...] = Field(default=(), max_length=MAX_DIRECTION_AVOID)
    avoid_styles: tuple[str, ...] = Field(default=(), max_length=MAX_DIRECTION_AVOID)
    size_ratio: float | None = Field(default=None, ge=0.2, le=3)


class CrossSellPlan(BaseModel):
    """Nora's plan for what goes with one pick: the kinds to show and how each
    leans. Kept for that pick, so its grid and a chip's full page of one kind
    lean alike; replaced by the next plan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    anchor_product_id: int = Field(ge=1)
    kinds: tuple[CrossSellKindPlan, ...] = Field(min_length=1, max_length=MAX_CROSS_SELL_KINDS)

    def for_kind(self, kind: str) -> CrossSellKindPlan | None:
        return next((plan for plan in self.kinds if plan.kind == kind), None)


class KindAsked(BaseModel):
    """The kind Sara last asked the customer about (`ask_about`), so the
    answers she offers on later turns are checked against what the store
    carries of it (CLAUDE.md 10.2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    commerce_category: str = Field(min_length=1, max_length=64)
    commerce_subcategory: str | None = Field(default=None, min_length=1, max_length=64)
    decided: ProductSearchRequest | None = Field(default=None, exclude_if=lambda v: v is None)
    """What they had already decided of it (seats, budget, size), so its answers
    are checked against the products meeting it, not the whole kind."""


class GoalKind(StrEnum):
    """What a customer is working toward (docs/goal-led-agents-plan.md)."""

    SEATING = "seating"
    """Seat a number of people - chosen piece by piece."""
    ROOM = "room"
    """Furnish a room; `room_project` is its engine."""
    PIECE = "piece"
    """Find one kind of thing for something - "a rug for my sofa"."""


class GoalStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    DROPPED = "dropped"


MAX_GOALS = 8
MAX_GOAL_MEMBERS = 50
MAX_GOAL_COUNT = 20


class GoalState(BaseModel):
    """One thing the customer is working toward, opened, revised and closed by
    the agents in their judgement. Code only counts its progress: the
    products chosen for it that are still in the cart, and the seats they
    give."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    goal: int = Field(ge=1)
    """Its number, kept for the session - how an agent names it."""
    kind: GoalKind
    status: GoalStatus = GoalStatus.OPEN
    summary: str = Field(min_length=1, max_length=160)
    """What it is, in the agent's words: "seat 10 in the living room"."""
    seats: int | None = Field(default=None, ge=2, le=MAX_REGULAR_SEATING_COUNT)
    """For seating: how many people it must seat."""
    for_kind: str | None = Field(default=None, max_length=64)
    """For a piece: the kind it is - an approved sub-category."""
    count: int | None = Field(default=None, ge=2, le=MAX_GOAL_COUNT, exclude_if=lambda v: v is None)
    """For a piece: how many they want ("two beds"); none is one."""
    room: str | None = Field(default=None, max_length=MAX_ROOM_WORDS)
    members: tuple[int, ...] = Field(default=(), max_length=MAX_GOAL_MEMBERS)
    """Products chosen for it - counted only while they are in the cart."""


MAX_RENDERED_PIECES = 50


class RenderedPiece(BaseModel):
    """One product in a room picture, and how many of it were drawn."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    product_id: int = Field(ge=1)
    quantity: int = Field(default=1, ge=1)


class RenderRecord(BaseModel):
    """The newest room picture the customer was shown - one product, the room
    package or pieces from Browse Catalogue - so every agent can follow up on
    it ("swap the sofa in that picture"; docs/visualization-in-chat-plan.md D4).
    Facts of what was drawn; the picture itself lives only on their screen."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: RenderSource
    pieces: tuple[RenderedPiece, ...] = Field(min_length=1, max_length=MAX_RENDERED_PIECES)
    view: RenderView | None = None
    """None when drawn in their own room photo, or one product staged alone."""
    in_their_photo: bool = False
    room_type: RoomType | None = None
    style: str | None = Field(default=None, max_length=60)
    length_m: float | None = Field(default=None, gt=0)
    width_m: float | None = Field(default=None, gt=0)


SignalKind = Literal[
    "price_too_high",
    "product_objection",
    "unsure_of_style",
    "size_worry",
    "hesitating",
    "in_a_hurry",
    "wants_a_person",
    "going_in_circles",
]
"""How the shopper is feeling in this chat: said by them and noted by an
agent (`note_signal`), or - going in circles - counted by code."""

ObjectionTopic = Literal["look", "fabric", "size", "quality", "colour", "comfort", "other"]
"""What a shopper dislikes about a product, in a fixed word - kept in the saved
event where their own words are not."""

MAX_CHAT_SIGNALS = 12
MAX_SIGNAL_WORDS = 80
MAX_SHOPPER_EVENTS = 500


class ChatSignal(BaseModel):
    """One sign of how they feel: the agents react to it in this chat, and it
    is kept with their memory as an event for phase 2's analytics. References
    and a few of their words only."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: SignalKind
    source: Literal["said", "counted"] = "said"
    product_id: int | None = Field(default=None, ge=1)
    what: ObjectionTopic | None = Field(default=None, exclude_if=lambda v: v is None)
    about: str | None = Field(default=None, min_length=1, max_length=MAX_SIGNAL_WORDS)
    """What it is about, or by when, in a few of their words - for this chat
    only: the event kept with their memory holds no words of theirs."""
    at: datetime


class Streaks(BaseModel):
    """What they did in a row, counted by code: reset by anything liked or
    added."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    turned_down_in_a_row: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    searches_without_a_pick: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    compared_again: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)


MAX_REMEMBERED_ROOMS = 6
MAX_REMEMBERED_TASTE = 12
"""Values kept per taste list - the newest. A shopper's record never grows
with use (docs/same-store-memory-plan.md)."""
MAX_REMEMBERED_SIZES = 12
MAX_REMEMBERED_BUDGETS = 12
MAX_REMEMBERED_DESIGN = 30
MAX_TAKEN_BACK = 24
"""Things they took back ("not beige after all") whose time is kept, the
newest: so an older word elsewhere never puts one back."""
MAX_SAID_AT = (
    6 * MAX_REMEMBERED_TASTE
    + MAX_REMEMBERED_SIZES
    + MAX_REMEMBERED_BUDGETS
    + MAX_REMEMBERED_ROOMS
    + MAX_NOTES
    + 1
    + MAX_TAKEN_BACK
)
"""Every thing a record can hold - each taste value, size, budget, room, note
and the name - plus what was taken back: one time each."""


class RememberedKindBudget(BaseModel):
    """The budget they gave for a kind in a chat in this store - a record of
    what they said, never applied in a later chat: a new chat asks again, and
    this answers "what was my budget?" (CLAUDE.md 13.5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str = Field(min_length=1)
    budget: PriceConstraint


class RememberedRoom(BaseModel):
    """A room they told us about, or had designed, in a chat in this store.

    Only what they said and what was designed for them: its size and walls as
    they gave them, the budget they set for it, how many use it and what for,
    what they already own, the palette Nora designed it in, and the products
    of its design. Never their taste - a room's palette is the room's."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    room: str = Field(min_length=1, max_length=60)
    """The room in customer words ("living room") - its identity in the record."""
    room_kind: str | None = Field(default=None, max_length=40)
    geometry: RoomGeometry | None = None
    layout: tuple[WallNote, ...] = Field(default=(), max_length=MAX_WALL_NOTES)
    size_declined: bool = False
    budget: PriceConstraint | None = None
    head_count: int | None = Field(default=None, ge=1, le=MAX_REGULAR_SEATING_COUNT)
    purpose: str | None = Field(default=None, max_length=MAX_ROOM_NOTE_CHARS)
    already_own: tuple[str, ...] = Field(default=(), max_length=12)
    palette: tuple[str, ...] = Field(default=(), max_length=5)
    palette_styles: tuple[str, ...] = Field(default=(), max_length=2)
    design: tuple[int, ...] = Field(default=(), max_length=MAX_REMEMBERED_DESIGN)
    """The products of its newest design, as they were to be bought."""
    in_cart: bool = False
    finished: bool = False


class ShopperMemory(BaseModel):
    """What a shopper told us in this store, kept beside their cart so a new
    chat starts knowing it (docs/same-store-memory-plan.md).

    Only what they said or did, in approved values: the taste they said, the
    sizes they gave per kind, and their rooms. Each turn writes only what it
    changed, so an old chat reopened cannot put back what they have since
    changed. A trial of phase 1: kept as long as the cart."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    colours: tuple[str, ...] = Field(default=(), max_length=MAX_REMEMBERED_TASTE)
    styles: tuple[str, ...] = Field(default=(), max_length=MAX_REMEMBERED_TASTE)
    materials: tuple[str, ...] = Field(default=(), max_length=MAX_REMEMBERED_TASTE)
    avoid_colours: tuple[str, ...] = Field(default=(), max_length=MAX_REMEMBERED_TASTE)
    avoid_styles: tuple[str, ...] = Field(default=(), max_length=MAX_REMEMBERED_TASTE)
    avoid_materials: tuple[str, ...] = Field(default=(), max_length=MAX_REMEMBERED_TASTE)
    sizes: tuple[SavedMeasurements, ...] = Field(default=(), max_length=MAX_REMEMBERED_SIZES)
    budgets: tuple[RememberedKindBudget, ...] = Field(
        default=(), max_length=MAX_REMEMBERED_BUDGETS, exclude_if=lambda v: not v
    )
    """The newest budget they gave per kind, oldest first - said back when they
    ask, never used to search unless they say it still holds."""
    rooms: tuple[RememberedRoom, ...] = Field(default=(), max_length=MAX_REMEMBERED_ROOMS)
    """Oldest first; a room said again moves to the end."""
    notes: tuple[ShopperNote, ...] = Field(
        default=(), max_length=MAX_NOTES, exclude_if=lambda v: not v
    )
    """What they told us about their home and life, oldest first."""
    first_name: str | None = Field(
        default=None, max_length=MAX_FIRST_NAME_CHARS, exclude_if=lambda v: v is None
    )
    events: tuple[ChatSignal, ...] = Field(
        default=(), max_length=MAX_SHOPPER_EVENTS, exclude_if=lambda v: not v
    )
    """Every signal from their chats, oldest first - the newest kept - for
    phase 2's analytics. Never shown to an agent in a later chat."""
    forgets: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    """How many times they asked us to forget everything. Kept when all else is
    gone, so a chat opened before the last ask - holding its own copy - knows
    to forget it too (`AgentStateV1.forgets_seen`)."""
    said_at: dict[str, datetime] = Field(
        default_factory=dict, max_length=MAX_SAID_AT, exclude_if=lambda v: not v
    )
    """When each thing it holds was last said, by what it is about
    (`services/shopper_record.py` `told_key`: "color:Beige", "size:sofa",
    "room:living room", "note:pets:two cats", "first_name") - and, for a thing
    no longer held, when they took it back. When two records meet - a guest
    signing in, another store's copy - the newest word wins, thing by thing;
    a thing with no time (kept before times were) counts as the older."""
    forgotten_at: datetime | None = Field(default=None, exclude_if=lambda v: v is None)
    """When they last asked us to forget everything, here or - once this store
    has read it - in another store: anything another record holds from before
    it is not brought in."""
    forget_to_share: datetime | None = Field(default=None, exclude_if=lambda v: v is None)
    """A forget the copy Zory keeps for every store has not yet been told of:
    told on their next chat turn that carries their sign-in, then cleared."""

    @property
    def empty(self) -> bool:
        """Nothing at all, not even a forget to pass on: no record to keep."""
        return self == ShopperMemory()

    @property
    def remembers_nothing(self) -> bool:
        """Nothing they told us, though it may still carry a forget, the times
        of what they took back and the signals kept for analytics."""
        return (
            self.model_copy(
                update={
                    "forgets": 0,
                    "events": (),
                    "said_at": {},
                    "forgotten_at": None,
                    "forget_to_share": None,
                }
            )
            == ShopperMemory()
        )


class AgentStateV1(BaseModel):
    """Structured working memory. Five domains, and nothing else."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _retired(cls, data: Any) -> Any:
        """Fields the scripted conversation kept - its question cards, taste
        questions, room checks and purchase stage - dropped on reading, so a
        session saved before they were retired still reads, unchanged."""
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in _RETIRED_STATE_FIELDS}
        return data

    schema_version: Literal["agent_state_v5"] = AGENT_STATE_VERSION
    customer_preferences: CustomerPreferenceState = CustomerPreferenceState()
    active_search: ActiveSearchState | None = None
    product_interaction: ProductInteractionState = ProductInteractionState()
    room_project: RoomProjectState | None = None
    seating_offer: SeatingOfferState | None = None
    """A seating combination in progress. Defaulted, like
    `measurements_by_type`, so every saved session still reads."""

    swap_budget_offer: SwapBudgetOfferState | None = None
    """A dearer swap awaiting the customer's yes/no on the budget. Defaulted,
    like `seating_offer`, so every saved session still reads."""
    room_swap: RoomSwapState | None = Field(default=None, exclude_if=lambda v: v is None)
    """A room piece being swapped from the options on screen (CLAUDE.md 27)."""
    goals: tuple[GoalState, ...] = Field(
        default=(), max_length=MAX_GOALS, exclude_if=lambda v: not v
    )
    """What the customer is working toward, oldest first. Defaulted and left
    out while empty, so every saved session still reads."""
    finished_rooms: tuple[FinishedRoom, ...] = Field(
        default=(), max_length=MAX_FINISHED_ROOMS, exclude_if=lambda v: not v
    )
    """Rooms they have finished, oldest first (CLAUDE.md 36)."""

    kind_asked: KindAsked | None = Field(default=None, exclude_if=lambda v: v is None)
    """The kind last asked about, for checking the answers offered about it.
    Left out while unset, so every saved session still reads."""

    cross_sell_plan: CrossSellPlan | None = Field(default=None, exclude_if=lambda v: v is None)
    """Nora's plan for what goes with the newest finished pick (CLAUDE.md
    10.3). Left out while unset, so every saved session still reads."""

    last_render: RenderRecord | None = Field(default=None, exclude_if=lambda v: v is None)
    """The newest room picture shown, whichever way it was asked for. Left out
    while unset, so every saved session still reads."""

    chat_photo: ChatPhotoState | None = Field(default=None, exclude_if=lambda v: v is None)
    """The photo sent in this chat - what it is, never the picture
    (docs/photos-and-cart-pictures-plan.md D2). Left out while unset, so every
    saved session still reads."""

    floor_plan: FloorPlanState | None = Field(default=None, exclude_if=lambda v: v is None)
    """The floor plan sent in this chat - its rooms as read, never the picture
    (app/schemas/floor_plan.py). Apart from `chat_photo`: a plan is not a photo
    to find furniture in or draw into, and the room photo they sent before it
    stays theirs. Left out while unset, so every saved session still reads."""

    room_form: RoomFormRecord | None = Field(default=None, exclude_if=lambda v: v is None)
    """The room form last shown, so the chips tapped on it are read back
    against what it offered (docs/room-form-plan.md). Left out while unset, so
    every saved session still reads."""

    order_support: OrderSupportState | None = Field(default=None, exclude_if=lambda v: v is None)
    """The order after purchase this chat is about, once the shopper proved it is
    theirs - its contact for the platform's next call, the order as read, and a
    change waiting on its code (CLAUDE.md 38). Forgotten with everything else on
    `forget_me`."""
    product_form: ProductFormRecord | None = Field(default=None, exclude_if=lambda v: v is None)
    """Sara's product form last shown, so what is tapped on it is read back
    against what it offered (docs/product-form-plan.md). Left out while unset,
    so every saved session still reads."""
    fit_form: FitFormRecord | None = Field(default=None, exclude_if=lambda v: v is None)
    """Nora's fit form last shown - the product it checks and the rooms it
    offered - so its answers are read back against it (docs/fit-form-plan.md).
    Left out while unset, so every saved session still reads."""

    reply_language: ReplyLanguage | None = Field(default=None, exclude_if=lambda v: v is None)
    """The language this customer is answered in, once settled - Arabic from
    anything Arabic they said, English only when they asked for it; None is
    English by default (docs/arabic-replies-plan.md). Presentation only.
    Defaulted, so every saved session still reads; and left out of the saved
    session while unset, so a session that never settled a language is exactly
    what code without this field writes and reads."""

    signals: tuple[ChatSignal, ...] = Field(
        default=(), max_length=MAX_CHAT_SIGNALS, exclude_if=lambda v: not v
    )
    """How they feel in this chat, newest last - every agent reacts to them;
    none carries into another chat."""
    streaks: Streaks = Field(default_factory=Streaks, exclude_if=lambda v: v == Streaks())
    going_in_circles: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    """The streaks past their limit now (`turned_down_in_a_row`, ...): every
    agent is told the chat is going in circles."""

    forgets_seen: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    forgets_seen_by: str | None = Field(
        default=None, min_length=1, max_length=64, exclude_if=lambda v: v is None
    )
    """Whose forgets `forgets_seen` counts: the shopper the chat belonged to
    when it last looked. A chat a guest brings into an account at sign-in
    starts counting from the account's, and is never wiped for a forget the
    account asked before it came."""
    """The shopper's `ShopperMemory.forgets` as this chat last saw it: when
    their record shows more, they asked another chat to forget everything, and
    this chat forgets its own copy as it loads."""

    memory_forgotten: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    """How many times they asked, in this chat, that we forget what we know
    of them (`forget_me`): each ask deletes their record in this store when
    the turn is saved. A count, so a second ask is seen as one."""

    from_before: ShopperMemory | None = Field(default=None, exclude_if=lambda v: v is None)
    """What this shopper had told us in earlier chats in this store, as it
    stood when this chat began - shown to every agent as known from before.
    Their taste and sizes were also put into this chat's own state then; a
    room becomes this chat's only when they say it is the same room. A chat a
    guest brings into their account takes the account's in its place."""

    signed_in_from: str | None = Field(
        default=None, min_length=1, max_length=64, exclude_if=lambda v: v is None
    )
    """The guest this chat belonged to before they signed in mid-chat, until
    the next chat reply is saved: until then every load joins what the account
    knows into this chat (`services/shopper_record.py` `joined_chat`), and the
    chat turn reads their cross-store preferences as a new chat would."""
    welcome_back: bool = Field(default=False, exclude_if=lambda v: not v)
    """Set with `signed_in_from` when the account brought something this chat
    did not know: the next reply welcomes them back, once."""

    @model_validator(mode="after")
    def _presented_matches_the_executed_search(self) -> Self:
        """A presented list must name the search lineage that produced it.

        Without this, "the second one" could resolve against results the
        customer can no longer see.
        """
        revision = self.product_interaction.presented_search_revision
        if revision is None:
            return self
        if self.active_search is None:
            raise ValueError("presented_search_revision requires an active_search")
        if revision != self.active_search.revision:
            raise ValueError("presented_search_revision must equal active_search.revision")
        if revision < 1:
            raise ValueError("a presented result set implies a committed search revision")
        return self
