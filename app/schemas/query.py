"""Query-understanding contracts.

Two shapes live here: what the model is asked to emit
(:class:`CommerceInterpretation`), and what the service returns
(:data:`QueryInterpretation`).

The model's shape maps only onto concepts M6 discovery can already execute.
There is deliberately no confidence score, no reasoning trace, no ranked
alternatives and no style/colour/material/room field: a field the pipeline
cannot use is a field that invites invented certainty (CLAUDE.md 12.1).
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from app.core.exceptions import DimensionSemanticsMissingError
from app.schemas.discovery import (
    DimensionConstraintKind,
    ProductSearchRequest,
    ProductSort,
)
from app.taxonomy.attributes import AttributeFamily, CatalogAttributes
from app.taxonomy.dimensions import DimensionRole, FloorSide, UnsupportedDimensionReason
from app.taxonomy.features import FeatureValues
from app.taxonomy.registry import CommerceTaxonomy

WeightUnit = Literal["kg", "g", "lb"]

KILOGRAMS_PER: dict[str, Decimal] = {
    "kg": Decimal(1),
    "g": Decimal("0.001"),
    "lb": Decimal("0.45359237"),
}
"""A weight in the customer's unit, in kilograms - the unit the store lists."""


class ConstraintStrength(StrEnum):
    """How firmly the customer expressed a constraint.

    Three states, deliberately. No confidence score, no probability, no
    priority ordering: this records what the customer's words committed to,
    not how sure anything is.
    """

    LOCKED = "locked"
    """An explicit requirement or bound: "maximum 5000 SAR", "3-seater"."""

    PREFERRED = "preferred"
    """Explicitly a preference: "I'd prefer to stay under 5000"."""

    APPROXIMATE = "approximate"
    """Explicitly approximate: "around 5000 SAR", "roughly four seats"."""


class RequirementFamily(StrEnum):
    """Kinds of requirement the current search engine cannot enforce."""

    COLOR = "color"
    STYLE = "style"
    MATERIAL = "material"
    DIMENSIONS = "dimensions"


class DimensionConstraintSemantics(BaseModel):
    """How firmly one measurement was expressed, keyed by the role it restricts.

    Keyed by :class:`DimensionRole` rather than by position, because a query may
    hold several measurements at different strengths - "around 220 cm wide but
    it must be under 100 cm deep" - and a policy that read the wrong entry would
    widen a bound the customer locked.

    Carries no value: the numbers live on the request, and duplicating them here
    would create two figures that could disagree.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: DimensionRole
    strength: ConstraintStrength


class PlanarDimensionSemantics(BaseModel):
    """How firmly a pair of sides was expressed.

    One strength for the pair, not one per side: "around 200 x 300" loosens the
    rug, not one of its edges.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    strength: ConstraintStrength


class ConstraintSemantics(BaseModel):
    """How the customer expressed each relaxable constraint.

    A field is None when that constraint is absent from the request; a present
    constraint always carries a strength.

    `commerce_category` is deliberately absent and is not relaxable. The
    product family is the basic intent anchor: a customer asking for lighting
    has not asked for tables, and no future policy may decide otherwise.

    Scalar price and capacity bounds are singular, so each is one field.
    Measurements are not: a request may carry several, so they arrive as a
    collection keyed by role.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    subcategory: ConstraintStrength | None = None
    price_min: ConstraintStrength | None = None
    price_max: ConstraintStrength | None = None
    seating_min: ConstraintStrength | None = None
    seating_max: ConstraintStrength | None = None
    dimensions: tuple[DimensionConstraintSemantics, ...] = ()
    """One entry per request dimension, at most one per role."""

    planar_dimension: PlanarDimensionSemantics | None = None
    """Set exactly when the request carries a planar pair."""

    @model_validator(mode="after")
    def _check_roles_unique(self) -> Self:
        roles = [entry.role for entry in self.dimensions]
        if len(roles) != len(set(roles)):
            raise ValueError("a dimension role may carry only one strength")
        return self

    def strength_for_dimension(self, role: DimensionRole) -> ConstraintStrength:
        """The recorded strength for one measurement.

        Raises rather than defaulting. A policy that silently read LOCKED for a
        role nobody recorded would look safe while hiding a broken contract;
        one that silently read PREFERRED would widen without permission.
        """
        for entry in self.dimensions:
            if entry.role is role:
                return entry.strength
        raise DimensionSemanticsMissingError(role=str(role))

    def planar_dimension_strength(self) -> ConstraintStrength | None:
        """The pair's strength, or None when the request carries no pair."""
        return None if self.planar_dimension is None else self.planar_dimension.strength


def validate_dimension_correspondence(
    request: ProductSearchRequest, semantics: ConstraintSemantics
) -> None:
    """Every request dimension has exactly one strength, and no strength is orphaned.

    The request and its semantics are deliberately separate structures
    (CLAUDE.md 13.2), which means their correspondence is an invariant somebody
    has to enforce. Enforcing it here, at construction, is what lets
    :meth:`ConstraintSemantics.strength_for_dimension` refuse to guess.

    Public because two contracts need exactly this rule: the per-turn
    :class:`ResolvedSearch` and the durable `ActiveSearchState`. One
    implementation, so the two cannot drift.
    """
    wanted = sorted(constraint.role for constraint in request.dimensions)
    recorded = sorted(entry.role for entry in semantics.dimensions)
    if wanted != recorded:
        raise ValueError("every request dimension needs exactly one recorded strength")
    if (request.planar_dimensions is None) != (semantics.planar_dimension is None):
        raise ValueError("a planar pair and its strength must be present together")


class AttributeInterpretation(BaseModel):
    """One colour or style the customer mentioned, as the model read it.

    `canonical_value` is the approved value the customer's words translate to.
    A phrase that fits several arrives as several entries - "dark grey" as Grey
    and Charcoal - each keeping their own words. It stays null only when no
    approved value fits, and their words are kept for ranking.
    """

    model_config = ConfigDict(frozen=True)

    family: AttributeFamily
    raw_value: str = Field(min_length=1, description="The customer's own words for it.")
    canonical_value: str | None = Field(
        default=None,
        description=(
            "One approved value their words translate to; use one entry per "
            "fitting value. Null only when no approved value fits."
        ),
    )
    strength: ConstraintStrength = Field(
        description=(
            "locked only when they were explicitly strict ('only', 'must be', "
            "'nothing else'). Ordinary wanting is preferred; a hedge is "
            "approximate."
        )
    )


class DimensionInterpretation(BaseModel):
    """One measurement the customer stated, as the model read it.

    `role` is null when they gave a number without saying which measurement it
    was - "a sofa under 200 cm" - which is a question to ask, not a gap to fill.
    """

    model_config = ConfigDict(frozen=True)

    role: DimensionRole | None = Field(
        default=None,
        description=(
            "Which measurement they meant: overall_width for how wide it is "
            "across the front, depth for front-to-back, height for how tall, "
            "length for how long a table is. Null if they gave a number but "
            "never said which measurement."
        ),
    )
    side: FloorSide | None = Field(
        default=None,
        description=(
            "Which floor side of the piece that measurement is: longer for "
            "its long side, shorter for its short side (any depth), null for "
            "height."
        ),
    )
    kind: DimensionConstraintKind = Field(
        description=(
            "max for 'under' or 'no more than', min for 'at least', range for "
            "'between A and B', target for 'around' or 'about'."
        )
    )
    min_value: str | None = Field(
        default=None, description="Lower bound as a plain decimal string, no unit."
    )
    max_value: str | None = Field(
        default=None, description="Upper bound as a plain decimal string, no unit."
    )
    target_value: str | None = Field(
        default=None, description="The figure to sit near, for a target."
    )
    unit: str | None = Field(
        default=None,
        description=(
            "The unit they used: cm, mm, m, in, ft. Null if they gave a bare "
            "number with no unit - never assume one."
        ),
    )
    strength: ConstraintStrength = Field(
        default=ConstraintStrength.LOCKED,
        description=(
            "locked for a plain requirement, preferred if they softened it, "
            "approximate if they said the figure itself was loose."
        ),
    )


class SpaceInterpretation(BaseModel):
    """How wide the wall or spot is where the piece will go - the space it
    must fit, not a size of the piece."""

    model_config = ConfigDict(frozen=True)

    value: str = Field(description="The width of the space as a plain decimal string, no unit.")
    unit: str | None = Field(
        default=None,
        description=(
            "The unit they used: cm, mm, m, in, ft. Null if they gave a bare "
            "number with no unit - never assume one."
        ),
    )


class PlanarDimensionInterpretation(BaseModel):
    """Two sides given together, as in "a rug 200 x 300 cm"."""

    model_config = ConfigDict(frozen=True)

    first_value: str = Field(description="The first side, a plain decimal string.")
    second_value: str = Field(description="The second side, a plain decimal string.")
    unit: str | None = Field(default=None, description="cm, mm, m, in or ft.")
    strength: ConstraintStrength = ConstraintStrength.LOCKED


class UnsupportedDimension(BaseModel):
    """A measurement the customer asked for that this catalog cannot answer.

    Their intent was clear; the stored axes for that product type are not
    reliable enough to filter on. Asking again cannot repair that, so this is
    not a clarification.
    """

    model_config = ConfigDict(frozen=True)

    role: DimensionRole
    kind: DimensionConstraintKind
    min_cm: Decimal | None = None
    max_cm: Decimal | None = None
    target_cm: Decimal | None = None
    strength: ConstraintStrength = ConstraintStrength.LOCKED
    """Preserved as provenance. Nothing may relax on it - the measurement was
    never applied, so there is no result to widen."""

    reason: UnsupportedDimensionReason


class SemanticPreference(BaseModel):
    """A colour or style the customer leaned towards without ruling others out.

    Used for ranking, never as a filter: excluding every product that is not
    Beige because someone said they wanted a beige sofa would throw away what
    they might have chosen.
    """

    model_config = ConfigDict(frozen=True)

    family: AttributeFamily
    raw_value: str
    canonical_value: str | None = None
    strength: ConstraintStrength


class UnresolvedAttribute(BaseModel):
    """A strict requirement the catalog cannot currently guarantee."""

    model_config = ConfigDict(frozen=True)

    family: AttributeFamily
    raw_value: str


class CommerceInterpretation(BaseModel):
    """The strict structured output the model must produce.

    Every field is optional because the customer may not have said anything
    about it. Absence means "not stated", never "assume a default".

    Amounts are strings rather than numbers so money never passes through a
    binary float on its way to :class:`~decimal.Decimal`.
    """

    model_config = ConfigDict(frozen=True)

    commerce_category: str | None = Field(
        default=None,
        description=(
            "The commerce category from the approved taxonomy, or null when the "
            "customer has not said enough to determine one."
        ),
    )
    commerce_subcategory: str | None = Field(
        default=None,
        description=(
            "A subcategory listed under that exact category in the approved "
            "taxonomy, or null when the customer was not that specific."
        ),
    )
    price_min: str | None = Field(
        default=None,
        description=(
            "Minimum price as a plain decimal string, e.g. '2500'. "
            "No currency symbols or thousands separators."
        ),
    )
    price_max: str | None = Field(
        default=None,
        description=(
            "Maximum price as a plain decimal string, e.g. '6000'. "
            "No currency symbols or thousands separators."
        ),
    )
    price_currency: str | None = Field(
        default=None,
        description=(
            "The currency code the customer stated, e.g. 'SAR'. Null when they "
            "named an amount without a currency. Never guess one."
        ),
    )
    seating_capacity_min: int | None = Field(
        default=None, description="Minimum number of seats the customer asked for."
    )
    seating_capacity_max: int | None = Field(
        default=None, description="Maximum number of seats the customer asked for."
    )
    weight_min: str | None = Field(
        default=None,
        description=(
            "The least the piece may weigh, as a plain decimal string in weight_unit, "
            "e.g. '10'. Null unless they gave a weight."
        ),
    )
    weight_max: str | None = Field(
        default=None,
        description=(
            "The most the piece may weigh, as a plain decimal string in weight_unit - "
            "'under 3 kg', 'below 3kg weight', 'lighter than 3 kg' is '3'. Null unless "
            "they gave a weight."
        ),
    )
    weight_unit: WeightUnit | None = Field(
        default=None,
        description="The unit of weight_min and weight_max as they said it. Null is kg.",
    )
    on_discount: bool | None = Field(
        default=None,
        description=(
            "True only when they asked for products on discount or sale ('sofas on "
            "sale', 'anything discounted'). Never set it otherwise, and never ask about it."
        ),
    )
    rating_at_least: str | None = Field(
        default=None,
        description=(
            "The lowest rating they will accept, in stars out of 5, as a plain decimal "
            "string - '4 stars and up' is '4', 'rated 90% or more' is '4.5'. Only when "
            "they asked for it; "
            "never ask about it. 'Best rated' is a sort, not this."
        ),
    )
    sort: ProductSort | None = Field(
        default=None,
        description=(
            "Only when the customer explicitly asked for an order: cheapest or most "
            "expensive (price), best rated (best_rated), best selling / most popular "
            "(best_selling), or the biggest discount first (biggest_discount). Null "
            "otherwise."
        ),
    )
    commerce_subcategory_strength: ConstraintStrength | None = Field(
        default=None,
        description=(
            "How firmly they asked for that specific product type. Set only "
            "when they softened it ('I'd prefer', 'something like'). Null "
            "otherwise, which is read as a firm requirement."
        ),
    )
    price_min_strength: ConstraintStrength | None = Field(
        default=None,
        description="How firmly the minimum price was expressed. Null unless softened.",
    )
    price_max_strength: ConstraintStrength | None = Field(
        default=None,
        description="How firmly the maximum price was expressed. Null unless softened.",
    )
    seating_capacity_min_strength: ConstraintStrength | None = Field(
        default=None,
        description="How firmly the minimum seat count was expressed. Null unless softened.",
    )
    seating_capacity_max_strength: ConstraintStrength | None = Field(
        default=None,
        description="How firmly the maximum seat count was expressed. Null unless softened.",
    )
    attributes: list[AttributeInterpretation] = Field(
        default_factory=list,
        description=(
            "Every colour and style the customer mentioned, whether or not the "
            "approved vocabulary contains it. Empty when they mentioned none."
        ),
    )
    dimensions: list[DimensionInterpretation] = Field(
        default_factory=list,
        description=(
            "Every explicit measurement they stated, with a number they could "
            "be quoted on. Empty when they gave none. A standard size name "
            "everyone reads alike - a single, double, queen or king bed or "
            "mattress - is its usual width range on the shorter side, "
            "approximate. A vague word such as compact, small or low-profile "
            "is not a measurement."
        ),
    )
    planar_dimensions: PlanarDimensionInterpretation | None = Field(
        default=None,
        description=(
            "Two sides given together as 'A x B' - '160 x 200', '220 by 90' - "
            "for any piece. Null otherwise."
        ),
    )
    space_width: SpaceInterpretation | None = Field(
        default=None,
        description=(
            "How wide the wall, gap or spot is where the piece will go - 'my "
            "wall is about 400 cm', 'the space is 3 m'. Never a measurement "
            "of the piece itself, and never also in dimensions. Null otherwise."
        ),
    )
    unsupported_requirements: list[RequirementFamily] = Field(
        default_factory=list,
        description=(
            "Requirements the customer stated explicitly that no field of this "
            "search can hold: a size or dimension the measurement fields cannot "
            "express. Never a colour or a style - those go in the colour and style "
            "lists. Never a material: a material they want goes in semantic_text "
            "and ranks the results. Empty in almost every search."
        ),
    )
    semantic_text: str | None = Field(
        default=None,
        description=(
            "What the customer wants of this kind, in a few words, from the "
            "whole conversation - their answers to your questions included "
            "(shape, material, theme, feel, use) - with the parts already "
            "captured by the fields above left out: no prices, no measurements, "
            "no seat counts. 'a warm neutral sofa under 5000' gives 'warm neutral "
            "sofa'; 'a round one', then 'wood', then 'modern' gives 'round wooden "
            "modern center table'. Null when nothing descriptive was said."
        ),
    )
    multiple_product_types: bool = Field(
        default=False,
        description=(
            "True when the customer asked for two or more different kinds of "
            "product in one message, so a single search cannot cover it."
        ),
    )


def build_constrained_attribute(
    attributes: CatalogAttributes,
) -> type[AttributeInterpretation]:
    """`AttributeInterpretation` with `canonical_value` restricted to the registry.

    Every family shares one enumeration because the response schema cannot
    express "a colour when family is colour". Deterministic validation checks
    the value belongs to the family that was claimed, so a style can never be
    accepted as a colour.
    """
    approved = tuple(sorted(attributes.colors | attributes.styles | attributes.materials))
    return create_model(
        "ConstrainedAttributeInterpretation",
        __base__=AttributeInterpretation,
        canonical_value=(Literal[approved] | None, None),
    )


def build_constrained_interpretation(
    taxonomy: CommerceTaxonomy,
    attributes: CatalogAttributes,
) -> type[CommerceInterpretation]:
    """`CommerceInterpretation` with its taxonomy fields restricted to the registry.

    The enumerations are generated from the registry, so this adds no second
    source of vocabulary - change the registry and this changes with it.

    This exists because instructions alone are not a constraint. Measured on
    the golden set, the model kept answering `side-table` for "a table beside
    my sofa": a superseded value absent from the prompt's list but strongly
    present in its training. Restricting the response schema makes the value
    unrepresentable rather than merely discouraged.

    It replaces nothing. Deterministic validation still runs afterwards, and
    still has work to do: an enumeration cannot express that `chandelier` is
    invalid *under* `seating` (CLAUDE.md 14.4).
    """
    categories = tuple(sorted(taxonomy.categories))
    subcategories = tuple(
        sorted(
            {
                subcategory
                for category in taxonomy.categories
                for subcategory in taxonomy.subcategories(category)
            }
        )
    )
    return create_model(
        "ConstrainedCommerceInterpretation",
        __base__=CommerceInterpretation,
        commerce_category=(Literal[categories] | None, None),
        commerce_subcategory=(Literal[subcategories] | None, None),
        attributes=(list[build_constrained_attribute(attributes)], ...),  # type: ignore[misc]
    )


class ClarificationReason(StrEnum):
    """Why a usable search request could not be built from the message."""

    NO_COMMERCE_CATEGORY = "no_commerce_category"
    """Not enough information to determine even a product category."""

    MISSING_PRICE_CURRENCY = "missing_price_currency"
    """An amount was given with no currency, and none can be assumed."""

    MULTIPLE_PRODUCT_TYPES = "multiple_product_types"
    """Several kinds of product were asked for; one search cannot serve them."""

    MISSING_DIMENSION_ROLE = "missing_dimension_role"
    """A measurement was given without saying which measurement it was."""

    MISSING_DIMENSION_UNIT = "missing_dimension_unit"
    """A measurement was given with no unit, and none can be assumed."""


class ClarificationRequired(BaseModel):
    """The customer must be asked one question before discovery can run.

    Deliberately minimal: the reason is all the future Customer Agent needs in
    order to ask. No confidence, no guessed categories, no reasoning.
    """

    model_config = ConfigDict(frozen=True)

    reason: ClarificationReason


class RankingLean(BaseModel):
    """A designer's direction beyond colour and style leanings: what to push
    down, and the size to sit near. Orders products, never filters them; the
    customer's own words always come first (docs/designer-led-shopping-plan.md,
    4.2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    features_wanted: tuple[FeatureValues, ...] = Field(default=(), exclude_if=lambda v: not v)
    """Features the customer would like (CLAUDE.md 39): products listed with
    one first, those that do not say next, those listed as something else last
    - right after their own colours and styles, never hidden."""
    learned: bool = False
    """Taste learned from likes, picks and More like this has been worked out
    for this search - so a ✕ on a suggested chip stays removed (phase 5)."""
    learned_for: str | None = None
    """The kind of piece it was worked out for: a colour learned for sofas
    never leans sectionals, so a change of kind works it out again."""
    learned_colours: tuple[str, ...] = ()
    learned_styles: tuple[str, ...] = ()
    """What they liked, picked or asked more like of: ranked after what they
    said and before the designer - colour only from pieces of this kind,
    style from any."""
    said_avoid_colours: tuple[str, ...] = ()
    said_avoid_styles: tuple[str, ...] = ()
    said_avoid_materials: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    """What they said they would rather avoid: pushed down right after what
    they said they like, ahead of anything learned or suggested - never
    hidden."""
    colours: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    """The designer's colours and styles: ranked after the customer's own
    preferences, never sharing their tier - a customer's White leads a
    designer's Modern however many pieces are Modern."""
    avoid_colours: tuple[str, ...] = ()
    avoid_styles: tuple[str, ...] = ()
    avoid_materials: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    """Main materials put last in this search for a need they told us of
    (cats: delicate fabrics) - below everything they said, never hidden."""
    space_cm: Decimal | None = Field(default=None, gt=0)
    """How wide the wall or spot is that the piece must fit, as the customer
    gave it. The fit itself is a filter on the request (overall width at most
    this); what suits the space orders, through `size_target_cm`."""
    space_fitted: bool = False
    """The designer has been asked what suits `space_cm` - answered or not -
    so paging and refinements do not ask again."""
    size_target_cm: Decimal | None = Field(default=None, gt=0)
    """The longer floor side to sit near, worked out by code from a
    designer's proportion - of the picked piece's real measurements, or of the
    space it must fit."""

    fit_side_cm: Decimal | None = Field(default=None, gt=0, exclude_if=lambda v: v is None)
    """The shorter floor side a piece that goes in the pick should have - a
    mattress for a bed frame - as the designer read it off the pick. The
    pieces in that size come first; nothing is hidden."""

    def for_another_kind(self) -> RankingLean:
        """This lean carried to another kind of piece: the space they gave
        still holds, but what suits it is worked out again for the new kind -
        a width that suits a sofa says nothing about a sofa set, nor a
        mattress's size about anything else."""
        return self.model_copy(
            update={
                "size_target_cm": None,
                "space_fitted": False,
                "fit_side_cm": None,
                # A headboard says nothing about a wardrobe.
                "features_wanted": (),
            }
        )


class ResolvedSearch(BaseModel):
    """The message became a request M6 discovery can execute as-is.

    `request` is the exact executable query and carries no relaxation metadata;
    `semantics` records how the customer expressed those same constraints.
    Discovery consumes only the former and knows nothing of constraint
    strength.
    """

    model_config = ConfigDict(frozen=True)

    request: ProductSearchRequest
    semantics: ConstraintSemantics = ConstraintSemantics()
    semantic_preferences: tuple[SemanticPreference, ...] = ()
    """Colour and style leanings, for semantic ranking. Never filters."""

    seat_preference: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None)
    """How many they said usually sit there, as a tap on the opening - it
    orders, never filters: pieces reviewed to seat that many first, unknown
    seat counts next, smaller ones last. A seat count they state in words is a
    requirement instead (`request.seating_capacity`, CLAUDE.md 13.1)."""

    lean: RankingLean | None = Field(default=None, exclude_if=lambda v: v is None)
    """A designer's direction for a suggested piece - see `RankingLean`."""

    customer_words: str | None = Field(default=None, exclude_if=lambda v: v is None)
    """The customer's own message for this search, figures taken out - ranked
    on beside whatever the agent wrote, so their words order the cards even
    when the agent's search left them out. Orders, never filters, and only on
    a search they asked for; never a tap's stand-in words."""

    semantic_text: str | None = None
    """Descriptive wording left after the structured constraints were taken out.

    Feeds the ranking query embedding and nothing else. It can never change a
    category, a bound, a colour requirement or a retailer: every
    correctness-critical value lives in `request` and `semantics`. Price
    wording measurably degrades semantic ranking (M9A), which is why the
    structured fields keep it and this does not.
    """

    unmatched_strict: tuple[UnresolvedAttribute, ...] = ()
    """Strict colours or styles no approved value expresses - "only red" when
    the vocabulary has no red.

    No product can match them, so the search runs without them, as the same
    last resort as a strict colour nothing in stock carries: the closest
    products are ranked first (they are also preferences) and the result
    records the lifted requirement, so the reply says plainly none matched.
    """

    @model_validator(mode="after")
    def _check_dimensions(self) -> Self:
        validate_dimension_correspondence(self.request, self.semantics)
        return self


class UnresolvedStrictRequirement(BaseModel):
    """The customer was strict about something the catalog cannot guarantee.

    "It must be red" names no approved colour, so no filter can honour it and
    no semantic ranking can promise it. Softening it to a preference would
    quietly ignore the word "must"; mapping red onto Ruby would answer a
    question they did not ask.

    A distinct outcome, excluded from relaxation, so the conversational layer
    settles it before anything is widened.
    """

    model_config = ConfigDict(frozen=True)

    request: ProductSearchRequest
    semantics: ConstraintSemantics = ConstraintSemantics()
    unresolved: tuple[UnresolvedAttribute, ...]
    semantic_preferences: tuple[SemanticPreference, ...] = ()
    semantic_text: str | None = None
    """Kept so a caller that searches anyway loses none of what was said."""

    @model_validator(mode="after")
    def _check_dimensions(self) -> Self:
        validate_dimension_correspondence(self.request, self.semantics)
        return self


class UnsupportedDimensionRequirement(BaseModel):
    """The customer's measurement was clear; this catalog cannot honour it.

    Distinct from a clarification: nothing the customer could say would make
    the stored axes for that product type reliable. Distinct from a resolved
    search: the request that survives does not carry the measurement, and a
    caller must not present its results as satisfying it.
    """

    model_config = ConfigDict(frozen=True)

    request: ProductSearchRequest
    semantics: ConstraintSemantics = ConstraintSemantics()
    unsupported_dimensions: tuple[UnsupportedDimension, ...]
    semantic_preferences: tuple[SemanticPreference, ...] = ()
    semantic_text: str | None = None
    """What the customer wants beyond what was not applied - their colours and
    styles, and the agent's description - so the search still ranks by it."""

    @model_validator(mode="after")
    def _check_dimensions(self) -> Self:
        validate_dimension_correspondence(self.request, self.semantics)
        return self


class UnsupportedRequirement(BaseModel):
    """The customer stated a requirement this engine cannot enforce yet.

    A distinct type, not a flag on :class:`ResolvedSearch`, so the executable
    request cannot be run by a caller that simply forgot to check. The request
    is still carried - colour or style being unsupported does not make the rest
    of the message worthless - but returning it under a different type forces
    the caller to say something honest about what could not be applied.
    """

    model_config = ConfigDict(frozen=True)

    request: ProductSearchRequest
    semantics: ConstraintSemantics = ConstraintSemantics()
    unsupported: tuple[RequirementFamily, ...]
    semantic_preferences: tuple[SemanticPreference, ...] = ()
    semantic_text: str | None = None
    """What the customer wants beyond what was not applied - their colours and
    styles, and the agent's description - so the search still ranks by it."""

    @model_validator(mode="after")
    def _check_dimensions(self) -> Self:
        validate_dimension_correspondence(self.request, self.semantics)
        return self


QueryInterpretation = (
    ResolvedSearch
    | UnresolvedStrictRequirement
    | UnsupportedDimensionRequirement
    | UnsupportedRequirement
    | ClarificationRequired
)
"""A request, a request with caveats, or a question. Never a guess."""
