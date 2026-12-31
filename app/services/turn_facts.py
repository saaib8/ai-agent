"""The facts of one turn, for the analytics built from saved chats.

Read off what the turn already recorded - each tool's outcome (`TurnWork`) and
each step's time (`TurnTrace`) - with no model call. What a tool told the agent
is already id-free and verified (`ToolRecord.facts`); it is cleaned once more
here so nothing that names a record or carries an internal envelope can leave,
whatever a tool adds later.

A side product of the turn: a defect here is logged and the reply goes out
without facts, never fails.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import JsonValue

from app.agents.facts import searched_for
from app.agents.trace import TurnTrace, elapsed_ms
from app.agents.work import ToolStatus, TurnWork
from app.core.logging import get_logger
from app.prompts.agents.v2 import VERSION as INSTRUCTIONS_VERSION
from app.schemas.agent_persona import AgentPersona
from app.schemas.turn_facts import (
    MAX_FACT_STEPS,
    MAX_FACT_TOOLS,
    FactSignal,
    FactStep,
    FactTool,
    TurnFacts,
)

logger = get_logger(__name__)

_INTERNAL_KEYS = frozenset({"state", "decision", "grounding", "id", "ids"})
"""Keys never passed on, at any depth: the session, a model's decision, the
grounding envelope, and a bare id."""
_ID_SUFFIXES = ("_id", "_ids")
_STATUS: dict[ToolStatus, Literal["ok", "refused", "invalid"]] = {
    ToolStatus.OK: "ok",
    ToolStatus.REFUSED: "refused",
    ToolStatus.INVALID: "invalid",
}
_COUNTED_KEYS = frozenset({"products"})
"""Lists passed on as how many they held: the products themselves are the
catalog's, and the cards on screen say which they were."""


def turn_facts(
    trace: TurnTrace,
    work: TurnWork | None,
    *,
    path: tuple[AgentPersona, ...] = (),
    tapped: str | None = None,
    fallback: str | None = None,
) -> TurnFacts | None:
    """The turn's facts. `work` is None when the turn ended on the fixed reply
    and nothing it did was kept: then no tools, signals or search are reported,
    only the steps it took and why it ended. None if they cannot be built."""
    try:
        return _built(trace, work, path=path, tapped=tapped, fallback=fallback)
    except Exception:
        # Analytics must never cost the shopper their reply: logged in full,
        # and the turn answers without facts.
        logger.exception("turn_facts_defect")
        return None


def _built(
    trace: TurnTrace,
    work: TurnWork | None,
    *,
    path: tuple[AgentPersona, ...],
    tapped: str | None,
    fallback: str | None,
) -> TurnFacts:
    return TurnFacts(
        release=INSTRUCTIONS_VERSION,
        path=path if work is not None else (),
        tapped=tapped,
        outcome="fallback" if fallback is not None else "answered",
        fallback=fallback,
        ms=max(0, elapsed_ms(trace.started)),
        tools=_tools(work) if work is not None else (),
        steps=tuple(
            FactStep(
                role=e.role,
                kind=e.kind,
                name=e.name,
                ms=max(0, e.ms),
                status=e.status,
                code=e.code,
                input_tokens=e.input_tokens,
                output_tokens=e.output_tokens,
            )
            for e in trace.events[:MAX_FACT_STEPS]
        ),
        signals=_signals(work) if work is not None else (),
        searched=_searched(work) if work is not None else None,
    )


def _tools(work: TurnWork) -> tuple[FactTool, ...]:
    return tuple(
        FactTool(
            agent=r.agent,
            tool=r.tool,
            status=_STATUS[r.status],
            code=r.code,
            acted=r.acted,
            details=cleaned_details(r.facts),
        )
        for r in work.records[:MAX_FACT_TOOLS]
    )


def _signals(work: TurnWork) -> tuple[FactSignal, ...]:
    """The signals this turn noted: in the staged state and not before it.
    Their kind and fixed word only - what they said stays in the chat."""
    before = work.pre_turn.signals
    return tuple(
        FactSignal(kind=s.kind, source=s.source, what=s.what)
        for s in work.staged.signals
        if s not in before
    )


def _searched(work: TurnWork) -> dict[str, JsonValue] | None:
    """What the search asked for, when this turn ran a new one."""
    search = work.staged.active_search
    if search is None or search == work.pre_turn.active_search:
        return None
    return cleaned_details(searched_for(search)) or None


def cleaned_details(facts: Mapping[str, object]) -> dict[str, JsonValue]:
    """A tool's facts with every id, internal envelope and product list taken
    out, at any depth: a key ending `_id` or `_ids`, or named `state`,
    `decision` or `grounding`, is dropped; a `products` list becomes its count."""
    out: dict[str, JsonValue] = {}
    for key, value in facts.items():
        if key in _INTERNAL_KEYS or key.endswith(_ID_SUFFIXES):
            continue
        if key in _COUNTED_KEYS and isinstance(value, Sequence) and not isinstance(value, str):
            out[key] = len(value)
            continue
        out[key] = _cleaned(value)
    return out


def _cleaned(value: object) -> JsonValue:
    if isinstance(value, Mapping):
        return cleaned_details({str(k): v for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return [_cleaned(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    # Tool facts are JSON already; anything else is said as text, never dropped
    # silently and never passed on as an object.
    return str(value)
