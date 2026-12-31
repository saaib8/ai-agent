"""Chips on the cards (the behaviour simulator's, 2026-12-29): under a list of
products, or a fit just measured, the replying agent offers next steps on a
card - compare, details, fit, add to cart, the cart - in place of a question
and its answers."""

from __future__ import annotations

import json
from typing import Any

import pytest
from app.agents.figures import render_reply
from app.agents.loop import AgentLoop, Responded, TurnBudget, _has_products_to_act_on
from app.agents.screen import presentation
from app.agents.tools.common import HAND_BACK, RESPOND, RespondArgs
from app.agents.tools.registry import ToolRegistry
from app.agents.trace import TurnTrace
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.language import ReplyLanguage
from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from tests.unit.agents.fake_chat_model import ScriptedChatModel, call, step
from tests.unit.agents.fakes import (
    FakeHydration,
    FakePipeline,
    agent_services,
    real_loop,
    tool_context,
)

SOFAS = {"commerce_category": "seating", "commerce_subcategory": "sofa"}
ACTIONS = [
    {"label": "Compare 1st and 2nd", "value": "Compare the 1st and 2nd ones"},
    {"label": "View 2nd details", "value": "Tell me more about the 2nd one"},
    {"label": "Check if 2nd fits", "value": "Will the 2nd one fit in my room?"},
    {"label": "Add 2nd to cart", "value": "Add the 2nd one to my cart"},
]


def _services() -> Any:
    return agent_services(
        pipeline=FakePipeline(ids=(10, 11, 12)),
        hydration=FakeHydration(available=(10, 11, 12)),
    )


async def _run(loop: AgentLoop, model: ScriptedChatModel, work: TurnWork, services: Any) -> Any:
    return await loop.run(
        AgentPersona.SARA,
        model,
        [HumanMessage("I'm looking for a sofa")],
        work,
        tool_context(services),
        TurnBudget(max_model_calls=6),
        TurnTrace(store_id=50, path="typed"),
    )


def test_card_actions_stand_without_a_question() -> None:
    reply = RespondArgs.model_validate(
        {"message": "The second is a good place to start.", "card_actions": ACTIONS}
    )

    assert [a.label for a in reply.card_actions] == [a["label"] for a in ACTIONS]


@pytest.mark.parametrize(
    "beside",
    [
        {"follow_up_question": "Which room is it for?"},
        {
            "follow_up_question": "Which room is it for?",
            "choices": [{"label": "Living room", "value": "The living room"}],
        },
    ],
)
def test_card_actions_never_stand_beside_a_question(beside: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RespondArgs.model_validate(
            {"message": "The second is a good place to start.", "card_actions": ACTIONS, **beside}
        )


def test_the_same_chip_twice_is_not_two_actions() -> None:
    with pytest.raises(ValidationError):
        RespondArgs.model_validate(
            {"message": "Here they are.", "card_actions": [ACTIONS[0], ACTIONS[0]]}
        )


def test_written_figures_keep_the_card_actions() -> None:
    reply = RespondArgs.model_validate({"message": "Here they are.", "card_actions": ACTIONS})

    written, broken = render_reply(reply, {})

    assert broken == ()
    assert written.card_actions == reply.card_actions


async def test_card_actions_beside_a_search_are_drawn_under_its_cards() -> None:
    services = _services()
    work = TurnWork.starting(AgentStateV1())
    model = ScriptedChatModel(
        script=[
            step(call("search_products", "a", search=SOFAS)),
            step(
                call(
                    "respond",
                    "b",
                    message="The second is a good place to start.",
                    card_actions=ACTIONS,
                )
            ),
        ]
    )

    ended = await _run(real_loop(), model, work, services)

    assert isinstance(ended, Responded)
    assert _has_products_to_act_on(work)
    shown = presentation(work, work.staged, ended.reply.card_actions, ReplyLanguage.EN)
    assert shown is not None and shown.product_source == "search"
    assert [c.label for c in shown.choices] == [a["label"] for a in ACTIONS]
    assert [c.value for c in shown.choices] == [a["value"] for a in ACTIONS]


async def test_card_actions_with_no_list_this_turn_are_sent_back_once() -> None:
    loop = AgentLoop(ToolRegistry([RESPOND, HAND_BACK]), max_tool_calls=6)
    work = TurnWork.starting(AgentStateV1())
    model = ScriptedChatModel(
        script=[
            step(call("respond", "a", message="Happy to help.", card_actions=ACTIONS[1:2])),
            step(call("respond", "b", message="Happy to help. Which room is it for?")),
        ]
    )

    ended = await _run(loop, model, work, _services())

    told = json.loads(str(model.seen[1][-1].content))
    assert told["status"] == "invalid" and told["code"] == "card_actions_need_products"
    assert isinstance(ended, Responded) and ended.reply.card_actions == ()
    assert not _has_products_to_act_on(work)


async def test_a_fit_just_measured_closes_on_what_to_do_with_it() -> None:
    loop = AgentLoop(ToolRegistry([RESPOND, HAND_BACK]), max_tool_calls=6)
    work = TurnWork.starting(AgentStateV1())
    work.record(ToolRecord(agent=AgentPersona.NORA, tool="measure_fit", status=ToolStatus.OK))
    add = {"label": "Add 2nd to cart", "value": "Add the 2nd one to my cart"}
    model = ScriptedChatModel(
        script=[step(call("respond", "a", message="It fits your living room.", card_actions=[add]))]
    )

    ended = await _run(loop, model, work, _services())

    assert _has_products_to_act_on(work)
    assert isinstance(ended, Responded)
    assert [a.label for a in ended.reply.card_actions] == ["Add 2nd to cart"]


def test_one_products_details_close_on_what_to_do_with_it() -> None:
    from app.agents.payloads import ProductShown
    from app.agents.tools.shopping import single_card

    from tests.unit.agents.fakes import _product

    work = TurnWork.starting(AgentStateV1())
    assert not _has_products_to_act_on(work)
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA,
            tool="product_details",
            status=ToolStatus.OK,
            payload=ProductShown(product=single_card(_product(11), work.staged)),
        )
    )

    assert _has_products_to_act_on(work)


def test_a_comparison_closes_on_what_to_do_with_its_products() -> None:
    """Beside a comparison the chips act on its columns - "Add 1st to cart",
    "Check if 1st fits" - in place of a question (2026-12-29)."""
    from app.agents.payloads import ComparisonShown

    work = TurnWork.starting(AgentStateV1())
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA,
            tool="compare_products",
            status=ToolStatus.OK,
            payload=ComparisonShown.model_construct(comparison=None),
        )
    )

    assert _has_products_to_act_on(work)
