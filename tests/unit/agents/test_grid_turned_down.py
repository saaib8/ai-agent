"""A grid of kinds turned down (known issue 46): asked again beside the same
piece, Nora's plan and Salman's grid leave out every kind already offered, so
"I don't like these" brings other kinds that go with it."""

from __future__ import annotations

from app.agents.views import _grid_of_kinds
from app.agents.work import ToolStatus
from app.schemas.agent_state import CrossSellKindPlan

from tests.unit.agents.fakes import FakeHydration
from tests.unit.agents.test_tool_rules import (
    _GRID_STOCK,
    OFF_SCREEN,
    _call,
    _PerKindPipeline,
    _plan_services,
    _planned,
)

WHICH = {"which": {"kind": "picked_ordinal", "position": 1}}


async def _first_grid() -> tuple[object, list[str]]:
    services = _plan_services(_PerKindPipeline(_GRID_STOCK))
    state = _planned(CrossSellKindPlan(kind="art-canvas"), CrossSellKindPlan(kind="center-table"))
    listed = await _call("what_goes_with", WHICH, state, services=services)
    assert listed.state is not None
    return listed.state, [item["kind"] for item in listed.facts["suggestions"]]


async def test_a_grid_asked_for_again_beside_its_piece_shows_other_kinds() -> None:
    state, first = await _first_grid()

    again = await _call(
        "what_goes_with", WHICH, state, services=_plan_services(_PerKindPipeline(_GRID_STOCK))
    )

    shown = [item["kind"] for item in again.facts["suggestions"]]
    assert shown, "other stocked kinds that go with the piece are shown"
    assert not set(shown) & set(first), "no kind the turned-down grid offered comes back"
    assert again.facts["left_out_already_shown"] == first
    search = again.state.active_search
    assert search.kinds_for == OFF_SCREEN and search.kinds_passed_over == tuple(first)


async def test_noras_new_plan_leaves_out_the_kinds_already_shown() -> None:
    state, first = await _first_grid()
    services = _plan_services(_PerKindPipeline(_GRID_STOCK))

    refused = await _call(
        "cross_sell_advice",
        {**WHICH, "kinds": [{"kind": first[0]}], "why": "they sit with the sofa"},
        state,
        services=services,
    )
    planned = await _call(
        "cross_sell_advice",
        {**WHICH, "kinds": [{"kind": first[0]}, {"kind": "floor-lamp"}], "why": "warm light"},
        state,
        services=services,
    )

    assert refused.status is ToolStatus.REFUSED and refused.code == "kinds_already_shown"
    assert [plan.kind for plan in planned.state.cross_sell_plan.kinds] == ["floor-lamp"]


async def test_the_brief_says_the_cards_are_a_grid_of_kinds_beside_the_piece() -> None:
    state, first = await _first_grid()
    hydration = FakeHydration(available=(OFF_SCREEN,))
    anchor = {p.product_id: p for p in await hydration.hydrate_ids((OFF_SCREEN,), None)}

    grid = _grid_of_kinds(state, anchor)

    assert grid is not None and grid.kinds_shown == tuple(first)
    assert grid.beside_in_cart == 1


async def test_show_more_beside_a_grid_of_kinds_is_more_kinds_not_a_page() -> None:
    state, _ = await _first_grid()

    more = await _call(
        "more_results", {}, state, services=_plan_services(_PerKindPipeline(_GRID_STOCK))
    )

    assert more.status is ToolStatus.REFUSED and more.code == "grid_of_kinds_on_screen"
    assert "nora" in more.facts["more_kinds"]
