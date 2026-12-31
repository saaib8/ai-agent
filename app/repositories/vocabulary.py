"""The vocabulary, read from the database - values, never products.

`VocabularyRepository.tables` reads the families, the kinds filed under each,
the colours, styles and materials, each with its Arabic name, and the values
still waiting for one (`vocabulary_pending`) - the backend's tables and nothing
else, never the products (`app/taxonomy/tables.py`, CLAUDE.md 6.2, 12.4, 14.1).

It is not scoped to a store, on purpose: they build the vocabulary
the agents may use and return no product, price or count. Which values a store
carries for a kind is read per store, from its shelf
(`ProductRepository.catalog_overview`), and that is all an agent is offered.

One read goes beyond the tables (`observed_types`): the family and type pairs
live products carry that no table names - kinds the pipeline filed a product
under because none of the families could hold it (a pen, a drill). Names only,
across every store, never a product, price or count.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.catalog_schema import product_features_readable
from app.db.tables import (
    commerce_category,
    commerce_subcategory,
    core_product,
    product_attribute,
    product_attribute_option,
    product_attribute_value,
    vocabulary_pending,
)
from app.taxonomy.features import FeatureOptionRow, FeatureRow
from app.taxonomy.tables import (
    FAMILY_OF_KIND,
    WAITING_TYPE,
    FamilyRow,
    KindRow,
    ObservedRow,
    ValueRow,
    VocabularyTables,
    WaitingRow,
)


class VocabularyRepository:
    def __init__(
        self, session: AsyncSession, *, observed_limit: int = 0, features: bool | None = False
    ) -> None:
        self._session = session
        self._features = features
        """Whether to read product features (`products.features_enabled`);
        None reads them where the database has them."""
        self._observed_limit = observed_limit
        """How many types to read from the products beyond the tables (none at 0)."""

    async def tables(self) -> VocabularyTables:
        """Every row, oldest first, and the values products carry - with up to
        `observed_limit` types read from the products (none at 0)."""
        families = (
            await self._session.execute(
                select(
                    commerce_category.c.id,
                    commerce_category.c.name,
                    commerce_category.c.name_arabic,
                ).order_by(commerce_category.c.id)
            )
        ).all()
        family_of = {row.id: row.name for row in families}
        kinds = (
            await self._session.execute(
                select(
                    commerce_subcategory.c.name,
                    commerce_subcategory.c.name_arabic,
                    commerce_subcategory.c.category_id,
                ).order_by(commerce_subcategory.c.id)
            )
        ).all()
        values = (
            await self._session.execute(
                select(
                    product_attribute_value.c.kind,
                    product_attribute_value.c.name,
                    product_attribute_value.c.name_arabic,
                )
                .where(product_attribute_value.c.kind.in_(tuple(FAMILY_OF_KIND)))
                .order_by(product_attribute_value.c.id)
            )
        ).all()
        waiting = (
            await self._session.execute(
                select(
                    vocabulary_pending.c.kind,
                    vocabulary_pending.c.name,
                    vocabulary_pending.c.category,
                ).order_by(vocabulary_pending.c.id)
            )
        ).all()
        named = {r.name for r in kinds} | {r.name for r in waiting if r.kind == WAITING_TYPE}
        limit = self._observed_limit
        observed = await self.observed_types(named, limit) if limit > 0 else ()
        return VocabularyTables(
            families=tuple(FamilyRow(name=r.name, arabic=r.name_arabic or "") for r in families),
            kinds=tuple(
                KindRow(
                    name=r.name,
                    family=family_of.get(r.category_id),
                    arabic=r.name_arabic or "",
                )
                for r in kinds
            ),
            values=tuple(
                ValueRow(kind=r.kind, name=r.name, arabic=r.name_arabic or "") for r in values
            ),
            waiting=tuple(
                WaitingRow(kind=r.kind, name=r.name, family=r.category or "") for r in waiting
            ),
            observed=observed,
            features=await self.features() if await self._reads_features() else (),
        )

    async def _reads_features(self) -> bool:
        if self._features is None:
            return await product_features_readable(await self._session.connection())
        return self._features

    async def features(self) -> tuple[FeatureRow, ...]:
        """Every product type's features with their values, oldest first. The
        pipeline's counts are not read, so a recount alone changes nothing."""
        options: dict[int, list[FeatureOptionRow]] = {}
        for row in await self._session.execute(
            select(
                product_attribute_option.c.attribute_id,
                product_attribute_option.c.value,
                product_attribute_option.c.name_arabic,
            ).order_by(product_attribute_option.c.id)
        ):
            options.setdefault(row.attribute_id, []).append(
                FeatureOptionRow(value=row.value, arabic=row.name_arabic or "")
            )
        rows = await self._session.execute(
            select(
                product_attribute.c.id,
                product_attribute.c.subcategory,
                product_attribute.c.name,
                product_attribute.c.name_arabic,
                product_attribute.c.kind,
                product_attribute.c.is_filter,
            ).order_by(product_attribute.c.id)
        )
        return tuple(
            FeatureRow(
                kind=row.subcategory,
                name=row.name,
                type=row.kind,
                arabic=row.name_arabic or "",
                is_filter=row.is_filter,
                options=tuple(options.get(row.id, ())),
            )
            for row in rows
        )

    async def observed_types(self, named: set[str], limit: int) -> tuple[ObservedRow, ...]:
        """The family and type pairs live products carry whose type no table
        names: the most stocked `limit` of them, sorted, so the vocabulary's
        version changes only when such a pair comes or goes. Whether a pair is
        usable (a slug, not "other") is decided when the vocabulary is built."""
        family = func.lower(func.trim(core_product.c.commerce_category))
        kind = func.lower(func.trim(core_product.c.commerce_subcategory))
        rows = (
            await self._session.execute(
                select(family.label("family"), kind.label("kind"))
                .where(
                    core_product.c.is_active.is_(True),
                    core_product.c.commerce_category.isnot(None),
                    core_product.c.commerce_subcategory.isnot(None),
                    func.trim(core_product.c.commerce_category) != "",
                    func.trim(core_product.c.commerce_subcategory) != "",
                )
                .group_by(family, kind)
                .order_by(func.count().desc(), family, kind)
            )
        ).all()
        found: list[ObservedRow] = []
        for row in rows:
            if row.kind in named:
                continue
            found.append(ObservedRow(family=row.family, kind=row.kind))
            if len(found) >= limit:
                break
        return tuple(sorted(found, key=lambda r: (r.family, r.kind)))
