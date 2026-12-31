"""Product types read from the products, against a real database.

What the query must get right cannot be checked with a fake: only live
products count, a type a table names is not read again, spelling is folded
(case, spaces), the most stocked come first under the limit, and the result is
sorted so the vocabulary's version moves only when a type comes or goes. Then
the store's shelf shows the new type, in its store only."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from app.db.tables import (
    commerce_category,
    commerce_subcategory,
    core_product,
    core_store,
    product_attribute_value,
)
from app.integrations.postgres import Database
from app.repositories.products import ProductRepository
from app.repositories.vocabulary import VocabularyRepository
from app.schemas.retailer import RetailerContext
from app.services.catalog_capability import CatalogCapabilityService
from app.taxonomy.seating import load_seating_semantics
from app.taxonomy.tables import ObservedRow, build_vocabulary
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.fixtures.vocabulary import snapshot

pytestmark = pytest.mark.integration

PENS, FURNITURE = 1, 2


def _product(
    product_id: int,
    store_id: int,
    category: str | None,
    subcategory: str | None,
    *,
    active: bool = True,
) -> dict[str, Any]:
    return {
        "id": product_id,
        "uuid": uuid4(),
        "store_id": store_id,
        "name_english": f"Product {product_id}",
        "name_arabic": "منتج",
        "price_amount": Decimal("25.00"),
        "price_unit": "SAR",
        "image_url": f"https://example.test/{product_id}.jpg",
        "product_url": f"https://example.test/{product_id}",
        "category": None,
        "commerce_category": category,
        "commerce_subcategory": subcategory,
        "seating_capacity": None,
        "main_color": None,
        "styles": None,
        "length": None,
        "width": None,
        "height": None,
        "dimension_unit": None,
        "is_active": active,
        "detection": False,
    }


@pytest.fixture
async def catalog(writable_engine: AsyncEngine) -> None:
    async with writable_engine.begin() as connection:
        await connection.execute(
            commerce_category.insert(),
            [
                {"id": 1, "name": "seating", "name_arabic": "مقاعد"},
                {"id": 2, "name": "kitchenware", "name_arabic": "أدوات المطبخ"},
            ],
        )
        await connection.execute(
            commerce_subcategory.insert(),
            [
                {"id": 1, "name": "sofa", "name_arabic": "كنبة", "category_id": 1},
                {"id": 2, "name": "cup", "name_arabic": "كوب", "category_id": 2},
            ],
        )
        await connection.execute(
            product_attribute_value.insert(),
            [
                {"id": 1, "kind": "colour", "name": "Beige", "name_arabic": "بيج"},
                {"id": 2, "kind": "style", "name": "Modern", "name_arabic": "عصري"},
            ],
        )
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
                for s in (PENS, FURNITURE)
            ],
        )
        await connection.execute(
            core_product.insert(),
            [
                _product(1, PENS, "stationery", "pen"),
                _product(2, PENS, "Stationery ", " PEN"),  # the same pair, spelled loosely
                _product(3, PENS, "stationery", "pen"),
                _product(4, PENS, "tools", "cordless-drill"),
                _product(5, PENS, "kitchen-appliances", "electric-kettle"),
                _product(6, PENS, "kitchenware", "cup"),  # a type the tables name
                _product(7, PENS, "toys", "kite", active=False),  # not live
                _product(8, PENS, "other", "misc"),  # read, then left out when built
                _product(9, PENS, None, None),
                _product(10, FURNITURE, "seating", "sofa"),
            ],
        )


async def _tables(database: Database, limit: int) -> Any:
    async with database.session() as session:
        return await VocabularyRepository(session, observed_limit=limit).tables()


@pytest.mark.usefixtures("catalog")
async def test_live_products_give_the_types_no_table_names(database: Database) -> None:
    tables = await _tables(database, limit=10)

    assert tables.observed == (
        ObservedRow(family="kitchen-appliances", kind="electric-kettle"),
        ObservedRow(family="other", kind="misc"),
        ObservedRow(family="stationery", kind="pen"),
        ObservedRow(family="tools", kind="cordless-drill"),
    )


@pytest.mark.usefixtures("catalog")
async def test_the_most_stocked_come_first_under_the_limit(database: Database) -> None:
    assert (await _tables(database, limit=1)).observed == (
        ObservedRow(family="stationery", kind="pen"),
    )
    assert (await _tables(database, limit=0)).observed == ()


@pytest.mark.usefixtures("catalog")
async def test_the_new_type_is_on_its_own_store_s_shelf_only(database: Database) -> None:
    read = await _tables(database, limit=10)
    built = build_vocabulary(snapshot().model_copy(update={"observed": read.observed}))
    assert not built.taxonomy.is_category("other")
    seating = load_seating_semantics(taxonomy=built.taxonomy)

    async with database.session() as session:
        service = CatalogCapabilityService(ProductRepository(session), built.taxonomy, seating)
        pens = await service.overview(RetailerContext(store_id=PENS))
        furniture = await service.overview(RetailerContext(store_id=FURNITURE))

    pen_shelf = {(s.commerce_category, s.commerce_subcategory) for s in pens.shelves}
    assert ("stationery", "pen") in pen_shelf
    assert ("tools", "cordless-drill") in pen_shelf
    assert ("kitchenware", "cup") in pen_shelf
    assert {(s.commerce_category, s.commerce_subcategory) for s in furniture.shelves} == {
        ("seating", "sofa")
    }
