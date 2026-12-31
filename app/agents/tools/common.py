"""The two calls that end an agent's hop, shared by every agent."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.agents.tools.base import ToolArgs, ToolKind, ZoryTool
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_turn import MAX_RESPONSE_CHARS
from app.schemas.product_reference import ProductReferenceSelector
from app.schemas.text_choice import (
    CardAction,
    TextReplyChoice,
    require_a_question,
    validate_card_actions,
)

EVERY_AGENT = frozenset(AgentPersona)


class RespondArgs(ToolArgs):
    """The reply the customer reads, written by the agent that did the work."""

    message: str = Field(min_length=1, max_length=MAX_RESPONSE_CHARS)
    follow_up_question: str | None = Field(
        default=None,
        max_length=300,
        description=(
            "The reply's question, shown to the customer apart, under the message: write it "
            "here and leave it out of the message - never both, and never reworded twice."
        ),
    )
    choices: tuple[TextReplyChoice, ...] = Field(
        default=(),
        max_length=6,
        description=(
            "Answers to the reply's question the customer can tap - each one an answer in "
            "itself, never a promise to answer ('I'll enter my budget'): a question whose "
            "answer is a figure they type has no choices, unless a tool gives the figures "
            "to offer (budgets_to_offer)."
        ),
    )
    """Short answers to the reply's question the customer can tap. Only with a
    question - the follow-up, or one the message asks."""

    card_actions: tuple[CardAction, ...] = Field(
        default=(),
        max_length=5,
        description=(
            "Only on a reply that shows a list of products this turn, one product's details, a "
            "comparison, or answers whether one fits after measure_fit, in place of a question "
            "and its choices. After a comparison: the add for the one your words lean to first "
            "('Add 2nd to cart', 'Add 1st to cart', 'Check if 2nd fits'), numbered by the "
            "comparison's columns, never the list's. "
            "After details: 'Add 2nd to cart', 'Check if 2nd fits', 'Compare 1st and 2nd', 'Go "
            "to my cart'. Beside a list: next "
            "steps on the card your words start them with (recommending the 3rd, the chips say "
            "3rd) - 'Add 2nd to cart', 'Compare 1st and 2nd', 'View 2nd details', "
            "'Check if 2nd fits' (always with a listed size), 'Go to my "
            "cart', in that order and those words, naming only cards showing first, never one "
            "behind Show more. The add for the product your words recommend comes first, with "
            "adds_to_cart true. After a "
            "fit, under its card: 'Add this to cart', 'Visualize it in my room', 'Show similar "
            "products' when it fits or the fit check was skipped, '<kind> that fit my room' when "
            "it does not. Labels and "
            "values name cards by their place on the list, never by name, in the reply's "
            "language ('Compare the 1st and 2nd ones')."
        ),
    )
    """Action chips under a product list or a fit answer (the behaviour
    simulator's, 2026-12-29): no question to answer, so never beside
    `choices`."""

    _distinct_actions = field_validator("card_actions")(validate_card_actions)

    language: Literal["en", "ar"] | None = Field(
        default=None,
        description=(
            "The language your reply is written in - the customer's own. Their cards and "
            "buttons follow it."
        ),
    )
    show: (
        Literal[
            "list",
            "product",
            "comparison",
            "room",
            "seating",
            "cart",
            "liked",
            "order",
            "unchanged",
        ]
        | None
    ) = Field(
        default=None,
        description=(
            "What the customer's screen shows beside your reply, from what your tools "
            "produced this turn. Omit for the last thing a tool showed - except a room "
            "design_room built, which is shown only with 'room', once you have checked it. "
            "'unchanged' keeps the screen as it was - when no result this turn is right to "
            "show."
        ),
    )

    recommends: ProductReferenceSelector | None = Field(
        default=None,
        description=(
            "Set it whenever your reply recommends or singles out one product - 'I'd go "
            "with the third sofa', 'the second fits your room best' - and no tool you ran "
            "this turn showed anything: that product's card is shown beside your reply, "
            "with its buttons. A card on screen is presented_ordinal. Leave it out when "
            "you single out no product."
        ),
    )

    @model_validator(mode="after")
    def _choices_answer_a_question(self) -> RespondArgs:
        # Told at once, as broken arguments, so the agent corrects its reply -
        # never chips dropped later without a word.
        require_a_question(self.choices, self.message, self.follow_up_question)
        if self.card_actions and (self.choices or self.follow_up_question):
            raise ValueError(
                "card_actions stand in place of a question and its choices, never beside them"
            )
        return self


class HandBackReason(StrEnum):
    """Why an agent returns the turn: a typed reason, never a free-form note
    to another agent (CLAUDE.md 3.5)."""

    DONE = "done"
    NEEDS_SHOPPING = "needs_shopping"
    NEEDS_DESIGN = "needs_design"
    NEEDS_SALES = "needs_sales"
    NEEDS_SUPPORT = "needs_support"
    OUT_OF_SCOPE = "out_of_scope"


class HandBackArgs(ToolArgs):
    reason: HandBackReason
    to: AgentPersona | None = Field(
        default=None,
        description=(
            "The colleague who should take it next, when you know - the turn goes "
            "straight to them, with what you did. Leave it empty for the supervisor "
            "to decide."
        ),
    )


RESPOND = ZoryTool(
    name="respond",
    description=(
        "Send your reply to the customer and end your part of this turn. Call it "
        "once, after the tools you needed. State only facts the tools returned."
    ),
    args=RespondArgs,
    owners=EVERY_AGENT,
    kind=ToolKind.RESPOND,
)

HAND_BACK = ZoryTool(
    name="hand_back",
    description=(
        "Pass the turn on without replying, when part of what the customer asked "
        "belongs to another agent. Say which kind of help is still needed, and "
        "name the colleague in `to` when you know who it is."
    ),
    args=HandBackArgs,
    owners=EVERY_AGENT,
    kind=ToolKind.HAND_BACK,
)
