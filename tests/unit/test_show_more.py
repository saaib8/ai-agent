"""A product search in the chat finds 9 and shows 3 first, Show more revealing
the rest (docs/show-more-plan.md). Every other list shows all it finds."""

from __future__ import annotations

from typing import Any

import pytest
from app.agents.screen import presentation
from app.agents.views import session_brief
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.core.config import Settings
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.language import ReplyLanguage

from tests.unit.agents.fakes import FakePipeline, agent_services, real_loop, tool_context

SOFAS = {"commerce_category": "seating", "commerce_subcategory": "sofa"}
NINE = tuple(range(10, 22))


async def _run(
    name: str,
    args: dict[str, Any],
    pipeline: FakePipeline,
    state: AgentStateV1 | None = None,
    agent: AgentPersona = AgentPersona.SARA,
) -> tuple[Any, TurnWork]:
    tool = real_loop()._registry.get(name)
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state or AgentStateV1())
    work.working = agent
    outcome = await tool.handler(
        tool.args.model_validate(args),
        tool_context(agent_services(pipeline=pipeline, in_threes=(9, 3))),
        work,
    )
    return outcome, work


async def test_a_chat_search_finds_nine_and_shows_three_first() -> None:
    pipeline = FakePipeline(ids=NINE)

    outcome, _ = await _run("search_products", {"search": SOFAS}, pipeline)

    assert pipeline.limits == [9]
    assert len(outcome.payload.grounding.products) == 9
    assert outcome.payload.shown_first == 3
    assert outcome.facts["shown_first"] == 3
    assert outcome.state.active_search.in_threes


async def test_fewer_found_show_as_they_are() -> None:
    outcome, _ = await _run(
        "search_products", {"search": SOFAS}, FakePipeline(ids=(10, 11, 12, 13))
    )

    assert len(outcome.payload.grounding.products) == 4
    assert outcome.facts["shown_first"] == 3


async def test_three_or_fewer_need_no_show_more() -> None:
    outcome, _ = await _run("search_products", {"search": SOFAS}, FakePipeline(ids=(10, 11)))

    assert "shown_first" not in outcome.facts


async def test_the_next_page_is_shown_three_at_a_time_too() -> None:
    first, _ = await _run("search_products", {"search": SOFAS}, FakePipeline(ids=NINE))
    pipeline = FakePipeline(ids=NINE)

    page, _ = await _run("more_results", {}, pipeline, first.state)

    assert pipeline.limits == [9]
    assert page.payload.shown_first == 3
    excluded = pipeline.calls[-1].request.exclude_product_ids
    assert set(NINE[:9]) <= set(excluded)


async def test_another_agents_search_shows_all_it_finds() -> None:
    pipeline = FakePipeline(ids=NINE)

    outcome, _ = await _run(
        "search_products", {"search": SOFAS}, pipeline, agent=AgentPersona.SALMAN
    )

    assert pipeline.limits == [None]
    assert outcome.payload.shown_first is None
    assert "shown_first" not in outcome.facts


async def test_the_screen_carries_shown_first() -> None:
    outcome, work = await _run("search_products", {"search": SOFAS}, FakePipeline(ids=NINE))
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA,
            tool="search_products",
            status=ToolStatus.OK,
            payload=outcome.payload,
        )
    )

    screen = presentation(work, outcome.state, (), ReplyLanguage.EN)

    assert screen is not None and screen.shown_first == 3


def test_a_search_cannot_show_more_first_than_it_finds() -> None:
    with pytest.raises(ValueError, match="search_shown_first"):
        Settings(customer_agent={"search_fetch": 2, "search_shown_first": 3})  # type: ignore[arg-type]


async def _shown_first_on_a_later_turn(state: AgentStateV1) -> int | None:
    services = agent_services(pipeline=FakePipeline(ids=NINE), in_threes=(9, 3))
    brief = await session_brief(services, state, tool_context(services))
    return brief.cards_shown_first


async def test_later_turns_know_only_three_show_first() -> None:
    outcome, _ = await _run("search_products", {"search": SOFAS}, FakePipeline(ids=NINE))

    assert await _shown_first_on_a_later_turn(outcome.state) == 3


async def test_a_short_list_needs_no_note() -> None:
    outcome, _ = await _run("search_products", {"search": SOFAS}, FakePipeline(ids=(10, 11)))

    assert await _shown_first_on_a_later_turn(outcome.state) is None


async def test_a_list_that_shows_all_replaces_the_note() -> None:
    sara, _ = await _run("search_products", {"search": SOFAS}, FakePipeline(ids=NINE))
    salman, _ = await _run(
        "search_products",
        {"search": {"commerce_category": "seating", "commerce_subcategory": "chair"}},
        FakePipeline(ids=NINE),
        sara.state,
        agent=AgentPersona.SALMAN,
    )

    assert await _shown_first_on_a_later_turn(salman.state) is None
