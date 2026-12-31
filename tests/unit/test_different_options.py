"""Asking for something different from the cards on screen, and the taps of
the old Show similar / Show different options buttons, which older screens may
still send (docs/follow-up-questions-plan.md)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from app.agents.payloads import SearchShown
from app.agents.screen import presentation
from app.agents.screen_actions import DIFFERENT_OPTIONS, tap_of
from app.agents.work import ToolStatus, TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.catalog_overview import CatalogOverview, SubcategoryShelf
from app.schemas.chat import ChatRequest
from app.schemas.language import ReplyLanguage
from app.schemas.search_action import DifferentOptionsAction, MoreOptionsAction
from app.schemas.text_choice import TextReplyChoice
from app.services.card_labels import card_labels
from app.taxonomy.seating import load_seating_semantics

from tests.unit.agents.fakes import (
    CONTEXT,
    TAXONOMY,
    FakeHydration,
    FakePipeline,
    _product,
    agent_services,
    real_loop,
    tool_context,
)

SOFAS = {"commerce_category": "seating", "commerce_subcategory": "sofa"}
NINE = tuple(range(10, 19))


def _shelf(kind: str) -> SubcategoryShelf:
    return SubcategoryShelf(
        commerce_category="seating",
        commerce_subcategory=kind,
        active_count=10,
        price_minimum=Decimal(1000),
        price_maximum=Decimal(5000),
    )


class _Shelves:
    """The store's shelf: sofas and, unless left out, corner sofas."""

    def __init__(self, *kinds: str) -> None:
        self.kinds = kinds

    async def overview(self, context: Any) -> CatalogOverview:
        return CatalogOverview(
            store_id=CONTEXT.store_id,
            currency="SAR",
            shelves=tuple(_shelf(k) for k in self.kinds),
        )


async def _run(
    name: str,
    args: dict[str, Any],
    state: AgentStateV1 | None = None,
    shelves: tuple[str, ...] | None = None,
) -> Any:
    tool = real_loop()._registry.get(name)
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state or AgentStateV1())
    work.working = AgentPersona.SARA
    extra: dict[str, Any] = (
        {
            "capabilities": cast(Any, _Shelves(*shelves)),
            "seating": load_seating_semantics(taxonomy=TAXONOMY),
        }
        if shelves is not None
        else {}
    )
    services = agent_services(
        pipeline=FakePipeline(ids=NINE),
        hydration=FakeHydration(available=NINE),
        in_threes=(9, 3),
        **extra,
    )
    return await tool.handler(tool.args.model_validate(args), tool_context(services), work)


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


async def test_a_sofa_list_may_change_shape_when_the_store_has_both() -> None:
    searched = await _run("search_products", {"search": SOFAS})

    both = await _run("what_could_change", {}, searched.state, shelves=("sofa", "sectional-sofa"))
    one = await _run("what_could_change", {}, searched.state, shelves=("sofa",))

    four = await _run(
        "what_could_change",
        {},
        searched.state,
        shelves=("sofa", "sectional-sofa", "single-seater-sofa", "chaise-lounge"),
    )

    # The cards are straight sofas, so the types to change to are the others stocked.
    assert both.facts["shapes"] == ["Sectional sofa"]
    assert four.facts["shapes"] == ["Sectional sofa", "Single seater sofa", "Chaise lounge"]
    assert "shapes" not in one.facts


class _MixedHydration(FakeHydration):
    """A sofa search's list: sofas with the sectionals and sets shown beside them."""

    kinds = ("sofa", "sectional-sofa", "sofa-set")

    async def hydrate_ids(self, product_ids: Any, context: Any) -> tuple[Any, ...]:
        return tuple(_product(p, subcategory=self.kinds[p % 3]) for p in product_ids)


async def test_a_mixed_sofa_list_offers_every_stocked_type() -> None:
    """Straight and sectional are both on a sofa list: either is still a way to
    narrow it, so the chip offers all four, not only the two not on screen."""
    searched = await _run("search_products", {"search": SOFAS})
    tool = real_loop()._registry.get("what_could_change")
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(searched.state)
    work.working = AgentPersona.SARA
    services = agent_services(
        pipeline=FakePipeline(ids=NINE),
        hydration=_MixedHydration(available=NINE),
        in_threes=(9, 3),
        capabilities=cast(
            Any, _Shelves("sofa", "sectional-sofa", "single-seater-sofa", "chaise-lounge")
        ),
        seating=load_seating_semantics(taxonomy=TAXONOMY),
    )

    outcome = await tool.handler(tool.args.model_validate({}), tool_context(services), work)

    assert outcome.facts["shapes"] == [
        "Straight sofa",
        "Sectional sofa",
        "Single seater sofa",
        "Chaise lounge",
    ]


async def test_only_a_sofa_list_changes_type() -> None:
    """A chaise lounge or a single seater compares with chairs, not sofas: its
    list has no Type chip offering sofas."""
    stocked = ("sofa", "sectional-sofa", "single-seater-sofa", "chaise-lounge")
    for kind in ("chaise-lounge", "single-seater-sofa"):
        search = {"commerce_category": "seating", "commerce_subcategory": kind}
        searched = await _run("search_products", {"search": search})

        outcome = await _run("what_could_change", {}, searched.state, shelves=stocked)

        assert "shapes" not in outcome.facts, kind


def _chips(state: AgentStateV1, *labels: str) -> list[Any]:
    written = tuple(TextReplyChoice(label=label, value=f"{label}!") for label in labels)
    work = TurnWork.starting(state)
    shown = presentation(work, state, written, ReplyLanguage.EN)
    assert shown is not None
    return list(shown.choices)


async def test_similar_or_different_chips_are_the_two_buttons_taps() -> None:
    searched = await _run("search_products", {"search": SOFAS})
    assert isinstance(searched.payload, SearchShown)

    similar, different, other = _chips(
        searched.state, "Show similar options", "Show different options", "Colour"
    )

    assert isinstance(similar.search_action, MoreOptionsAction)
    assert isinstance(different.search_action, DifferentOptionsAction)
    assert other.search_action is None
    assert (similar.value, different.value) == ("Show similar options!", "Show different options!")


def test_with_no_search_on_record_the_chips_stay_words() -> None:
    (similar,) = _chips(AgentStateV1(), "Show similar options")

    assert similar.search_action is None
