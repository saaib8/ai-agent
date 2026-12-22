"""What one chat turn did, for the analytics built from saved chats.

Built by code from the turn's tool record and trace - never by a model - and
returned only when the request asks for it (`ChatRequest.include_facts`). The
backend's gateway asks only behind its own setting and takes the block off
before the reply reaches the shopper's widget, so it never reaches a browser.

What it holds is what the logs already hold, in one place per turn: who worked,
which tools ran and what they reported, each step's time and tokens. Never an
id, never the agents' instructions, never which model answered, never the
shopper's own words beyond what a tool already reported (CLAUDE.md 20.5, 22).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import ObjectionTopic, SignalKind

MAX_FACT_TOOLS = 32
"""Tool calls kept per turn, the first ones - a turn rarely runs half as many."""
MAX_FACT_STEPS = 60
"""Trace steps kept per turn, the first ones."""


class FactTool(BaseModel):
    """One tool call, as the turn recorded it: who ran it, how it ended and the
    facts it reported, with every id and internal record taken out."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    agent: AgentPersona
    tool: str
    status: Literal["ok", "refused", "invalid"]
    code: str | None = None
    """The rule that refused it, when one did."""
    acted: bool = False
    """It changed the session or put something on screen."""
    details: dict[str, JsonValue] = Field(default_factory=dict)


class FactStep(BaseModel):
    """One step of the turn - a model call, a tool, a handoff - and its time."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str
    """The supervisor, or the agent who took the step."""
    kind: Literal["model", "tool", "handoff"]
    name: str
    ms: int = Field(ge=0)
    status: str | None = None
    code: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class FactSignal(BaseModel):
    """A sign of how the shopper felt, noted this turn - its kind and, for a
    product they disliked, a fixed word for what. Never their words."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: SignalKind
    source: Literal["said", "counted"]
    what: ObjectionTopic | None = None


class TurnFacts(BaseModel):
    """One turn, for analytics."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    release: str
    """The agents' instructions version this turn ran on."""
    path: tuple[AgentPersona, ...] = ()
    """Every agent that worked on the turn, in order, ending with the one who
    replied. Empty when the turn ended on the fixed reply."""
    tapped: str | None = None
    """The screen button that started the turn, when one did."""
    outcome: Literal["answered", "fallback"]
    fallback: str | None = None
    """Why the turn ended on the fixed reply, when it did."""
    ms: int = Field(ge=0)
    """The turn's time, from the agents' start to its checked reply."""
    tools: tuple[FactTool, ...] = Field(default=(), max_length=MAX_FACT_TOOLS)
    steps: tuple[FactStep, ...] = Field(default=(), max_length=MAX_FACT_STEPS)
    signals: tuple[FactSignal, ...] = ()
    searched: dict[str, JsonValue] | None = None
    """What the search this turn ran asked the catalog for, when the turn
    changed the search - kind, colours, styles, seats, budget, sizes, words."""
