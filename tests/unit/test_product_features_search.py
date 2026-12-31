"""Features in a search: a must-have filters, a wish orders, and nothing
listed is said and answered with the closest (CLAUDE.md 39)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from app.repositories.products import ProductRepository
from app.schemas.discovery import ProductSearchRequest
from app.schemas.product import EligibleProduct
from app.schemas.query import RankingLean, ResolvedSearch
from app.schemas.relaxation import (
    AttributeRelaxationChange,
    RelaxableField,
    RelaxedCandidate,
    SetAsideField,
)
from app.schemas.retailer import RetailerContext
from app.taxonomy.features import FeatureValues
from sqlalchemy.dialects import postgresql

from tests.unit.test_controlled_search import _service as controlled
from tests.unit.test_semantic_ranking import _rank
from tests.unit.test_semantic_ranking import _service as ranking

CONTEXT = RetailerContext(store_id=50)
STORAGE = FeatureValues(name="storage", values=(True,))
TUFTED = FeatureValues(name="headboard_type", values=("tufted",))
PANEL = FeatureValues(name="headboard_type", values=("panel",))


def _beds(**more: Any) -> ProductSearchRequest:
    return ProductSearchRequest(commerce_category="bedroom", commerce_subcategory="bed", **more)


class _Session:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    async def execute(self, statement: Any) -> Any:
        self.statements.append(statement)

        class _Rows:
            def all(self) -> list[Any]:
                return []

            def __iter__(self) -> Any:
                return iter(())

        return _Rows()


async def _sql(request: ProductSearchRequest, *, on: bool) -> tuple[str, list[Any]]:
    session = _Session()
    repository = ProductRepository(cast(Any, session), features=on)
    await repository.search_eligible_pool(request, CONTEXT)
    compiled = session.statements[0].compile(dialect=postgresql.dialect())  # type: ignore[no-untyped-call]
    return str(compiled), list(compiled.params.values())


# ── the query ───────────────────────────────────────────────────────────────


async def test_off_the_column_is_never_asked_for() -> None:
    sql, _ = await _sql(_beds(), on=False)

    assert "core_product.attributes" not in sql


async def test_a_must_have_matches_one_value_or_a_list_of_them() -> None:
    sql, params = await _sql(_beds(features=(STORAGE,)), on=True)

    assert sql.count("core_product.attributes @>") == 2
    assert {"storage": True} in params
    assert {"storage": [True]} in params


async def test_each_must_have_is_its_own_condition() -> None:
    either = FeatureValues(name="headboard_type", values=("panel", "tufted"))

    sql, _ = await _sql(_beds(features=(either, STORAGE)), on=True)

    where = sql.split("WHERE", 1)[1]
    assert where.count("@>") == 6
    assert where.count(" OR ") == 4, "values are alternatives; features are not"


def test_a_request_without_features_is_stored_as_before() -> None:
    assert "features" not in _beds().model_dump()
    assert "features" not in _beds().applied_filters()
    assert "features" in _beds(features=(STORAGE,)).applied_filters()


# ── a wish only orders ──────────────────────────────────────────────────────


def _bed(product_id: int, *features: FeatureValues, depth: int = 0) -> RelaxedCandidate:
    return RelaxedCandidate(
        product=EligibleProduct(
            product_id=product_id, price_amount=Decimal(1000), features=features
        ),
        relaxation_depth=depth,
    )


async def test_a_wish_puts_matches_first_then_the_unlisted_and_hides_nothing() -> None:
    service, _, _ = ranking({1: 0.9, 2: 0.8, 3: 0.1})
    resolved = ResolvedSearch(
        request=_beds(), semantic_text="cosy", lean=RankingLean(features_wanted=(TUFTED,))
    )

    result = await _rank(service, [_bed(1, PANEL), _bed(2), _bed(3, TUFTED)], resolved)

    assert result.product_ids == (3, 2, 1)


async def test_an_exact_match_still_leads_a_widened_one_with_the_wish() -> None:
    service, _, _ = ranking({1: 0.1, 2: 0.9})
    resolved = ResolvedSearch(request=_beds(), lean=RankingLean(features_wanted=(TUFTED,)))

    result = await _rank(service, [_bed(2, TUFTED, depth=1), _bed(1)], resolved)

    assert result.product_ids == (1, 2)


# ── nothing listed with it ──────────────────────────────────────────────────


async def test_one_listed_with_it_is_enough_and_nothing_is_lifted() -> None:
    service, discovery = controlled([[7]])

    result = await service.search(ResolvedSearch(request=_beds(features=(STORAGE,))), CONTEXT)

    assert all(call["request"].features == (STORAGE,) for call in discovery.calls)
    assert [c.product.product_id for c in result.candidates] == [7]


async def test_none_listed_shows_the_closest_and_records_that_none_was() -> None:
    service, discovery = controlled([[], [1, 2]])

    result = await service.search(ResolvedSearch(request=_beds(features=(STORAGE,))), CONTEXT)

    assert discovery.calls[1]["request"].features == ()
    assert [c.product.product_id for c in result.candidates] == [1, 2]
    (change,) = result.attempts[-1].changes
    assert isinstance(change, AttributeRelaxationChange)
    assert change.field is RelaxableField.FEATURE
    assert change.required == ("storage: yes",)


async def test_a_strict_colour_is_kept_when_lifting_the_feature_is_enough() -> None:
    service, discovery = controlled([[], [1]])

    await service.search(
        ResolvedSearch(request=_beds(features=(STORAGE,), colors_any_of=("Beige",))), CONTEXT
    )

    assert len(discovery.calls) == 2
    assert discovery.calls[1]["request"].colors_any_of == ("Beige",)


async def test_a_dead_end_says_what_setting_the_feature_aside_would_find() -> None:
    # Everything empty until the counts of what each requirement alone hides.
    service, _ = controlled([[]] * 3 + [[1, 2]] * 5)

    result = await service.search(
        ResolvedSearch(request=_beds(features=(STORAGE,), colors_any_of=("Beige",))),
        CONTEXT,
        explain_empty=True,
    )

    assert not result.candidates
    assert SetAsideField.FEATURE in {option.field for option in result.set_aside}
