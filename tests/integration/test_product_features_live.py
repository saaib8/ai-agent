"""Product features against real PostgreSQL (CLAUDE.md 39)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import pytest
from app.agents.context import ToolContext
from app.agents.features import worth_asking
from app.agents.services import AgentServices
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shopping import search_tool
from app.agents.work import TurnWork
from app.core.config import DiscoverySettings, RelaxationSettings
from app.core.vocabulary import VocabularyRefresher
from app.db.tables import (
    core_product,
    core_store,
    product_attribute,
    product_attribute_option,
)
from app.integrations.postgres import Database
from app.repositories.products import ProductRepository
from app.repositories.vocabulary import VocabularyRepository
from app.repositories.vocabulary_copy import VocabularyCopy
from app.schemas.agent_state import AgentStateV1
from app.schemas.discovery import ProductSearchRequest
from app.schemas.query import build_constrained_interpretation
from app.schemas.retailer import RetailerContext
from app.services.catalog_capability import CatalogCapabilityService
from app.services.controlled_search import ControlledRelaxationService
from app.services.discovery import ProductDiscoveryService
from app.services.hydration import ProductHydrationService
from app.services.relaxation import RelaxationPlanner
from app.services.search_pipeline import ProductSearchPipeline
from app.services.semantic_ranking import SemanticRankingService
from app.taxonomy.features import FeatureOptionRow, FeatureRow, FeatureValues
from app.taxonomy.rooms import load_room_pieces
from app.taxonomy.seating import load_seating_semantics
from app.taxonomy.tables import VocabularyTables
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from tests.conftest import build_settings
from tests.fixtures.features import features
from tests.unit.agents.fakes import ATTRIBUTES, DIMENSIONS, TAXONOMY, agent_services

pytestmark = pytest.mark.integration
SEATING = load_seating_semantics(taxonomy=TAXONOMY)


@pytest.fixture
async def feature_rows(writable_engine: AsyncEngine) -> None:
    async with writable_engine.begin() as connection:
        await connection.execute(
            product_attribute.insert(),
            [
                {
                    "id": 1,
                    "subcategory": "bed",
                    "name": "headboard_type",
                    "name_arabic": "نوع اللوح",
                    "kind": "enum",
                    "is_filter": True,
                },
                {
                    "id": 2,
                    "subcategory": "bed",
                    "name": "storage",
                    "name_arabic": "تخزين",
                    "kind": "boolean",
                    "is_filter": False,
                },
            ],
        )
        await connection.execute(
            product_attribute_option.insert(),
            [
                {"id": 1, "attribute_id": 1, "value": "tufted", "name_arabic": "مبطن"},
                {"id": 2, "attribute_id": 1, "value": "panel", "name_arabic": "لوح"},
            ],
        )


async def _read_as_the_service_does(database: Database, **products: Any) -> VocabularyTables:
    refresher = VocabularyRefresher(
        database, cast(VocabularyCopy, None), build_settings(products=products), None
    )
    return await refresher._read()


async def test_features_come_on_by_themselves_once_the_platform_has_them(
    feature_rows: None, writable_engine: AsyncEngine, database: Database
) -> None:
    """Unset, a database without the tables runs as before, and the next read
    after they arrive finds them - no setting, no restart."""

    async def run(statement: str) -> None:
        async with writable_engine.begin() as connection:
            await connection.execute(text(statement))

    await run("ALTER TABLE product_attribute_option RENAME TO not_there_yet")
    try:
        assert (await _read_as_the_service_does(database)).features == ()
    finally:
        await run("ALTER TABLE not_there_yet RENAME TO product_attribute_option")

    assert len((await _read_as_the_service_does(database)).features) == 2
    assert (await _read_as_the_service_does(database, features_enabled=False)).features == ()


async def test_features_are_read_only_when_on(feature_rows: None, database: Database) -> None:
    async with database.session() as session:
        off = await VocabularyRepository(session).tables()
        on = await VocabularyRepository(session, features=True).tables()

    assert off.features == ()
    assert on.features == (
        FeatureRow(
            kind="bed",
            name="headboard_type",
            type="enum",
            arabic="نوع اللوح",
            is_filter=True,
            options=(
                FeatureOptionRow(value="tufted", arabic="مبطن"),
                FeatureOptionRow(value="panel", arabic="لوح"),
            ),
        ),
        FeatureRow(kind="bed", name="storage", type="boolean", arabic="تخزين"),
    )


# ── the products ────────────────────────────────────────────────────────────

STORE, OTHER_STORE = 1, 2
BED = ProductSearchRequest(commerce_category="bedroom", commerce_subcategory="bed")
HELD: dict[int, tuple[int, Any]] = {
    1: (STORE, {"headboard_type": "tufted", "storage": True, "slat_count": 12}),
    2: (STORE, {"headboard_type": ["panel", "tufted"], "storage": False}),
    3: (STORE, {"headboard_type": "panel"}),
    4: (STORE, None),
    5: (STORE, {}),
    6: (OTHER_STORE, {"headboard_type": "winged", "storage": True}),
}


@pytest.fixture
async def beds(writable_engine: AsyncEngine) -> None:
    async with writable_engine.begin() as connection:
        await connection.execute(
            core_store.insert(),
            [
                {
                    "id": s,
                    "uuid": uuid4(),
                    "name_english": f"Store {s}",
                    "name_arabic": None,
                    "active_status": True,
                    "provider": "OTHER",
                }
                for s in (STORE, OTHER_STORE)
            ],
        )
        for pid, (store, held) in HELD.items():
            await connection.execute(
                core_product.insert(),
                {
                    "id": pid,
                    "uuid": uuid4(),
                    "store_id": store,
                    "name_english": f"Bed {pid}",
                    "name_arabic": "سرير",
                    "price_amount": Decimal(1000 + pid),
                    "price_unit": "SAR",
                    "image_url": f"https://example.test/{pid}.jpg",
                    "product_url": f"https://example.test/{pid}",
                    "commerce_category": "bedroom",
                    "commerce_subcategory": "bed",
                    "is_active": True,
                    "detection": False,
                    **({"attributes": held} if held is not None else {}),
                },
            )


@pytest.mark.parametrize(
    ("asked", "found"),
    [
        ((FeatureValues(name="headboard_type", values=("tufted",)),), {1, 2}),
        ((FeatureValues(name="headboard_type", values=("panel", "tufted")),), {1, 2, 3}),
        ((FeatureValues(name="storage", values=(True,)),), {1}),
        ((FeatureValues(name="slat_count", values=(12,)),), {1}),
        (
            (
                FeatureValues(name="headboard_type", values=("panel",)),
                FeatureValues(name="storage", values=(False,)),
            ),
            {2},
        ),
        ((FeatureValues(name="headboard_type", values=("winged",)),), set()),
    ],
)
async def test_a_must_have_finds_only_what_is_listed_with_it(
    beds: None, database: Database, asked: tuple[FeatureValues, ...], found: set[int]
) -> None:
    request = BED.model_copy(update={"features": asked})
    async with database.session() as session:
        repository = ProductRepository(session, features=True)
        pool = await repository.search_eligible_pool(request, RetailerContext(store_id=STORE))
        shown = await repository.search(request, RetailerContext(store_id=STORE), limit=10)

    assert {p.product_id for p in pool} == found
    assert {p.id for p in shown} == found


async def test_products_carry_their_features_only_when_on(beds: None, database: Database) -> None:
    context = RetailerContext(store_id=STORE)
    async with database.session() as session:
        off = await ProductRepository(session).search_eligible_pool(BED, context)
        on = await ProductRepository(session, features=True).search_eligible_pool(BED, context)

    assert all(p.features == () for p in off)
    by_id = {p.product_id: p.features for p in on}
    assert FeatureValues(name="headboard_type", values=("panel", "tufted")) in by_id[2]
    assert by_id[4] == by_id[5] == ()


async def test_the_shelf_holds_this_stores_values_most_stocked_first(
    beds: None, database: Database
) -> None:
    async with database.session() as session:
        found = await ProductRepository(session, features=True).features_by_kind(
            RetailerContext(store_id=STORE), {"bed": frozenset({"headboard_type", "storage"})}
        )

    (headboard, storage) = found["bed"]
    assert headboard.name == "headboard_type"
    assert set(headboard.values) == {"panel", "tufted"}, "winged is another store's"
    assert set(storage.values) == {True, False}


# ── through the agent's own search tool ─────────────────────────────────────


async def _search(
    session: AsyncSession, **asked: list[dict[str, str]]
) -> tuple[dict[str, Any], AgentServices]:
    """Sara's search over the real path: query, lift, ranking, hydration."""
    repository = ProductRepository(session, features=True)
    policy = RelaxationSettings()
    discovery = ProductDiscoveryService(
        repository, TAXONOMY, DiscoverySettings(), ATTRIBUTES, DIMENSIONS
    )
    pipeline = ProductSearchPipeline(
        ControlledRelaxationService(discovery, RelaxationPlanner(policy), policy),
        SemanticRankingService(None, None),
        ProductHydrationService(repository),
        presentation_limit=9,
    )
    services = agent_services(
        pipeline=cast(Any, pipeline),
        hydration=cast(Any, ProductHydrationService(repository)),
        features=features(),
        seating=SEATING,
        discovery=discovery,
    )
    tool = search_tool(
        ToolSchemas(
            interpretation=build_constrained_interpretation(TAXONOMY, ATTRIBUTES),
            attributes=ATTRIBUTES,
            room_pieces=load_room_pieces(taxonomy=TAXONOMY, seating=SEATING),
            features=True,
        )
    )
    assert tool.handler is not None
    args = tool.args.model_validate({"search": {"commerce_subcategory": "bed", **asked}})
    context = ToolContext(retailer=RetailerContext(store_id=STORE), services=services)
    outcome = await tool.handler(args, context, TurnWork.starting(AgentStateV1()))
    return dict(outcome.facts or {}), services


def _named(facts: dict[str, Any]) -> list[str]:
    return [p["name"] for p in facts["products"]]


async def test_a_must_have_is_searched_shown_and_told(beds: None, database: Database) -> None:
    async with database.session() as session:
        facts, _ = await _search(session, features_required=[{"name": "storage", "value": "yes"}])

    assert _named(facts) == ["Bed 1"]
    assert facts["products"][0]["features"] == {"headboard type": "tufted", "storage": "yes"}
    assert facts["others_do_not_say"] == ["storage"]


async def test_a_wish_leads_and_every_bed_is_still_there(beds: None, database: Database) -> None:
    async with database.session() as session:
        facts, _ = await _search(
            session, features_wanted=[{"name": "headboard type", "value": "tufted"}]
        )

    assert set(_named(facts)[:2]) == {"Bed 1", "Bed 2"}
    assert set(_named(facts)) == {f"Bed {n}" for n in range(1, 6)}
    assert _named(facts)[-1] == "Bed 3", "listed as something else comes last"


async def test_none_listed_with_it_shows_the_closest_and_says_so(
    beds: None, database: Database
) -> None:
    async with database.session() as session:
        facts, _ = await _search(
            session, features_required=[{"name": "headboard type", "value": "winged"}]
        )

    assert len(facts["products"]) == 5
    assert facts["exact_matches"] == 0
    (widened,) = facts["widened"]
    assert (widened["what"], widened["asked"]) == ("feature", "headboard type: winged")
    assert "others_do_not_say" not in facts


async def test_the_store_s_shelf_offers_what_is_worth_asking(
    beds: None, database: Database
) -> None:
    async with database.session() as session:
        overview = await CatalogCapabilityService(
            ProductRepository(session, features=True), TAXONOMY, SEATING, features=features()
        ).overview(RetailerContext(store_id=STORE))

    (shelf,) = overview.shelves
    offered = worth_asking(shelf.features)
    assert set(offered["headboard type"]) == {"tufted", "panel"}
    assert offered["storage"] == ["yes"]
