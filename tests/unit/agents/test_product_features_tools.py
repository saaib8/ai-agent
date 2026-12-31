"""Features as the agents ask for them, read them and offer them (CLAUDE.md 39)."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from decimal import Decimal
from typing import Any, cast

import pytest
from app.agents.chip_check import (
    chips_not_in_stock,
    features_talked_of,
    worded_in_their_language,
)
from app.agents.facts import product_facts, searched_for
from app.agents.features import (
    FeatureAsk,
    features_among,
    listed_features,
    with_features,
    worth_asking,
)
from app.agents.services import AgentServices
from app.agents.tools.catalog import build_registry
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shopping import ask_about_args, search_args
from app.agents.views import turn_view
from app.agents.work import TurnWork
from app.prompts.agents.v2 import agent_instructions
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import ActiveSearchState, AgentStateV1, KindAsked
from app.schemas.catalog_overview import CatalogOverview, SubcategoryShelf
from app.schemas.discovery import ProductSearchRequest
from app.schemas.product import EligibleProduct, ProductListing
from app.schemas.query import RankingLean, ResolvedSearch, build_constrained_interpretation
from app.schemas.text_choice import TextReplyChoice
from app.taxonomy.features import (
    FeatureOptionRow,
    FeatureRow,
    FeatureValues,
    build_features,
    ordered_by_stock,
)
from app.taxonomy.rooms import load_room_pieces
from app.taxonomy.seating import load_seating_semantics

from tests.fixtures.features import features
from tests.unit.agents.fakes import (
    ATTRIBUTES,
    TAXONOMY,
    FakeHydration,
    FakePipeline,
    _product,
    agent_services,
    tool_context,
)

FEATURES = features()
SEATING = load_seating_semantics(taxonomy=TAXONOMY)
INTERPRETATION = build_constrained_interpretation(TAXONOMY, ATTRIBUTES)
BED = ProductSearchRequest(
    commerce_category=str(TAXONOMY.category_of("bed")), commerce_subcategory="bed"
)
SOFA = ProductSearchRequest(commerce_category="seating", commerce_subcategory="sofa")
TUFTED = FeatureValues(name="headboard_type", values=("tufted",))
STORAGE = FeatureValues(name="storage", values=(True,))


def _services(**more: Any) -> AgentServices:
    return agent_services(features=FEATURES, seating=SEATING, **more)


class _Asked:
    def __init__(self, must: Any = (), like: Any = ()) -> None:
        self.features_required = [FeatureAsk(name=n, value=v) for n, v in must]
        self.features_wanted = [FeatureAsk(name=n, value=v) for n, v in like]


def _read(
    request: ProductSearchRequest, must: Any = (), like: Any = ()
) -> tuple[ResolvedSearch, dict[str, Any]]:
    return with_features(_services(), _Asked(must, like), ResolvedSearch(request=request))


# ── off, nothing changes ────────────────────────────────────────────────────


@pytest.mark.parametrize("build", [search_args, ask_about_args])
def test_off_the_tools_have_no_feature_arguments(build: Any) -> None:
    off = str(build(INTERPRETATION, ATTRIBUTES).model_json_schema())
    on = str(build(INTERPRETATION, ATTRIBUTES, True).model_json_schema())

    assert "features_required" not in off and "features_wanted" not in off
    assert "features_required" in on and "features_wanted" in on


@pytest.mark.parametrize("agent", list(AgentPersona))
def test_off_no_agent_is_told_of_features(agent: AgentPersona) -> None:
    assert "# Product features" not in agent_instructions(agent)
    assert "# Product features" in agent_instructions(agent, features=True)


def test_only_sara_is_told_to_ask_about_them() -> None:
    told = {a for a in AgentPersona if "ask about one when" in _flat(a)}

    assert told == {AgentPersona.SARA}


def _flat(agent: AgentPersona) -> str:
    return " ".join(agent_instructions(agent, features=True).split())


def test_off_a_card_says_nothing_of_them() -> None:
    services = agent_services()

    assert listed_features(_product(1), services.features, asked=("storage",)) is None
    assert "features" not in product_facts(_product(1), 1, in_cart=None)


def test_the_catalogue_of_tools_builds_with_features_on() -> None:
    rooms = load_room_pieces(taxonomy=TAXONOMY, seating=SEATING)

    registry = build_registry(
        ToolSchemas(
            interpretation=INTERPRETATION, attributes=ATTRIBUTES, room_pieces=rooms, features=True
        )
    )

    assert registry.get("search_products") is not None


# ── the customer's words, as stored values ──────────────────────────────────


def test_a_must_have_becomes_a_filter() -> None:
    resolved, facts = _read(BED, must=[("Headboard type", "Tufted"), ("storage", "yes")])

    assert resolved.request.features == (TUFTED, STORAGE)
    assert facts == {}


def test_part_of_a_features_name_is_enough_when_only_one_has_the_value() -> None:
    resolved, _ = _read(BED, must=[("headboard", "tufted")])

    assert resolved.request.features == (TUFTED,)


def test_a_value_under_another_name_is_found_when_only_one_feature_has_it() -> None:
    resolved, _ = _read(BED, must=[("back", "winged")])

    assert resolved.request.features == (FeatureValues(name="headboard_type", values=("winged",)),)


def test_the_same_feature_twice_means_either_and_order_never_matters() -> None:
    one, _ = _read(
        BED,
        must=[("storage", "yes"), ("headboard type", "tufted"), ("headboard type", "panel")],
    )
    other, _ = _read(
        BED,
        must=[("headboard type", "panel"), ("headboard type", "tufted"), ("storage", "yes")],
    )

    assert one.request == other.request
    assert one.request.features[0].values == ("panel", "tufted")


def test_a_wish_orders_and_never_filters() -> None:
    resolved, _ = _read(BED, like=[("headboard type", "tufted")])

    assert resolved.request.features == ()
    assert resolved.lean == RankingLean(features_wanted=(TUFTED,))


def test_without_something_is_never_a_filter() -> None:
    """Hardly any store writes down what a piece lacks: filtering on it would
    hide nearly everything."""
    resolved, _ = _read(BED, must=[("storage", "no")])

    assert resolved.request.features == ()
    assert resolved.lean is not None
    assert resolved.lean.features_wanted == (FeatureValues(name="storage", values=(False,)),)


def test_a_sofa_search_reads_what_the_kinds_beside_it_are_listed_with() -> None:
    resolved, _ = _read(SOFA, must=[("arm style", "winged")])

    assert resolved.request.features == (FeatureValues(name="arm_style", values=("winged",)),)


def test_words_that_name_no_feature_rank_by_meaning_and_are_reported() -> None:
    resolved, facts = _read(BED, must=[("canopy", "yes"), ("massage", "no")])

    assert resolved.request.features == ()
    assert resolved.semantic_text == "canopy"
    assert facts["features_not_applied"] == ["canopy: yes", "massage: no"]
    assert facts["features_this_kind_records"] == {
        "headboard type": ["tufted", "panel", "winged"],
        "storage": ["yes", "no"],
    }


# ── through the search tool ─────────────────────────────────────────────────


async def _search(services: AgentServices, **search: Any) -> tuple[Any, Any]:
    from app.agents.tools.shopping import search_tool

    rooms = load_room_pieces(taxonomy=TAXONOMY, seating=SEATING)
    tool = search_tool(
        ToolSchemas(
            interpretation=INTERPRETATION, attributes=ATTRIBUTES, room_pieces=rooms, features=True
        )
    )
    assert tool.handler is not None
    args = tool.args.model_validate(
        {
            "search": {
                "commerce_category": BED.commerce_category,
                "commerce_subcategory": "bed",
                **search,
            }
        }
    )
    outcome = await tool.handler(args, tool_context(services), TurnWork.starting(AgentStateV1()))
    return outcome, services


class _Pool:
    """What meets everything but the feature: one listed with it, one silent."""

    async def eligible_pool(self, request: ProductSearchRequest, context: Any) -> Any:
        assert request.features == ()
        return (_eligible(1, STORAGE), _eligible(2))


def _eligible(product_id: int, *has: FeatureValues) -> EligibleProduct:
    return EligibleProduct(product_id=product_id, price_amount=Decimal(10), features=has)


async def test_the_search_tool_filters_leans_and_says_who_does_not_say() -> None:
    pipeline = FakePipeline(ids=(10, 11))
    services = _services(pipeline=pipeline, discovery=_Pool())

    outcome, _ = await _search(
        services,
        features_required=[{"name": "storage", "value": "yes"}],
        features_wanted=[{"name": "headboard type", "value": "tufted"}],
    )

    ran = pipeline.calls[0]
    assert ran.request.features == (STORAGE,)
    assert ran.lean.features_wanted == (TUFTED,)
    assert outcome.facts["others_do_not_say"] == ["storage"]
    # The fake cards are listed with neither: said as not listed, never "no".
    assert outcome.facts["products"][0]["features"] == {
        "storage": "not listed",
        "headboard type": "not listed",
    }
    assert outcome.facts["searched_for"]["features_required"] == ["storage: yes"]


async def test_a_search_naming_no_feature_reports_none() -> None:
    pipeline = FakePipeline(ids=(10,))

    outcome, _ = await _search(_services(pipeline=pipeline))

    assert pipeline.calls[0].request.features == ()
    assert "features" not in outcome.facts["products"][0]
    assert "others_do_not_say" not in outcome.facts


# ── what a card is listed with ──────────────────────────────────────────────


def _bed(*has: FeatureValues) -> Any:
    card = _product(1, subcategory="bed")
    return card.model_copy(update={"listing": ProductListing(features=has)})


def test_a_card_tells_what_it_is_chosen_by_and_its_details_tell_everything() -> None:
    bed = _bed(TUFTED, FeatureValues(name="slat_count", values=(12,)))

    assert listed_features(bed, FEATURES) == {"headboard type": "tufted"}
    assert listed_features(bed, FEATURES, all_of_them=True) == {
        "headboard type": "tufted",
        "slat count": "12",
    }


async def test_the_brief_carries_what_the_cards_are_listed_with() -> None:
    class _Hydration(FakeHydration):
        async def hydrate_ids(self, product_ids: Any, context: Any) -> tuple[Any, ...]:
            return tuple(_bed(TUFTED).model_copy(update={"product_id": p}) for p in product_ids)

    services = _services(hydration=_Hydration())
    request = BED.model_copy(update={"features": (STORAGE,)})
    state = AgentStateV1(active_search=ActiveSearchState(request=request, revision=1))
    state = state.model_copy(
        update={
            "product_interaction": state.product_interaction.model_copy(
                update={"presented_product_ids": (5,), "presented_search_revision": 1}
            )
        }
    )

    view = str(await turn_view(services, state, tool_context(services)))

    assert "'headboard type': 'tufted'" in view
    assert "'storage': 'not listed'" in view
    assert "storage: yes" in view


def test_what_a_search_ran_with_is_said() -> None:
    search = ActiveSearchState(
        request=BED.model_copy(update={"features": (STORAGE,)}),
        revision=1,
        lean=RankingLean(features_wanted=(TUFTED,)),
    )

    said = searched_for(search)

    assert said["features_required"] == ["storage: yes"]
    assert said["features_wanted"] == ["headboard type: tufted"]


# ── what is worth asking ────────────────────────────────────────────────────


def test_only_what_would_change_the_cards_is_worth_asking() -> None:
    pool = [
        (TUFTED, STORAGE, FeatureValues(name="slat_count", values=(12,))),
        (FeatureValues(name="headboard_type", values=("panel",)),),
        (TUFTED,),
    ]

    stocked = features_among(pool, FEATURES.of("bed"))

    assert worth_asking(stocked) == {"headboard type": ["tufted", "panel"], "storage": ["yes"]}
    assert worth_asking(features_among([(TUFTED,)], FEATURES.of("bed"))) == {}


def test_the_most_listed_come_first() -> None:
    ordered = ordered_by_stock(
        {"a": Counter({"x": 1}), "b": Counter({"y": 1, "z": 3})},
    )

    assert ordered == (
        FeatureValues(name="b", values=("z", "y")),
        FeatureValues(name="a", values=("x",)),
    )


# ── the chips ───────────────────────────────────────────────────────────────


class _Shelves:
    async def overview(self, context: Any) -> CatalogOverview:
        return CatalogOverview(
            store_id=1,
            shelves=(
                SubcategoryShelf(
                    commerce_category=BED.commerce_category,
                    commerce_subcategory="bed",
                    active_count=1,
                    price_minimum=Decimal(1),
                    price_maximum=Decimal(2),
                    colours=("Beige",),
                    features=(TUFTED,),
                ),
            ),
        )


def _chips(*labels: str) -> tuple[TextReplyChoice, ...]:
    return tuple(TextReplyChoice(label=label, value=label) for label in labels)


ASKED_BEDS = AgentStateV1(
    kind_asked=KindAsked(commerce_category=BED.commerce_category, commerce_subcategory="bed")
)


async def test_a_chip_offers_only_a_feature_value_the_store_has() -> None:
    services = replace(_services(), capabilities=cast(Any, _Shelves()))
    chips = _chips("Tufted", "Panel", "Beige", "No preference")

    off = await chips_not_in_stock(chips, TurnWork.starting(ASKED_BEDS), tool_context(services))

    assert off == ["headboard type: panel"]


async def test_decided_beds_answer_for_themselves() -> None:
    class _Decided:
        async def eligible_pool(self, request: Any, context: Any) -> Any:
            return (_eligible(1, STORAGE, FeatureValues(name="headboard_type", values=("panel",))),)

    asked = ASKED_BEDS.model_copy(
        update={
            "kind_asked": KindAsked(
                commerce_category=BED.commerce_category,
                commerce_subcategory="bed",
                decided=BED.model_copy(update={"features": (STORAGE,)}),
            )
        }
    )

    off = await chips_not_in_stock(
        _chips("Tufted", "Panel"),
        TurnWork.starting(asked),
        tool_context(_services(discovery=_Decided())),
    )

    assert off == ["headboard type: tufted"]


def test_an_arabic_chip_reads_by_the_stored_arabic_name() -> None:
    known = features_talked_of(_services(), ASKED_BEDS)

    (chip,) = worded_in_their_language(_chips("tufted"), ATTRIBUTES, arabic=True, features=known)

    # The tap sends the words it shows, and a search reads them back as stored.
    assert (chip.label, chip.value) == ("مبطن بأزرار", "مبطن بأزرار")
    headboard = next(f for f in known if "tufted" in f.options)
    assert headboard.stored(chip.value) == ("tufted",)


def test_a_card_tells_its_features_and_that_the_cart_holds_it() -> None:
    facts = product_facts(_product(1), 1, {"headboard type": "tufted"}, in_cart=2)

    assert facts["features"] == {"headboard type": "tufted"}
    assert facts["in_cart"] == 2


def test_off_no_feature_word_is_read_in_a_chip() -> None:
    assert features_talked_of(agent_services(seating=SEATING), ASKED_BEDS) == ()


def _split_headboards() -> AgentServices:
    """A store whose data files wingbacks under two names, neither the one asked."""

    def row(name: str, value: str, *, chosen_by: bool) -> FeatureRow:
        options = (FeatureOptionRow(value=value),)
        return FeatureRow(kind="bed", name=name, type="enum", is_filter=chosen_by, options=options)

    rows = (
        row("headboard", "wingback", chosen_by=False),
        row("headboard_style", "wingback", chosen_by=True),
        row("headboard_type", "panel", chosen_by=True),
        row("leg_style", "tapered", chosen_by=True),
    )
    return agent_services(features=build_features(rows, []), seating=SEATING)


def test_a_value_filed_under_two_names_is_read_as_the_one_people_choose_by() -> None:
    resolved, facts = with_features(
        _split_headboards(),
        _Asked(like=[("headboard type", "wingback")]),
        ResolvedSearch(request=BED),
    )

    assert facts == {}
    assert resolved.lean is not None
    assert resolved.lean.features_wanted == (
        FeatureValues(name="headboard_style", values=("wingback",)),
    )


async def test_a_part_s_material_is_a_fair_answer_but_never_an_unheld_one() -> None:
    base = FeatureValues(name="base_material", values=("ceramic",))

    class _Lamps:
        async def eligible_pool(self, request: Any, context: Any) -> Any:
            return (_eligible(1, STORAGE, base, FeatureValues(name="leg_colour", values=("red",))),)

    asked = AgentStateV1(
        kind_asked=KindAsked(
            commerce_category=BED.commerce_category,
            commerce_subcategory="bed",
            decided=BED.model_copy(update={"features": (STORAGE,)}),
        )
    )

    off = await chips_not_in_stock(
        _chips("Ceramic", "Velvet", "Red"),
        TurnWork.starting(asked),
        tool_context(_services(discovery=_Lamps())),
    )

    assert off == ["material: Velvet", "color: Red"], "a red leg is not a red bed"
