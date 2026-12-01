"""How the shopper feels in this chat, as they say it (docs/same-store-memory-plan.md,
Part C).

"That's a bit pricey", "the fabric looks cheap", "hmm, not sure", "I need it by
Friday", "can someone call me?" - each is noted as one signal, which every
agent reacts to for the rest of this chat and which is kept with the shopper's
memory as an event for phase 2's analytics. None carries into another chat.
What they do - turning product after product down - is counted by code
(`app/services/chat_signals.py`), never here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import Field

from app.agents.context import ToolContext
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.shopping import resolve_product
from app.agents.tools.taste import EVERY_AGENT
from app.agents.work import ToolStatus, TurnWork
from app.schemas.agent_state import MAX_SIGNAL_WORDS, ChatSignal, ObjectionTopic
from app.schemas.product_reference import ProductReferenceSelector
from app.services.agent_state import note_signal

SaidKind = Literal[
    "price_too_high",
    "product_objection",
    "unsure_of_style",
    "size_worry",
    "hesitating",
    "in_a_hurry",
    "wants_a_person",
]


class NoteSignalArgs(ToolArgs):
    kind: SaidKind = Field(
        description=(
            "price_too_high: a price or prices feel too high; product_objection: they "
            "dislike something about a product (its look, fabric, size, quality); "
            "unsure_of_style: they don't know what look they want; size_worry: whether "
            "it will fit; hesitating: unsure whether to go ahead; in_a_hurry: they need "
            "it soon; wants_a_person: they want to speak to someone at the store."
        )
    )
    which: ProductReferenceSelector | None = Field(
        default=None, description="The product it is about, when it is about one."
    )
    what: ObjectionTopic | None = Field(
        default=None,
        description="For product_objection: what they dislike about it.",
    )
    about: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SIGNAL_WORDS,
        description="What about it, or by when, in a few of their words ('the fabric', "
        "'by Friday').",
    )


def note_signal_tool() -> ZoryTool[Any]:
    async def note(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        product: int | None = None
        if args.which is not None:
            resolved = await resolve_product(context.services, args.which, work, context)
            if isinstance(resolved, ToolOutcome):
                return resolved
            product = resolved
        about = (args.about or "").strip() or None
        if about is not None and any(ch.isdigit() for ch in about):
            # Repeated by an agent, a figure here would be one no fact backs.
            return ToolOutcome(
                status=ToolStatus.INVALID,
                code="say_it_in_words",
                facts={"rule": "in words, no figures: 'by Friday', 'the fabric'"},
            )
        state = note_signal(
            work.staged,
            ChatSignal(
                kind=args.kind,
                product_id=product,
                what=args.what if args.kind == "product_objection" else None,
                about=about,
                at=datetime.now(UTC),
            ),
        )
        return ToolOutcome(
            # What they said only: going in circles is counted for phase 2,
            # never told to an agent.
            facts={
                "noted": args.kind,
                "this_chat": [s.kind for s in state.signals if s.source == "said"],
            },
            state=state,
        )

    return ZoryTool(
        name="note_signal",
        description=(
            "Note how they feel, when they show it: a price that feels too high, something "
            "they dislike about a product, not knowing their style, a worry it won't fit, "
            "hesitating, being in a hurry, wanting a person. Every agent reacts to it for "
            "the rest of this chat; it is kept for the store's analytics. Only what they "
            "said - never a guess from tone."
        ),
        beside_reply=True,
        # What they said is recorded first: a forget in the same message runs
        # after it, and takes it too.
        said_first=True,
        args=NoteSignalArgs,
        owners=EVERY_AGENT,
        handler=note,
    )
