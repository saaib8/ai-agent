"""Show similar options and Show different options under a chat search
(docs/follow-up-questions-plan.md)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from app.agents.screen import presentation
from app.agents.screen_actions import DIFFERENT_OPTIONS, tap_of
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.chat import ChatRequest
from app.schemas.language import ReplyLanguage
from app.schemas.search_action import DifferentOptionsAction, MoreOptionsAction
from app.services.card_labels import card_labels

from tests.unit.agents.fakes import (
    FakeHydration,
    FakePipeline,
    agent_services,
    real_loop,
    tool_context,
)

SOFAS = {"commerce_category": "seating", "commerce_subcategory": "sofa"}
NINE = tuple(range(10, 19))


async def _run(name: str, args: dict[str, Any], state: AgentStateV1 | None = None) -> Any:
    tool = real_loop()._registry.get(name)
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state or AgentStateV1())
    work.working = AgentPersona.SARA
    services = agent_services(
        pipeline=FakePipeline(ids=NINE), hydration=FakeHydration(available=NINE), in_threes=(9, 3)
    )
    return await tool.handler(tool.args.model_validate(args), tool_context(services), work)


def _screen(outcome: Any) -> Any:
    work = TurnWork.starting(outcome.state)
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA,
            tool="search_products",
            status=ToolStatus.OK,
            payload=outcome.payload,
        )
    )
    return presentation(work, outcome.state, (), ReplyLanguage.EN)


async def test_a_chat_search_offers_different_options_once_all_show() -> None:
    outcome = await _run("search_products", {"search": SOFAS})

    screen = _screen(outcome)

    assert screen is not None and screen.different_options
    # Everything it found is on screen: nothing similar is left to page to.
    assert not screen.similar_options


async def test_similar_options_only_when_more_match() -> None:
    outcome = await _run("search_products", {"search": SOFAS})
    grounding = outcome.payload.grounding.model_copy(update={"eligible_count": 20})
    payload = outcome.payload.model_copy(update={"grounding": grounding})

    screen = _screen(replace(outcome, payload=payload))

    assert screen is not None and screen.similar_options and screen.different_options


def test_show_different_options_is_saras_fixed_command() -> None:
    request = ChatRequest(
        session_id="s",
        store_id=1,
        message="Show different options",
        search_action=DifferentOptionsAction(),
    )

    tap = tap_of(request)

    assert tap is not None and tap.runs == "what_could_change"
    assert tap.event.button == DIFFERENT_OPTIONS
    owners = real_loop()._registry.get("what_could_change").owners  # type: ignore[union-attr]
    assert owners == frozenset({AgentPersona.SARA})


def test_show_similar_options_is_the_next_page() -> None:
    request = ChatRequest(
        session_id="s",
        store_id=1,
        message="Show similar options",
        search_action=MoreOptionsAction(),
    )

    tap = tap_of(request)

    assert tap is not None and tap.event.button == "more_results" and tap.runs is None


async def test_what_could_change_reads_the_list_on_screen() -> None:
    searched = await _run("search_products", {"search": SOFAS})

    outcome = await _run("what_could_change", {}, searched.state)

    assert outcome.status is ToolStatus.OK
    assert outcome.facts["on_this_list"] == {
        "colours": ["Beige"],
        "styles": ["Modern"],
        "kinds": ["sofa"],
    }
    assert outcome.facts["cheapest_on_this_list"] == {"amount": "1000", "currency": "SAR"}


async def test_what_could_change_needs_a_list() -> None:
    outcome = await _run("what_could_change", {})

    assert outcome.status is ToolStatus.REFUSED and outcome.code == "no_search_on_screen"


def test_the_two_buttons_are_worded_in_both_languages() -> None:
    english, arabic = card_labels(ReplyLanguage.EN), card_labels(ReplyLanguage.AR)

    assert (english.show_similar, english.show_different) == (
        "Show similar options",
        "Show different options",
    )
    assert arabic.show_similar and arabic.show_different
