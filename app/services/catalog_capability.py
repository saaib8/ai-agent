"""What the active retailer can actually supply.

Three things that are easy to confuse and must never be conflated
(CLAUDE.md 9.1):

* the **global taxonomy** - every product type ZORY understands, from the
  registry, independent of any retailer;
* **retailer capability** - what this store's live catalog contains, which is
  what this service answers;
* **availability for a constrained search** - whether anything survives a price
  or colour filter, which only a search can answer.

A design specialist that plans around types the retailer does not stock
produces a room nobody can buy, which is worse than no plan. So this runs
before planning, never after.

Deterministic: one scoped query and a registry check. No model, no cache.
"""

from __future__ import annotations

import re

from app.core.config import SizeSettings
from app.core.logging import get_logger
from app.repositories.catalog_cache import OverviewCache
from app.repositories.products import CatalogOverviewRow, ProductRepository
from app.schemas.catalog_overview import (
    CatalogOverview,
    SeatingSpread,
    SideSpread,
    SizeSpread,
    SubcategoryShelf,
)
from app.schemas.retailer import (
    RetailerCatalogCapabilities,
    RetailerCatalogCapability,
    RetailerContext,
)
from app.taxonomy.features import NO_FEATURES, ProductFeatures
from app.taxonomy.registry import CommerceTaxonomy
from app.taxonomy.seating import SeatingSemantics

logger = get_logger(__name__)

_CURRENCY_CODE = re.compile(r"\A[A-Z]{3}\Z")
"""A clean, ISO-4217-shaped currency code. Deliberately strict: it is what
separates a store that names its currency ("SAR") from one whose `price_unit`
column holds Arabic nouns, numbers or "test" (CLAUDE.md, R3)."""


class CatalogCapabilityService:
    """Live catalog -> the product types a planner may rely on."""

    def __init__(
        self,
        repository: ProductRepository,
        taxonomy: CommerceTaxonomy,
        seating: SeatingSemantics,
        size: SizeSettings | None = None,
        cache: OverviewCache | None = None,
        *,
        features: ProductFeatures = NO_FEATURES,
    ) -> None:
        self._repository = repository
        self._cache = cache
        self._features = features
        self._taxonomy = taxonomy
        self._seating = seating
        self._size = size or SizeSettings()

    async def capabilities(self, context: RetailerContext) -> RetailerCatalogCapabilities:
        """What this retailer stocks, in approved vocabulary only.

        A stored pair the registry does not approve is dropped and logged, not
        surfaced: a stale or mistaken classification must not become a
        capability claim a plan is then built on (CLAUDE.md 14.3). Dropping it
        is safe in the direction that matters - the planner proposes less, not
        something that cannot be bought.
        """
        types = await self._repository.supported_commerce_types(context)
        approved: list[RetailerCatalogCapability] = []
        rejected: list[str] = []

        for category, subcategory, active_count in types:
            if self._is_approved(category, subcategory):
                approved.append(
                    RetailerCatalogCapability(
                        commerce_category=category,
                        commerce_subcategory=subcategory,
                        active_product_count=active_count,
                    )
                )
            else:
                rejected.append(f"{category}/{subcategory}")

        if rejected:
            logger.warning(
                "catalog_capability_unapproved_pairs",
                store_id=context.store_id,
                rejected=rejected,
            )
        logger.info(
            "catalog_capabilities_resolved",
            store_id=context.store_id,
            taxonomy_version=self._taxonomy.version,
            supported_count=len(approved),
            rejected_count=len(rejected),
        )
        return RetailerCatalogCapabilities(capabilities=tuple(approved))

    async def overview(self, context: RetailerContext) -> CatalogOverview:
        """The store's shelf as the agent reads it before deciding a move.

        The richer companion to :meth:`capabilities`, under the same
        approved-vocabulary discipline: a pair the registry does not approve is
        dropped and logged, never surfaced as a capability a move is then built
        on (CLAUDE.md 14.3). It carries the seat ceilings, price bands and
        palettes a salesperson reasons with - so the agent can compose a bundle
        when no single piece fits, or offer the nearest type when the exact one
        is absent, instead of running a search that comes back empty.

        Held briefly in Redis when a cache is given (`catalog.overview_ttl_s`),
        keyed by store and taxonomy version, so the shelf, every colour check
        and every room build in a turn read one scan (CLAUDE.md 9).
        """
        version = f"{self._version}{context.catalog_key}"
        if self._cache is not None:
            cached = await self._cache.load(context.store_id, version)
            if cached is not None:
                return cached
        overview = await self._scan(context)
        if self._cache is not None:
            await self._cache.save(overview, version)
        return overview

    async def _scan(self, context: RetailerContext) -> CatalogOverview:
        rows = await self._repository.catalog_overview(context, size=self._size)
        listed = (
            await self._repository.features_by_kind(
                context,
                {
                    kind: names
                    for row in rows
                    if (kind := row.commerce_subcategory) is not None
                    and (names := frozenset(f.name for f in self._features.of(kind) if f.is_filter))
                },
            )
            if self._features
            else {}
        )
        shelves: list[SubcategoryShelf] = []
        units: set[str] = set()
        rejected: list[str] = []

        for row in rows:
            if not self._is_approved(row.commerce_category, row.commerce_subcategory):
                rejected.append(f"{row.commerce_category}/{row.commerce_subcategory}")
                continue
            implied = self._seating.implied_capacity(row.commerce_subcategory)
            shelf = _shelf_from_row(row, implied, self._size)
            features = listed.get(row.commerce_subcategory or "", ())
            shelves.append(shelf.model_copy(update={"features": features}) if features else shelf)
            units.update(row.price_units)

        if rejected:
            logger.warning(
                "catalog_overview_unapproved_pairs",
                store_id=context.store_id,
                rejected=rejected,
            )
        logger.info(
            "catalog_overview_resolved",
            store_id=context.store_id,
            taxonomy_version=self._taxonomy.version,
            shelf_count=len(shelves),
            rejected_count=len(rejected),
        )
        return CatalogOverview(
            store_id=context.store_id,
            currency=_single_currency(units),
            shelves=tuple(shelves),
        )

    @property
    def _version(self) -> str:
        """What a cached summary was built under: the vocabulary, the reviewed
        seat counts and the size rule - a change to any one is a new summary."""
        size = self._size
        rule = f"{size.min_measured}-{size.long_and_shallow_share}"
        return f"{self._taxonomy.version}.{self._seating.version}.{rule}.{_SHAPE}"

    def _is_approved(self, category: str, subcategory: str | None) -> bool:
        if subcategory is None:
            return self._taxonomy.is_category(category)
        return self._taxonomy.is_pair(category, subcategory)


_SHAPE = "seat-counts.price-band.by-stock.sizes"
"""What the summary holds beyond its registries: a summary cached before seat
counts were recorded is rebuilt rather than read without them."""


def _shelf_from_row(
    row: CatalogOverviewRow, implied_seats: int | None, size: SizeSettings
) -> SubcategoryShelf:
    """One aggregation row as an agent-facing shelf.

    A seating spread is attached only when the catalog actually recorded seat
    counts for the type; where every piece has a NULL capacity the shelf carries
    no spread, which is the honest "unverified" rather than a zero (CLAUDE.md 6.2).
    ``implied_seats`` is the reviewed default from the seating registry, kept
    beside the spread rather than folded into it - the two are different kinds of
    knowledge and a reply must not present the reviewed default as confirmed.
    """
    seating: SeatingSpread | None = None
    if row.seat_known > 0 and row.seat_minimum is not None and row.seat_maximum is not None:
        seating = SeatingSpread(
            known_count=row.seat_known,
            minimum=row.seat_minimum,
            maximum=row.seat_maximum,
            counts=row.seat_counts,
        )
    return SubcategoryShelf(
        commerce_category=row.commerce_category,
        commerce_subcategory=row.commerce_subcategory,
        active_count=row.active_count,
        price_minimum=row.price_minimum,
        price_maximum=row.price_maximum,
        price_low=row.price_low,
        price_typical=row.price_typical,
        seating=seating,
        implied_seats=implied_seats,
        colours=row.colours,
        styles=row.styles,
        materials=row.materials,
        long_and_shallow=(
            row.planar_measured >= size.min_measured
            and row.planar_elongated >= row.planar_measured * size.long_and_shallow_share
        ),
        floor_sizes=_spread(row, "floor"),
        face_sizes=_spread(row, "face"),
    )


def _spread(row: CatalogOverviewRow, plane: str) -> SizeSpread | None:
    """A kind's two sides on the floor or, read flat, its face - each where
    at least one piece lists it."""
    longer, shorter = _side(row, f"{plane}_long"), _side(row, f"{plane}_short")
    if longer is None and shorter is None:
        return None
    return SizeSpread(longer=longer, shorter=shorter)


def _side(row: CatalogOverviewRow, name: str) -> SideSpread | None:
    measured, low, high = row.sides.get(name, (0, None, None))
    if measured < 1 or low is None or high is None or low <= 0 or low > high:
        return None
    return SideSpread(measured=measured, low_cm=low, high_cm=high)


def _single_currency(units: set[str]) -> str | None:
    """One clean currency, or None.

    A store whose ``price_unit`` column names exactly one ISO-shaped code is
    taken at its word; a mixed or junk column yields None rather than a guess
    (CLAUDE.md 21, R3). This is the deterministic answer to the G2 gap - derive
    the currency when it is unambiguous, ask otherwise.
    """
    if len(units) != 1:
        return None
    (unit,) = units
    return unit if _CURRENCY_CODE.fullmatch(unit) else None
