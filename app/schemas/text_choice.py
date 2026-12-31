"""Conversational answers proposed alongside a question, without executable actions."""

from pydantic import BaseModel, ConfigDict, Field


class TextReplyChoice(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=200)


class CardAction(TextReplyChoice):
    """A chip on the cards (CLAUDE.md 10.2), which the agent may flag as the
    one that adds a product to the cart: code puts it first and the customer
    sees it filled, read from the flag - never from the chip's words."""

    adds_to_cart: bool = Field(
        default=False,
        description=(
            "True only on the chip that adds a product to the cart - 'Add 2nd to cart', "
            "'Add this to cart' - for the product your words recommend; one chip at most."
        ),
    )


def validate_text_choices[C: TextReplyChoice](choices: tuple[C, ...]) -> tuple[C, ...]:
    """Repeated labels or answers are not distinct choices."""
    for field in ("label", "value"):
        values = [getattr(choice, field).casefold() for choice in choices]
        if len(set(values)) != len(values):
            raise ValueError(f"reply choices must have distinct {field}s")
    return choices


def validate_card_actions(actions: tuple[CardAction, ...]) -> tuple[CardAction, ...]:
    """Distinct chips, with one at most flagged as the add to the cart: the
    customer sees one filled chip, never two competing."""
    validate_text_choices(actions)
    if sum(action.adds_to_cart for action in actions) > 1:
        raise ValueError("one card action at most adds to the cart")
    return actions


QUESTION_MARKS = ("?", "\u061f")
"""A question in either script: "?" or the Arabic question mark."""


def asks_a_question(*texts: str | None) -> bool:
    return any(mark in (text or "") for text in texts for mark in QUESTION_MARKS)


def require_a_question(choices: tuple[TextReplyChoice, ...], *texts: str | None) -> None:
    """Answers need a question to answer. Checked wherever choices are written,
    so a model that breaks it is told at once - and gets its one corrective
    attempt - rather than failing later, when the reply is assembled."""
    if choices and not asks_a_question(*texts):
        raise ValueError("reply choices require a question")
