"""One agent answering from several stores' catalogs, and only from those.

The gateway says which stores a request may show (`catalog_scope=restricted`
with `catalog_store_ids`); the host `store_id` stays the conversation's. An
empty list is no products at all - never the host's, never every store's.
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from app.api.dependencies import (
    catalog_service,
    click_tracking_service,
    picks_runtime,
    retailer_context_provider,
)
from app.api.errors import register_exception_handlers
from app.api.routes.catalog import router as catalog_router
from app.api.routes.picks import router as picks_router
from app.core.exceptions import StoreNotFoundError
from app.db.tables import core_product
from app.integrations.zory_finder import ZoryMatch, _match
from app.main import create_app
from app.repositories.catalog_cache import OverviewCache
from app.repositories.cross_sell_plans import CrossSellPlanCache
from app.repositories.stores import StoreRepository
from app.schemas.agent_state import AgentStateV1, CrossSellKindPlan, ProductInteractionState
from app.schemas.catalog import CatalogFilter, CatalogQuery, CatalogVisualizeRequest
from app.schemas.chat import ChatRequest
from app.schemas.discovery import ProductSearchRequest
from app.schemas.furniture_finder import FinderPickRequest
from app.schemas.picks import PicksRequest, PicksResponse
from app.schemas.product import EligibleProduct
from app.schemas.relaxation import RelaxedCandidate
from app.schemas.retailer import RetailerContext, StoreRow
from app.schemas.semantic import SemanticSkipReason
from app.schemas.session_adoption import ConversationAdoptionRequest
from app.schemas.visualization import VisualizeRequest
from app.services.catalog_capability import CatalogCapabilityService
from app.services.click_tracking import ClickTrackingService, tracking_url
from app.services.furniture_finder import checked_order
from app.services.product_interaction import build_liked, build_picks
from app.services.retailer_context import RetailerContextProvider
from app.services.semantic_ranking import SemanticRankingService
from app.services.store_cart_check import StoreCartCheck
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.unit.click_ids import FakeClickIds, no_click_ids
from tests.unit.test_catalog_overview import SEATING, TAXONOMY, FakeRepository
from tests.unit.test_picks import _candidate as product
from tests.unit.test_repository_scoping import (
    PRODUCT_QUERIES,
    RecordingSession,
    _repository,
    _sql,
)
from tests.unit.test_semantic_ranking import _resolved

HOST, FIRST, SECOND, STRANGER = 17, 15, 16, 14
RESTRICTED = RetailerContext(store_id=HOST, catalog_store_ids=(FIRST, SECOND))
NOTHING = RetailerContext(store_id=HOST, catalog_store_ids=())
ORDINARY = RetailerContext(store_id=HOST)


# ── the context ─────────────────────────────────────────────────────────────


def test_an_ordinary_context_is_not_restricted() -> None:
    assert not ORDINARY.restricted
    assert ORDINARY.catalog_key == ""


def test_an_empty_list_is_restricted_to_nothing() -> None:
    assert NOTHING.restricted
    assert NOTHING.catalog_store_ids == ()
    assert NOTHING.catalog_key not in ("", RESTRICTED.catalog_key)


def test_the_same_stores_in_any_order_are_one_scope() -> None:
    again = RetailerContext(store_id=HOST, catalog_store_ids=(SECOND, FIRST, SECOND))
    assert again == RESTRICTED
    assert again.catalog_key == RESTRICTED.catalog_key


def test_a_nonsense_catalog_store_is_refused() -> None:
    with pytest.raises(ValidationError):
        RetailerContext(store_id=HOST, catalog_store_ids=(0,))


# ── resolving it ────────────────────────────────────────────────────────────


class _Stores:
    def __init__(self, active: set[int]) -> None:
        self.active = active
        self.asked: list[tuple[int, ...]] = []

    async def get_active(self, store_id: int) -> StoreRow | None:
        if store_id not in self.active:
            return None
        return StoreRow(id=store_id, uuid=uuid4(), name_english="S", active_status=True)

    async def active_ids(self, store_ids: Sequence[int]) -> tuple[int, ...]:
        self.asked.append(tuple(store_ids))
        return tuple(i for i in store_ids if i in self.active)


def _provider(active: set[int]) -> tuple[RetailerContextProvider, _Stores]:
    stores = _Stores(active)
    return RetailerContextProvider(cast(StoreRepository, stores)), stores


async def test_only_active_stores_are_kept() -> None:
    provider, _ = _provider({HOST, FIRST})
    assert await provider.resolve(HOST, (FIRST, SECOND)) == RetailerContext(
        store_id=HOST, catalog_store_ids=(FIRST,)
    )


async def test_every_listed_store_gone_leaves_nothing_not_the_host() -> None:
    provider, _ = _provider({HOST})
    assert await provider.resolve(HOST, (FIRST, SECOND)) == NOTHING


async def test_an_empty_scope_asks_about_no_store() -> None:
    provider, stores = _provider({HOST})
    assert await provider.resolve(HOST, ()) == NOTHING
    assert stores.asked == []


async def test_an_inactive_host_is_refused_whatever_it_lists() -> None:
    provider, _ = _provider({FIRST, SECOND})
    with pytest.raises(StoreNotFoundError):
        await provider.resolve(HOST, (FIRST, SECOND))


async def test_the_active_store_lookup_reads_only_active_ones() -> None:
    session = RecordingSession()
    await StoreRepository(cast(AsyncSession, session)).active_ids((FIRST, SECOND))
    sql = _sql(session.statements[0])
    assert f"core_store.id IN ({FIRST}, {SECOND})" in sql
    assert "core_store.active_status IS true" in sql


# ── every product query ─────────────────────────────────────────────────────


async def _statements(
    method: str, context: RetailerContext, monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    monkeypatch.setattr("tests.unit.test_repository_scoping.CONTEXT", context)
    session = RecordingSession()
    await PRODUCT_QUERIES[method](_repository(session))
    assert session.statements
    return [" ".join(_sql(statement).split()) for statement in session.statements]


@pytest.mark.parametrize("method", sorted(PRODUCT_QUERIES))
async def test_every_query_reads_the_listed_stores_and_never_the_host(
    method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for sql in await _statements(method, RESTRICTED, monkeypatch):
        assert f"core_product.store_id IN ({FIRST}, {SECOND})" in sql, sql
        assert f"store_id = {HOST}" not in sql, sql
        assert "core_product.is_active IS true" in sql, sql
        # What the gateway lets through: each store's public catalog.
        assert "core_product.origin_branch_id IS NULL" in sql, sql
        assert "core_product.store_catalog_visible IS true" in sql, sql
        assert "core_product.sold_only_in_set IS false" in sql, sql


@pytest.mark.parametrize("method", sorted(PRODUCT_QUERIES))
async def test_every_query_of_an_empty_scope_matches_no_row(
    method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for sql in await _statements(method, NOTHING, monkeypatch):
        assert "core_product.store_id IN (NULL) AND (1 != 1)" in sql, sql
        assert f"store_id = {HOST}" not in sql, sql


@pytest.mark.parametrize("method", sorted(PRODUCT_QUERIES))
async def test_an_ordinary_query_never_asks_for_the_public_catalog_columns(
    method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for sql in await _statements(method, ORDINARY, monkeypatch):
        assert f"core_product.store_id = {HOST}" in sql
        for column in ("origin_branch_id", "store_catalog_visible", "sold_only_in_set"):
            assert column not in sql, sql


# ── ranking by meaning ──────────────────────────────────────────────────────


class _Embedder:
    model = "m"

    async def embed_query(self, document: str) -> tuple[float, ...]:
        return (0.1,)


class _Index:
    def __init__(self, scores: dict[int, float]) -> None:
        self.scores = scores
        self.calls: list[dict[str, Any]] = []

    async def score(self, **kwargs: Any) -> dict[int, float]:
        self.calls.append(kwargs)
        return {i: self.scores[i] for i in kwargs["product_ids"] if i in self.scores}


def _candidate(product_id: int, store_id: int | None) -> RelaxedCandidate:
    return RelaxedCandidate(
        product=EligibleProduct(
            product_id=product_id, price_amount=Decimal(100), store_id=store_id
        ),
        relaxation_depth=0,
    )


async def test_each_store_is_scored_in_its_own_namespace_and_ranked_together() -> None:
    index = _Index({1: 0.2, 2: 0.9, 3: 0.5})
    service = SemanticRankingService(
        cast(Any, _Embedder()), index, namespace_for=lambda store: f"store-{store}"
    )
    candidates = [_candidate(1, FIRST), _candidate(2, SECOND), _candidate(3, FIRST)]

    ranked = await service.rank(_resolved(), candidates, RESTRICTED, namespace="store-17")

    assert ranked.semantic_used
    assert ranked.product_ids == (2, 3, 1)
    calls = {c["store_id"]: (c["namespace"], sorted(c["product_ids"])) for c in index.calls}
    assert calls == {FIRST: ("store-15", [1, 3]), SECOND: ("store-16", [2])}


async def test_a_product_of_no_listed_store_is_not_looked_up() -> None:
    index = _Index({1: 0.2, 9: 0.9})
    service = SemanticRankingService(
        cast(Any, _Embedder()), index, namespace_for=lambda store: f"store-{store}"
    )
    ranked = await service.rank(
        _resolved(), [_candidate(1, FIRST), _candidate(9, STRANGER)], RESTRICTED, namespace="x"
    )
    assert [c["store_id"] for c in index.calls] == [FIRST]
    assert set(ranked.product_ids) == {1, 9}, "ranking never drops or adds a product"


async def test_without_namespaces_to_name_the_order_is_deterministic() -> None:
    index = _Index({1: 0.9})
    ranked = await SemanticRankingService(cast(Any, _Embedder()), index).rank(
        _resolved(), [_candidate(1, FIRST)], RESTRICTED, namespace="store-17"
    )
    assert index.calls == []
    assert ranked.skip_reason is SemanticSkipReason.NOT_CONFIGURED


async def test_an_ordinary_store_is_scored_exactly_as_before() -> None:
    index = _Index({1: 0.9, 2: 0.1})
    service = SemanticRankingService(
        cast(Any, _Embedder()), index, namespace_for=lambda store: f"other-{store}"
    )
    await service.rank(
        _resolved(), [_candidate(1, None), _candidate(2, None)], ORDINARY, namespace="store-17"
    )
    [call] = index.calls
    assert (call["namespace"], call["store_id"], call["product_ids"]) == ("store-17", HOST, [1, 2])


# ── shared caches ───────────────────────────────────────────────────────────


class _Redis:
    def __init__(self) -> None:
        self.data: dict[str, str | bytes] = {}

    async def get(self, key: str) -> str | bytes | None:
        return self.data.get(key)

    async def set(self, key: str, value: str | bytes, ex: int | None = None) -> None:
        self.data[key] = value


async def test_a_shelf_summary_is_kept_apart_for_each_set_of_stores() -> None:
    redis = _Redis()
    cache = OverviewCache(cast(Any, redis), ttl_s=60, timeout_s=1)
    for context in (ORDINARY, RESTRICTED, NOTHING):
        service = CatalogCapabilityService(
            cast(Any, FakeRepository(())), TAXONOMY, SEATING, cache=cache
        )
        await service.overview(context)
    assert len(redis.data) == 3


async def test_a_cross_sell_plan_is_kept_apart_for_each_set_of_stores() -> None:
    redis = _Redis()
    cache = CrossSellPlanCache(cast(Any, redis), ttl_s=60, timeout_s=1, plan_version="v1")
    plan = (CrossSellKindPlan(kind="sofa"),)
    await cache.save(RESTRICTED, 5, plan)
    assert await cache.load(RESTRICTED, 5) == plan
    assert await cache.load(NOTHING, 5) is None
    assert await cache.load(ORDINARY, 5) is None


# ── the host's own cart is not the sellers' ─────────────────────────────────


async def test_the_host_store_is_never_asked_about_another_sellers_product() -> None:
    class Refuses:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"asked for {name}")

    check = StoreCartCheck(cast(Any, Refuses()), cast(Any, Refuses()), cast(Any, Refuses()))
    assert await check.refusals({1: 1}, RESTRICTED) == {}


# ── the picks tray ──────────────────────────────────────────────────────────

TRAY = AgentStateV1(
    product_interaction=ProductInteractionState(
        selected_product_ids=(101,), liked_product_ids=(101,)
    )
)


def test_a_pick_names_its_page_only_when_asked_to() -> None:
    for build in (build_picks, build_liked):
        [plain] = build(TRAY, [product(101)])
        [linked] = build(TRAY, [product(101)], links=True)
        assert "product_url" not in plain.model_dump(mode="json")
        assert linked.model_dump(mode="json")["product_url"] == product(101).product_url


# ── requests ────────────────────────────────────────────────────────────────

SCOPE = {"catalog_scope": "restricted", "catalog_store_ids": [FIRST, SECOND]}
BODIES: dict[type[Any], dict[str, Any]] = {
    ChatRequest: {"message": "sofas"},
    PicksRequest: {"action": {"kind": "deselect", "pick": 1}},
    FinderPickRequest: {"image_id": "a" * 32, "object_id": 1},
    VisualizeRequest: {},
    CatalogVisualizeRequest: {"items": [{"product_id": 1}], "room_photo_id": "a" * 32},
}


def _body(model: type[Any], **more: Any) -> dict[str, Any]:
    return {"session_id": "s-1", "store_id": HOST, **BODIES[model], **more}


@pytest.mark.parametrize("model", BODIES, ids=lambda m: m.__name__)
def test_a_request_carries_its_scope(model: type[Any]) -> None:
    assert model(**_body(model)).catalog_stores is None
    assert model(**_body(model, **SCOPE)).catalog_stores == (FIRST, SECOND)
    assert model(**_body(model, catalog_scope="restricted")).catalog_stores == ()


@pytest.mark.parametrize("model", BODIES, ids=lambda m: m.__name__)
@pytest.mark.parametrize(
    "scope",
    [
        {"catalog_store_ids": [FIRST]},
        {"catalog_scope": "everything"},
        {"catalog_scope": "restricted", "catalog_store_ids": [0]},
        {"catalog_scope": "restricted", "catalog_store_ids": ["x"]},
    ],
    ids=["stores-without-scope", "unknown-scope", "zero", "words"],
)
def test_a_scope_it_cannot_read_is_refused(model: type[Any], scope: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        model(**_body(model, **scope))


def test_adoption_and_browsing_carry_it_too() -> None:
    adopt = ConversationAdoptionRequest(
        store_id=HOST, from_session_id="a.1", to_session_id="b.1", **cast(Any, SCOPE)
    )
    assert adopt.catalog_stores == (FIRST, SECOND)
    assert CatalogQuery(store_id=HOST, **cast(Any, SCOPE)).catalog_stores == (FIRST, SECOND)


class _Retailers:
    def __init__(self) -> None:
        self.asked: list[tuple[int, tuple[int, ...] | None]] = []

    async def resolve(
        self, store_id: int, catalog_store_ids: tuple[int, ...] | None = None
    ) -> RetailerContext:
        self.asked.append((store_id, catalog_store_ids))
        return RetailerContext(store_id=store_id, catalog_store_ids=catalog_store_ids)


async def _call(app: FastAPI, method: str, url: str, **kwargs: Any) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        return await client.request(method, url, **kwargs)


def _app(retailers: _Retailers, *routers: Any) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    for router in routers:
        app.include_router(router, prefix="/v1")
    app.dependency_overrides[retailer_context_provider] = lambda: retailers
    return app


class _Facets:
    async def facets(self, context: RetailerContext, language: Any) -> Any:
        raise StoreNotFoundError(requested_store_id=0)  # enough: the scope was resolved

    async def browse(self, query: CatalogQuery, context: RetailerContext) -> Any:
        raise StoreNotFoundError(requested_store_id=0)


@pytest.mark.parametrize("path", ["products", "facets"])
async def test_a_query_string_repeats_the_stores(path: str) -> None:
    retailers = _Retailers()
    app = _app(retailers, catalog_router)
    app.dependency_overrides[catalog_service] = _Facets
    app.dependency_overrides[click_tracking_service] = no_click_ids
    url = f"/v1/catalog/{path}?store_id={HOST}"
    await _call(app, "GET", url)
    await _call(app, "GET", f"{url}&catalog_scope=restricted")
    await _call(
        app,
        "GET",
        f"{url}&catalog_scope=restricted&catalog_store_ids={FIRST}&catalog_store_ids={SECOND}",
    )
    assert retailers.asked == [(HOST, None), (HOST, ()), (HOST, (FIRST, SECOND))]

    refused = await _call(app, "GET", f"{url}&catalog_store_ids={FIRST}")
    assert refused.status_code == 422
    assert len(retailers.asked) == 3


FORMS = {
    "/v1/furniture-finder/photos": ("image", {"session_id": "s-1"}),
    "/v1/room-photos": ("image", {"session_id": "s-1"}),
    "/v1/speech/transcriptions": ("audio", {}),
}


@pytest.mark.parametrize("path", sorted(FORMS))
async def test_a_form_repeats_the_stores(path: str) -> None:
    from app.api.dependencies import (
        furniture_finder_service,
        room_photo_service,
        shopper_credentials,
        speech_to_text_service,
    )
    from app.api.routes.furniture_finder import router as finder_router
    from app.api.routes.speech import router as speech_router
    from app.api.routes.visualization import router as visualization_router

    class Anything:
        max_upload_bytes = 10

        async def upload(self, *_: Any, **__: Any) -> Any:
            raise StoreNotFoundError(requested_store_id=0)

        transcribe = upload

    retailers = _Retailers()
    app = _app(retailers, finder_router, visualization_router, speech_router)
    for dependency in (furniture_finder_service, room_photo_service, speech_to_text_service):
        app.dependency_overrides[dependency] = Anything
    app.dependency_overrides[shopper_credentials] = lambda: None
    field, fields = FORMS[path]

    async def send(**more: Any) -> Any:
        return await _call(
            app,
            "POST",
            path,
            data={"store_id": str(HOST), **fields, **more},
            files={field: ("a", b"x")},
        )

    await send()
    await send(catalog_scope="restricted")
    await send(catalog_scope="restricted", catalog_store_ids=[str(FIRST), str(SECOND)])
    assert retailers.asked == [(HOST, None), (HOST, ()), (HOST, (FIRST, SECOND))]
    assert (await send(catalog_store_ids=[str(FIRST)])).status_code == 422


async def test_every_route_hands_its_scope_to_the_resolver() -> None:
    """A route that forgot would answer from the host store."""
    from app.api.routes import (
        catalog,
        chat,
        furniture_finder,
        picks,
        sessions,
        speech,
        visualization,
    )

    for module in (catalog, chat, furniture_finder, picks, sessions, speech, visualization):
        source = inspect.getsource(module)
        assert source.count("retailers.resolve(") == source.count("catalog_stores)"), module


# ── which product each card is ──────────────────────────────────────────────


PAGE = "https://shared.test/sofa?color=blue"


def _stored(product_id: int, store_id: int) -> SimpleNamespace:
    """A catalog row whose page another store lists as well."""
    nothing = dict.fromkeys(core_product.c.keys())
    return SimpleNamespace(
        **nothing
        | {
            "id": product_id,
            "uuid": UUID(int=product_id),
            "store_id": store_id,
            "name_english": "Sofa",
            "name_arabic": "",
            "price_amount": Decimal(100),
            "price_unit": "SAR",
            "image_url": "https://x.test/i.jpg",
            "product_url": PAGE,
            "is_active": True,
        }
    )


READS = {
    "get_by_ids": lambda repo, ctx: repo.get_by_ids([101, 102], ctx),
    "search": lambda repo, ctx: repo.search(
        ProductSearchRequest(commerce_category="seating"), ctx, limit=5
    ),
    "browse": lambda repo, ctx: repo.browse(CatalogFilter(), ctx, offset=0, limit=5),
}


@pytest.mark.parametrize("read", READS)
async def test_two_sellers_products_on_one_page_stay_two_products(read: str) -> None:
    session = RecordingSession([_stored(101, FIRST), _stored(102, SECOND)])
    found = await READS[read](_repository(session), RESTRICTED)
    assert [p.product_url for p in found] == [
        tracking_url(PAGE, str(UUID(int=101))),
        tracking_url(PAGE, str(UUID(int=102))),
    ]


@pytest.mark.parametrize("read", READS)
async def test_an_ordinary_read_leaves_the_page_as_stored(read: str) -> None:
    session = RecordingSession([_stored(101, HOST)])
    [found] = await READS[read](_repository(session), ORDINARY)
    assert found.product_url == PAGE


async def test_a_restricted_answer_is_never_told_its_products_by_page() -> None:
    """A page two sellers share would name the first one's product on both."""
    source = FakeClickIds({PAGE: str(UUID(int=101))})
    picks = PicksResponse(
        session_id="s-1",
        session_revision=1,
        picks=build_picks(TRAY, [product(101)], links=True),
    )
    assert await ClickTrackingService(source).attach(picks, RESTRICTED) is picks
    assert source.lookups == []


@pytest.mark.parametrize("restricted", [True, False])
async def test_only_a_restricted_tray_carries_each_picks_page(restricted: bool) -> None:
    class Runtime:
        async def apply(self, request: PicksRequest, context: RetailerContext) -> PicksResponse:
            picks = build_picks(TRAY, [product(101)], links=context.restricted)
            return PicksResponse(session_id="s-1", session_revision=1, picks=picks)

    app = _app(_Retailers(), picks_router)
    app.dependency_overrides[picks_runtime] = Runtime

    answer = await _call(
        app, "POST", "/v1/picks", json=_body(PicksRequest, **(SCOPE if restricted else {}))
    )
    [pick] = answer.json()["picks"]
    assert pick.get("product_url") == (product(101).product_url if restricted else None)


def test_a_photo_match_is_the_product_the_platform_checked() -> None:
    """Search ids and pages can belong to two sellers; the checked id cannot."""
    matches = [
        ZoryMatch("shared", PAGE, 0.9, product_id=102),
        ZoryMatch("shared", PAGE, 0.8, product_id=101),
        ZoryMatch("shared", PAGE, 0.7, product_id=102),
        ZoryMatch("shared", PAGE, 0.6),
    ]
    assert checked_order(matches) == [102, 101]


@pytest.mark.parametrize(("sent", "read"), [(7, 7), (None, None), ("7", None), (True, None)])
def test_the_platforms_product_id_is_read_from_a_match(sent: object, read: int | None) -> None:
    match = _match({"id": "v", "score": 0.5, "metadata": {"product_id": sent}})
    assert match is not None and match.product_id == read


# ── saying so ───────────────────────────────────────────────────────────────


async def test_the_service_says_it_can_be_restricted(settings: Any) -> None:
    answer = await _call(create_app(settings), "GET", "/v1/capabilities")
    assert answer.status_code == 200
    assert answer.json() == {"capabilities": ["restricted_catalog_v1"]}
