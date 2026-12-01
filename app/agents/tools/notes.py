"""What a shopper tells us about their home and life (docs/same-store-memory-plan.md,
Part B).

A fixed list of fields cannot hold everything a shopper expects us to remember:
"two cats that scratch", "rented, no drilling", "my mother finds low seats
hard". Notes keep it in a few of their own words, under one of five topics,
with their first name when they give it. Every agent reads them in the brief
(`about_them`) and lets them guide what it chooses and says; nothing in code
reads them, and they filter nothing. Kept for their next chat in this store
like their taste.
"""

from __future__ import annotations

import re
from typing import Any, get_args

from pydantic import BaseModel, ConfigDict, Field

from app.agents.context import ToolContext
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.taste import EVERY_AGENT
from app.agents.work import ToolStatus, TurnWork
from app.schemas.agent_state import (
    MAX_FIRST_NAME_CHARS,
    MAX_NOTE_CHARS,
    NoteTopic,
    ShopperNote,
)
from app.services.agent_state import remember_about_them

MAX_NOTES_AT_ONCE = 3

ABOUT_THEIR_HOME: frozenset[str] = frozenset({"household", "home", "practical"})
"""The topics of a message about their home rather than the product: noted,
their words then rank no search that turn ("I have two cats - show me lamps")."""


_NOT_A_NAME = re.compile(r"[0-9@:/\\<>{}\[\]]")


class NoteArg(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: NoteTopic = Field(
        description=(
            "household: who lives there (kids, pets, an elderly parent); home: the "
            "home itself (rented, no drilling, a small lift); practical: needs "
            "(no assembly, higher seats); likes: likes beyond colour and style; "
            "delivery: the city they want delivery to."
        )
    )
    words: str = Field(
        min_length=1,
        max_length=MAX_NOTE_CHARS,
        description="A few of their own words, no figures ('two cats that scratch').",
    )


class NoteAboutThemArgs(ToolArgs):
    add: list[NoteArg] = Field(default_factory=list, max_length=MAX_NOTES_AT_ONCE)
    forget: list[int] = Field(
        default_factory=list,
        max_length=10,
        description="Notes to forget, by their place in about_them.notes (1 = the first).",
    )
    first_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_FIRST_NAME_CHARS,
        description="Their first name, only as they gave it.",
    )
    forget_first_name: bool = False


def note_about_them_tool() -> ZoryTool[Any]:
    async def note(args: Any, context: ToolContext, work: TurnWork) -> ToolOutcome:
        # A figure in a note would be a number no fact backs when an agent
        # repeats it, so notes are words: "two cats", "third floor".
        with_figures = [n.words for n in args.add if any(ch.isdigit() for ch in n.words)]
        if with_figures:
            return ToolOutcome(
                status=ToolStatus.INVALID,
                code="say_it_in_words",
                facts={"rule": "notes are words, no figures: 'two cats', 'third floor'"},
            )
        name = (args.first_name or "").strip() or None
        if name is not None and (_NOT_A_NAME.search(name) or len(name.split()) > 2):
            return ToolOutcome(
                status=ToolStatus.INVALID,
                code="not_a_first_name",
                facts={"rule": "their first name only, as they gave it"},
            )
        state = remember_about_them(
            work.staged,
            add=tuple(ShopperNote(topic=n.topic, words=n.words.strip()) for n in args.add),
            forget=tuple(args.forget),
            first_name=name,
            forget_first_name=args.forget_first_name,
        )
        said = state.customer_preferences
        return ToolOutcome(
            facts={
                "added": [n.topic for n in args.add],
                "notes": [{"topic": n.topic, "note": n.words} for n in said.notes],
                **({"first_name": said.first_name} if said.first_name else {}),
            },
            state=state,
        )

    return ZoryTool(
        name="note_about_them",
        description=(
            "Keep what they tell us about their home and life that matters for furnishing "
            "it, in a few of their own words: who lives there, the home, practical needs, "
            "likes beyond colour and style, the city for delivery - and their first name "
            "when they give it. Only what they said, about their home and shopping. It "
            "guides what you choose and say, filters nothing, and is kept for their next "
            "chat in this store. Topics: " + ", ".join(get_args(NoteTopic)) + "."
        ),
        beside_reply=True,
        said_first=True,
        args=NoteAboutThemArgs,
        owners=EVERY_AGENT,
        handler=note,
    )
