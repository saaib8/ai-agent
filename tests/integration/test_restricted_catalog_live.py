"""One agent over several stores, against a real PostgreSQL."""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from app.core.config import SizeSettings
from app.db.tables import core_product, core_store
from app.integrations.postgres import Database
from app.repositories.products import ProductRepository
from app.repositories.stores import StoreRepository
from app.schemas.catalog import CatalogFilter
from app.schemas.discovery import ProductSearchRequest, ProductSort
from app.schemas.retailer import RetailerContext
from app.services.retailer_context import RetailerContextProvider
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

HOST, FIRST, SECOND, CLOSED, STRANGER = 1, 2, 3, 4, 5
LISTED = (FIRST, SECOND, CLOSED)
SEATING = ProductSearchRequest(commerce_category="seating")


def _row(product_id: int, store_id: int, **more: Any) -> dict[str, Any]:
    return {
        "id": product_id,
        "uuid": uuid4(),
        "store_id": store_id,
        "name_english": f"Sofa {product_id}",
        "name_arabic": "كنبة",
        "price_amount": Decimal(100 + product_id),
        "price_unit": "SAR",
        "image_url": "https://x.test/i.jpg",
        "product_url": f"https://s{store_id}.test/{product_id}",
        "category": "sofa",
        "commerce_category": "seating",
        "commerce_subcategory": "sofa",
        "is_active": True,
        "detection": False,
        "origin_branch_id": None,
        "store_catalog_visible": True,
        "sold_only_in_set": False,
        "rating": None,
        "review_count": None,
        **more,
    }


@pytest_asyncio.fixture
async def products(writable_engine: AsyncEngine, database: Database) -> AsyncIterator[Any]:
    async with writable_engine.begin() as connection:
        await connection.execute(
            core_store.insert(),
            [
                {
                    "id": store_id,
                    "uuid": uuid4(),
                    "name_english": f"Store {store_id}",
                    "active_status": store_id != CLOSED,
                    "provider": "NONE",
                }
                for store_id in (HOST, FIRST, SECOND, CLOSED, STRANGER)
            ],
        )
        await connection.execute(
            core_product.insert(),
            [
                _row(10, HOST),
                _row(20, FIRST, rating=Decimal("3.00"), review_count=50),
                _row(21, FIRST, is_active=False),
                _row(22, FIRST, store_catalog_visible=False),
                _row(23, FIRST, sold_only_in_set=True),
                _row(24, FIRST, origin_branch_id=7),
                _row(30, SECOND, rating=Decimal("5.00"), review_count=50),
                _row(40, CLOSED),
                _row(50, STRANGER),
            ],
        )
    yield database


async def _context(database: Database, listed: tuple[int, ...] | None) -> RetailerContext:
    async with database.session() as session:
        return await RetailerContextProvider(StoreRepository(session)).resolve(HOST, listed)


async def test_only_the_listed_stores_public_products_are_found(products: Database) -> None:
    context = await _context(products, LISTED)
    assert context.catalog_store_ids == (FIRST, SECOND)
    async with products.session() as session:
        repository = ProductRepository(session)
        pool = await repository.search_eligible_pool(SEATING, context)
        assert {p.product_id: p.store_id for p in pool} == {20: FIRST, 30: SECOND}
        everything = [10, 20, 21, 22, 23, 24, 30, 40, 50]
        assert [p.id for p in await repository.get_by_ids(everything, context)] == [20, 30]
        assert await repository.count_browse(CatalogFilter(), context) == 2
        [shelf] = await repository.catalog_overview(context, size=SizeSettings())
        assert shelf.active_count == 2


async def test_one_sort_orders_every_stores_products(products: Database) -> None:
    context = await _context(products, LISTED)
    async with products.session() as session:
        repository = ProductRepository(session)
        for sort, expected in (
            (ProductSort.PRICE_ASC, [20, 30]),
            (ProductSort.PRICE_DESC, [30, 20]),
            (ProductSort.BEST_RATED, [30, 20]),
        ):
            request = SEATING.model_copy(update={"sort": sort})
            found = await repository.search(request, context, limit=10)
            assert [p.id for p in found] == expected, sort


@pytest.mark.parametrize("listed", [(), (CLOSED,), (999,)])
async def test_no_store_to_show_is_no_products(products: Database, listed: tuple[int, ...]) -> None:
    context = await _context(products, listed)
    async with products.session() as session:
        repository = ProductRepository(session)
        assert await repository.search_eligible_ids(SEATING, context) == []
        assert await repository.browse(CatalogFilter(), context, offset=0, limit=9) == []
        assert await repository.catalog_overview(context, size=SizeSettings()) == ()
        assert await repository.get_by_ids([10, 20, 30, 50], context) == []


async def test_an_ordinary_request_is_unchanged(products: Database) -> None:
    """Its own store, and every active product of it, set pieces included."""
    async with products.session() as session:
        repository = ProductRepository(session)
        for store_id, expected in ((HOST, [10]), (FIRST, [20, 22, 23, 24])):
            context = RetailerContext(store_id=store_id)
            assert await repository.search_eligible_ids(SEATING, context) == expected


async def test_sellers_sharing_a_page_keep_their_own_products(
    products: Database, writable_engine: AsyncEngine
) -> None:
    page = "https://shared.test/sofa"
    rows = [_row(60, FIRST, product_url=page), _row(61, SECOND, product_url=page)]
    async with writable_engine.begin() as connection:
        await connection.execute(core_product.insert(), rows)
    context = await _context(products, LISTED)
    async with products.session() as session:
        found = await ProductRepository(session).get_by_ids([60, 61], context)
    assert [p.product_url for p in found] == [f"{page}?zory_click_id={r['uuid']}" for r in rows]


async def test_a_product_without_a_page_is_not_offered(
    products: Database, writable_engine: AsyncEngine
) -> None:
    async with writable_engine.begin() as connection:
        await connection.execute(core_product.insert(), [_row(62, FIRST, product_url="")])
    context = await _context(products, LISTED)
    async with products.session() as session:
        assert await ProductRepository(session).get_by_ids([62], context) == []
