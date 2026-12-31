"""A reply that recommends one product shows its card (CLAUDE.md 10.4)."""

from __future__ import annotations

from typing import Any

from app.agents.loop import _show_recommended
from app.agents.screen import presentation
from app.agents.tools.common import RespondArgs
from app.agents.trace import TurnTrace
from app.agents.work import TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.language import ReplyLanguage
from app.schemas.resolution import (
    ReferenceFailureReason,
    ReferenceUnresolved,
    ResolvedProductReference,
)

from tests.unit.agents.fakes import (
    FakeHydration,
    FakePipeline,
    FakeReferences,
    agent_services,
    real_loop,
    tool_context,
)

LOOP = real_loop()
SOFAS = {"commerce_category": "seating", "commerce_subcategory": "sofa"}


def _services(resolves_to: Any = None) -> Any:
    outcome = resolves_to or ResolvedProductReference(product_id=11)
    return agent_services(
        pipeline=FakePipeline(ids=(10, 11, 12)),
        hydration=FakeHydration(available=(10, 11, 12)),
        references=FakeReferences(outcomes={"PresentedOrdinal": outcome}),
    )


async def _search(work: TurnWork, services: Any) -> None:
    tool = LOOP._registry.get("search_products")
    assert tool is not None
    await LOOP.execute(
        AgentPersona.SARA,
        tool,
        tool.args.model_validate({"search": SOFAS}),
        "c1",
        work,
        tool_context(services),
        TurnTrace(store_id=50, path="typed"),
    )


def _reply(position: int) -> RespondArgs:
    return RespondArgs.model_validate(
        {
            "message": "I'd go with the second sofa.",
            "recommends": {"kind": "presented_ordinal", "position": position},
        }
    )


async def test_a_recommendation_with_no_tool_shows_that_products_card() -> None:
    services = _services()
    earlier = TurnWork.starting(AgentStateV1())
    await _search(earlier, services)
    work = TurnWork.starting(earlier.staged)

    showed = await _show_recommended(
        AgentPersona.NORA,
        _reply(2),
        work,
        tool_context(services),
        TurnTrace(store_id=50, path="typed"),
    )
    # The reply's show becomes "product" - an "unchanged" had nothing to hold back.
    shown = presentation(work, work.staged, (), ReplyLanguage.EN, "product")

    assert showed
    assert shown is not None and shown.product_source == "detail"
    assert [p.name_english for p in shown.products or ()] == ["Sofa 11"]
    assert work.staged.product_interaction.focused_product_id == 11
    # Its buttons act on the list it is a card of.
    assert shown.products is not None and shown.products[0].presented_ordinal == 2
    assert shown.list_revision == work.staged.product_interaction.presented_search_revision
    # The list "the second one" means is still the search's.
    assert work.staged.product_interaction.presented_product_ids == (10, 11, 12)


async def test_a_turn_that_showed_a_list_keeps_it() -> None:
    services = _services()
    work = TurnWork.starting(AgentStateV1())
    await _search(work, services)

    await _show_recommended(
        AgentPersona.SARA,
        _reply(2),
        work,
        tool_context(services),
        TurnTrace(store_id=50, path="typed"),
    )
    shown = presentation(work, work.staged, (), ReplyLanguage.EN)

    assert shown is not None and shown.product_source == "search"


async def test_a_reference_that_names_nothing_shows_no_card() -> None:
    services = _services(ReferenceUnresolved(reason=ReferenceFailureReason.NO_PRESENTED_RESULTS))
    work = TurnWork.starting(AgentStateV1())

    await _show_recommended(
        AgentPersona.NORA,
        _reply(2),
        work,
        tool_context(services),
        TurnTrace(store_id=50, path="typed"),
    )

    assert presentation(work, work.staged, (), ReplyLanguage.EN) is None
