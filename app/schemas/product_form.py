"""The product form: Sara's questions about a kind, asked together.

When a shopper names a kind and two or more questions are still open, Sara
shows one small form instead of asking one question a reply - every one still
questions, the budget always among them while it is unknown
(docs/product-form-plan.md).

What the client draws (`ProductForm`), what the session remembers so a tapped
option can be read back (`ProductFormRecord`), and the answers the client sends
(`ProductFormAction`). A client names an option by its key and never invents
one: a key the form did not offer is dropped.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ProductFormQuestionKind = Literal[
    "budget", "shape", "kind", "colours", "styles", "materials", "seats", "size"
]

CHOSEN_QUESTIONS: tuple[ProductFormQuestionKind, ...] = (
    "shape",
    "kind",
    "colours",
    "styles",
    "seats",
)
"""What Sara may choose to ask; the budget is code's, on every form while it
is unknown. The shape is a sofa's alone (`seating_v1.yaml` `shapes`), offered
only where the store stocks two or more of its types, and asked when she chooses
it (2026-12-29). Size and material are off the form (2026-12-16): asked, if at
all, as a follow-up once products are shown, where the cards make them easy to
answer. Their builders
stay so they can come back by adding them here."""

MAX_ON_A_FORM = 8
"""Every question kind once: no form is capped below what Sara chooses
(agreed 2026-12-15)."""

MAX_FORM_TEXT = 200
MAX_PICKS = 20
"""As many as a question can offer (`product_form.max_options` is at most 20)."""

SizeSide = Literal["longer", "shorter"]


class ProductFormChoice(BaseModel):
    """One option: its key, sent back when tapped, and its words."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)


class ProductFormRange(BaseModel):
    """Number boxes within the store's own range for the kind: From and To for
    the size, one Up to for the budget."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    minimum: Decimal = Field(gt=0)
    maximum: Decimal = Field(gt=0)
    step: Decimal = Field(gt=0)
    unit: str = Field(min_length=1, max_length=12)
    """The unit's word beside the boxes ("cm", "SAR")."""
    from_label: str | None = Field(default=None, min_length=1, max_length=40)
    """The first box's word ("From"); None for a budget's one box."""
    to_label: str = Field(min_length=1, max_length=40)
    """The last box's word ("To", "Up to")."""

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.minimum > self.maximum:
            raise ValueError("a range's minimum cannot exceed its maximum")
        return self


class ProductFormQuestion(BaseModel):
    """One question on the form: options with a box to type, or number boxes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: ProductFormQuestionKind
    label: str = Field(min_length=1, max_length=80)
    hint: str | None = Field(default=None, min_length=1, max_length=160)
    """A line under the label: the store's range for the size and the budget
    ("Sofas here are 150 to 280 cm wide")."""
    choices: tuple[ProductFormChoice, ...] = ()
    max_choices: int = Field(default=1, ge=1)
    placeholder: str | None = Field(default=None, min_length=1, max_length=80)
    """The box under the options, for an answer in their own words."""
    range: ProductFormRange | None = None

    @model_validator(mode="after")
    def _answerable(self) -> Self:
        if not self.choices and self.range is None:
            raise ValueError("a question needs options or number boxes")
        return self


class ProductForm(BaseModel):
    """The form, as a client draws it, in the reply's language."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int = Field(ge=1)
    """Which form this is in the session. The answers name it, so an old form
    cannot answer a newer one."""
    questions: tuple[ProductFormQuestion, ...] = Field(min_length=2, max_length=MAX_ON_A_FORM)
    note_label: str = Field(min_length=1, max_length=120)
    """The last section, a box for anything else in their own words ("Anything
    else you'd like me to keep in mind? (Optional)"). Not one of the questions."""
    note_placeholder: str = Field(min_length=1, max_length=80)
    submit_label: str = Field(min_length=1, max_length=160)
    """The one button, worded for the kind ("Show me sofas"). Nothing on the
    form is required: sent empty, it shows products at once."""


class ProductFormRecord(BaseModel):
    """The form the session last showed, so its answers can be read back."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int = Field(ge=1)
    commerce_category: str = Field(min_length=1)
    commerce_subcategory: str | None = None
    asked: tuple[ProductFormQuestionKind, ...] = ()
    offered: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    """Each option question's kind and the keys it offered."""
    currency: str | None = None
    size_side: SizeSide | None = None
    size_flat: bool = False
    """The size boxes measure a flat thing's face rather than its floor."""
    size_word: str | None = None
    """What the size boxes measure, in English ("wide", "long", "deep")."""
    size_minimum: Decimal | None = None
    size_maximum: Decimal | None = None
    shapes: dict[str, str] = Field(default_factory=dict)
    """The shape question's keys and the type each searches ("sectional":
    "sectional-sofa")."""
    shapes_without_seats: tuple[str, ...] = ()
    """The shapes the seats answer does not apply to: a single seater seats
    one, a chaise lounge is never counted in seats."""


class ProductFormAnswer(BaseModel):
    """One question's answer: the keys tapped, the words typed, or the boxes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    question: ProductFormQuestionKind
    picked: tuple[str, ...] = Field(default=(), max_length=MAX_PICKS)
    text: str | None = Field(default=None, min_length=1, max_length=MAX_FORM_TEXT)
    amount_from: Decimal | None = Field(default=None, ge=0)
    amount_to: Decimal | None = Field(default=None, ge=0)
    """The size's From and To (cm), or the budget's Up to (`amount_to`)."""

    @field_validator("text", mode="before")
    @classmethod
    def _blank_is_unanswered(cls, value: object) -> object:
        """A box left empty - "" or spaces, as a widget may send it - is no
        answer, never a refused request."""
        return None if isinstance(value, str) and not value.strip() else value


class ProductFormAction(BaseModel):
    """The answers to the product form, sent with one tap on its button."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    form: int = Field(ge=1)
    answers: tuple[ProductFormAnswer, ...] = Field(default=(), max_length=MAX_ON_A_FORM)
    note: str | None = Field(default=None, min_length=1, max_length=MAX_FORM_TEXT)
    """Anything else they typed in the form's last box."""

    @field_validator("note", mode="before")
    @classmethod
    def _blank_is_no_note(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value
