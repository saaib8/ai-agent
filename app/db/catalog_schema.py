"""Verifies the live catalog has the commerce columns this service requires.

Checked once at startup. A reachable catalog that is missing a required column
is a deployment error and fails startup loudly, rather than degrading into
queries that silently return nothing.

The product data columns (``PRODUCT_DATA_COLUMNS``) are checked the same way,
so the deploy order matters: Django's migrations that add them go first, and
rolling them back takes this service down with them. A database copied from
before them (a staging copy, a local dump) needs migrating before it is used.
The store's support columns are checked only where the support agent reads them.
"""

from __future__ import annotations

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.exceptions import CatalogSchemaError
from app.db.tables import (
    PRODUCT_DATA_COLUMNS,
    PRODUCT_FEATURE_COLUMNS,
    REQUIRED_COMMERCE_COLUMNS,
    SUPPORT_CONTACT_COLUMNS,
    core_product,
    core_store,
)

_COLUMN_PRESENCE = text(
    """
    SELECT column_name
    FROM information_schema.columns
    WHERE table_name = :table_name
      AND column_name IN :column_names
    """
).bindparams(bindparam("column_names", expanding=True))


async def present_commerce_columns(connection: AsyncConnection) -> frozenset[str]:
    """The subset of :data:`REQUIRED_COMMERCE_COLUMNS` the live table has."""
    result = await connection.execute(
        _COLUMN_PRESENCE,
        {
            "table_name": core_product.name,
            "column_names": sorted(REQUIRED_COMMERCE_COLUMNS),
        },
    )
    return frozenset(row[0] for row in result)


async def verify_commerce_schema(connection: AsyncConnection) -> None:
    """Raise :class:`CatalogSchemaError` if a required commerce column is absent."""
    missing = REQUIRED_COMMERCE_COLUMNS - await present_commerce_columns(connection)
    if missing:
        raise CatalogSchemaError(
            detail=(
                f"{core_product.name} is missing required column(s): "
                f"{', '.join(sorted(missing))}. The Django catalog migration "
                f"has probably not been applied to this database."
            ),
            missing_columns=sorted(missing),
        )


async def verify_product_data_schema(connection: AsyncConnection) -> None:
    """Raise :class:`CatalogSchemaError` if a product data column is absent."""
    result = await connection.execute(
        _COLUMN_PRESENCE,
        {"table_name": core_product.name, "column_names": sorted(PRODUCT_DATA_COLUMNS)},
    )
    missing = PRODUCT_DATA_COLUMNS - frozenset(row[0] for row in result)
    if missing:
        raise CatalogSchemaError(
            detail=(
                f"{core_product.name} is missing product data column(s): "
                f"{', '.join(sorted(missing))}. The Django catalog migration "
                f"has probably not been applied to this database."
            ),
            missing_columns=sorted(missing),
        )


async def verify_support_schema(connection: AsyncConnection) -> None:
    """Raise :class:`CatalogSchemaError` if the store's support columns are absent."""
    result = await connection.execute(
        _COLUMN_PRESENCE,
        {"table_name": core_store.name, "column_names": sorted(SUPPORT_CONTACT_COLUMNS)},
    )
    missing = SUPPORT_CONTACT_COLUMNS - frozenset(row[0] for row in result)
    if missing:
        raise CatalogSchemaError(
            detail=(
                f"{core_store.name} is missing support column(s): "
                f"{', '.join(sorted(missing))}. The platform's store support "
                f"migration has probably not been applied to this database, or "
                f"customer_agent.support_agent was switched on too early."
            ),
            missing_columns=sorted(missing),
        )


async def _missing_feature_columns(connection: AsyncConnection, table: str) -> frozenset[str]:
    columns = PRODUCT_FEATURE_COLUMNS[table]
    result = await connection.execute(
        _COLUMN_PRESENCE, {"table_name": table, "column_names": sorted(columns)}
    )
    return columns - frozenset(row[0] for row in result)


async def product_features_readable(connection: AsyncConnection) -> bool:
    """Whether the database has everything product features read, and this
    service may read it."""
    for table in PRODUCT_FEATURE_COLUMNS:
        if await _missing_feature_columns(connection, table):
            return False
    return True


async def verify_product_features_schema(connection: AsyncConnection) -> None:
    """Raise :class:`CatalogSchemaError` if product features are switched on and
    the database lacks what they read - or this service may not read it, which
    `information_schema` reports the same way."""
    for table in PRODUCT_FEATURE_COLUMNS:
        missing = await _missing_feature_columns(connection, table)
        if missing:
            raise CatalogSchemaError(
                detail=(
                    f"{table} is missing column(s), or this service may not read them: "
                    f"{', '.join(sorted(missing))}. The Django product attributes migration "
                    f"has probably not been applied to this database, or "
                    f"products.features_enabled was switched on too early."
                ),
                missing_columns=sorted(missing),
            )
