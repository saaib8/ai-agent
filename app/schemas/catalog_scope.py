"""Which stores' products a request may show, as the platform's gateway says it.

An ordinary request names only its store and is answered from that store. One
agent may also stand for several merchants: the gateway then sends
`catalog_scope=restricted` with every store it authorised, and `store_id` stays
the host - the conversation, its settings and its support - whose own products
are shown only when it is listed too (CLAUDE.md 8).

Saying restricted and listing no store means no products. A list without the
word is refused rather than ignored: ignoring it would answer from the host.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

CatalogScopeName = Literal["restricted"]
CatalogStoreId = Annotated[int, Field(ge=1)]

MAX_CATALOG_STORES = 1000
"""Bounds one request; far more than any one agent stands for."""

RESTRICTED_CATALOG_CAPABILITY = "restricted_catalog_v1"
"""What `GET /v1/capabilities` says while every route that shows products
honours the fields below. The gateway sends no restricted request without it."""


class CatalogScoped(BaseModel):
    """The scope fields, for every request that can show products."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    catalog_scope: CatalogScopeName | None = None
    catalog_store_ids: tuple[CatalogStoreId, ...] = Field(default=(), max_length=MAX_CATALOG_STORES)

    @model_validator(mode="after")
    def _stores_need_their_scope(self) -> Self:
        if self.catalog_store_ids and self.catalog_scope is None:
            raise ValueError("catalog_store_ids needs catalog_scope=restricted")
        return self

    @property
    def catalog_stores(self) -> tuple[int, ...] | None:
        """The stores to answer from, or None for the request's own store."""
        return None if self.catalog_scope is None else self.catalog_store_ids
