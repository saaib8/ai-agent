"""Swapping a piece of a designed room (docs/room-swap-plan.md): the options
always shown, a yes applying the product it was asked about, a no showing the
room as it was, and and the options of a room that moved on no longer on screen."""

from __future__ import annotations

import dataclasses
from typing import Any

from app.agents.loop import json_facts
from app.agents.operations.rooms import open_room_options
from app.agents.payloads import OptionsShown, RoomShown
from app.agents.screen import keeps_the_screen, presentation
from app.agents.views import _pending
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.language import ReplyLanguage

from tests.unit.agents.fakes import agent_services
from tests.unit.agents.test_room_engine import CONTEXT, _engine, _ids, _inputs, _piece
from tests.unit.agents.test_tool_rules import _call


async def _held_swap() -> tuple[Any, int, Any]:
    """A room built for 3200, its sofa's one option asked for: over budget, held."""
    engine, _, _ = _engine()
    services = dataclasses.replace(agent_services(), rooms=engine)
    planned = await engine.design(AgentStateV1(), CONTEXT, _inputs("3200"))
    sofa = _piece(planned.facts, "sofa")
    options = await engine.piece_options(planned.state, CONTEXT, sofa)
    held = await _call(
        "swap_room_piece", {"piece": sofa, "option": 1}, options.state, services=services
    )
    assert held.state.swap_budget_offer is not None, "the swap is held for their yes"
    return services, sofa, held.state


def _with_list(state: AgentStateV1, *ids: int) -> AgentStateV1:
    shown = state.product_interaction.model_copy(update={"presented_product_ids": ids})
    return state.model_copy(update={"product_interaction": shown})


def _recorded(state: AgentStateV1, tool: str, outcome: Any) -> TurnWork:
    work = TurnWork.starting(state)
    work.record(
        ToolRecord(
            agent=AgentPersona.NORA,
            tool=tool,
            status=outcome.status,
            facts=json_facts(dict(outcome.facts or {})),
            payload=outcome.payload,
        ),
        outcome.state,
    )
    return work


# ── yes, no, and the options on screen ──────────────────────────────────────


async def test_a_yes_applies_the_held_product_after_the_list_changed() -> None:
    services, _, held = await _held_swap()
    # Cheaper options were shown beside the question: the sofa asked about is
    # no longer on the list on screen.
    moved_on = _with_list(held, 11, 20)

    accepted = await _call("accept_over_budget", {}, moved_on, services=services)

    assert accepted.status is ToolStatus.OK
    assert _ids(accepted.state) == [1, 11, 20]
    assert accepted.state.swap_budget_offer is None


async def test_a_no_shows_the_room_as_it_was() -> None:
    services, _, held = await _held_swap()

    declined = await _call("decline_over_budget", {}, held, services=services)

    assert declined.status is ToolStatus.OK
    assert isinstance(declined.payload, RoomShown)
    assert _ids(declined.state) == [2, 11, 20]
    assert declined.state.swap_budget_offer is None
    assert declined.state.room_swap is None, "that piece's options are done with"


async def test_a_room_shown_after_a_no_carries_its_chips() -> None:
    services, _, held = await _held_swap()
    declined = await _call("decline_over_budget", {}, held, services=services)
    work = _recorded(held, "decline_over_budget", declined)

    screen = presentation(work, work.staged, (), ReplyLanguage.EN)

    assert screen is not None and screen.room is not None
    assert [c.label for c in screen.choices] == [
        "Swap a product",
        "Add finishing pieces",
        "Add the room to my cart",
    ]


async def test_room_options_are_shown_even_when_the_reply_keeps_the_screen() -> None:
    engine, _, _ = _engine()
    planned = await engine.design(AgentStateV1(), CONTEXT, _inputs("3200"))
    found = await engine.piece_options(planned.state, CONTEXT, _piece(planned.facts, "sofa"))
    work = TurnWork.starting(planned.state)
    work.record(
        ToolRecord(
            agent=AgentPersona.NORA,
            tool="room_piece_options",
            status=ToolStatus.OK,
            payload=OptionsShown(products=found.products),
        ),
        found.state,
    )

    assert not keeps_the_screen("unchanged", work)
    screen = presentation(work, work.staged, (), ReplyLanguage.EN, show="unchanged")
    assert screen is not None and screen.product_source == "room_options"


async def test_options_of_a_room_that_moved_on_are_not_on_screen_in_the_brief() -> None:
    engine, _, _ = _engine()
    planned = await engine.design(AgentStateV1(), CONTEXT, _inputs("3200"))
    found = await engine.piece_options(planned.state, CONTEXT, _piece(planned.facts, "sofa"))
    room = found.state.room_project
    assert room is not None and open_room_options(found.state) is not None
    moved = found.state.model_copy(
        update={
            "room_project": room.model_copy(update={"bundle_revision": room.bundle_revision + 1})
        }
    )

    pending = _pending(moved, {}, None)

    assert pending is None or pending.options_on_screen_for_room_piece is None
