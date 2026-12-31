"""The features products carry beyond colour, style and material: a sofa's shape,
a bed's headboard, whether a table extends (CLAUDE.md 39).

The product-data pipeline finds them on products and keeps them in the database
(`product_attribute`, `product_attribute_option`), per product type, each with
its Arabic name. Nothing here lists one: a new feature or value is live as soon
as its row is read, like the rest of the vocabulary (CLAUDE.md 14.1).

A product with no value for a feature is *not listed* - never "no".
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.core.numbers import parse_stated_decimal
from app.taxonomy.attributes import spelling_key

type FeatureValue = bool | int | float | str
"""One value as products store it."""


class FeatureType(StrEnum):
    ENUM = "enum"
    BOOLEAN = "boolean"
    NUMBER = "number"


class FeatureOptionRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: str
    arabic: str = ""


class FeatureRow(BaseModel):
    """One `product_attribute` row with its options, as read."""

    model_config = ConfigDict(frozen=True)

    kind: str
    """The product type it belongs to, as products store it."""
    name: str
    type: str
    arabic: str = ""
    is_filter: bool = False
    options: tuple[FeatureOptionRow, ...] = ()


class FeatureValues(BaseModel):
    """A feature and values of it: on a product, all it has; in a search, any
    of them satisfies."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    values: tuple[FeatureValue, ...] = Field(min_length=1)

    def said(self) -> str:
        """In plain words: "headboard type: tufted", "storage: yes"."""
        return f"{self.name.replace('_', ' ')}: {', '.join(value_words(v) for v in self.values)}"


def value_words(value: FeatureValue) -> str:
    if isinstance(value, bool):
        return YES if value else NO
    return value if isinstance(value, str) else f"{value:g}"


def parse_features(stored: object) -> tuple[FeatureValues, ...]:
    """A product's stored features (`core_product.attributes`), by name. Stored
    data is trusted for its content, never its shape: what is not a name with
    plain values is left out."""
    if not isinstance(stored, Mapping):
        return ()
    found: list[FeatureValues] = []
    for name in sorted(k for k in stored if isinstance(k, str) and k):
        raw = stored[name]
        values = tuple(v for v in (raw if isinstance(raw, list) else [raw]) if _plain(v))
        if values:
            found.append(FeatureValues(name=name, values=values))
    return tuple(found)


def ordered_by_stock(counts: dict[str, Counter[FeatureValue]]) -> tuple[FeatureValues, ...]:
    """The most listed feature first, each value the most stocked first."""
    names = sorted(counts, key=lambda n: (-counts[n].total(), n))
    return tuple(
        FeatureValues(
            name=name,
            values=tuple(
                sorted(counts[name], key=lambda v, c=counts[name]: (-c[v], value_words(v)))  # type: ignore[misc]
            ),
        )
        for name in names
    )


def _plain(value: object) -> bool:
    return isinstance(value, bool | int | float) or (isinstance(value, str) and bool(value.strip()))


YES, NO = "yes", "no"
_YES = frozenset({"yes", "true", "with", "y", "1"})
_NO = frozenset({"no", "false", "without", "n", "0"})


@dataclass(frozen=True, slots=True)
class ProductFeature:
    name: str
    type: FeatureType
    arabic: str | None = None
    is_filter: bool = False
    """Common enough, with few enough values, to ask about and to offer."""
    options: Mapping[str, str | None] = field(default_factory=dict)
    """An enum's values, each with its Arabic name."""

    def stored(self, said: str) -> tuple[FeatureValue, ...]:
        """The stored values these words name, or none. Spelling only - every
        stored spelling of it, since products may carry either ("l-shape",
        "l shape"), and its stored Arabic name, which is what a tapped Arabic
        chip sends - never one word mapped onto another."""
        key = spelling_key(said)
        if self.type is FeatureType.BOOLEAN:
            return (True,) if key in _YES else (False,) if key in _NO else ()
        if self.type is FeatureType.NUMBER:
            try:
                number = parse_stated_decimal(said)
            except ValueError:
                return ()
            return (int(number) if number == number.to_integral_value() else float(number),)
        return tuple(
            value
            for value, arabic in self.options.items()
            if key == spelling_key(value) or (arabic and key == spelling_key(arabic))
        )

    def arabic_value(self, value: FeatureValue) -> str | None:
        return self.options.get(value) if isinstance(value, str) else None


class ProductFeatures:
    """Immutable view of every product type's features."""

    def __init__(self, by_kind: Mapping[str, Mapping[str, ProductFeature]] | None = None) -> None:
        self._by_kind = {kind: dict(found) for kind, found in (by_kind or {}).items()}

    def __bool__(self) -> bool:
        return bool(self._by_kind)

    def __len__(self) -> int:
        return sum(len(found) for found in self._by_kind.values())

    def of(self, kind: str | None) -> tuple[ProductFeature, ...]:
        """The features of one product type, in table order."""
        return tuple(self._by_kind.get(kind, {}).values()) if kind else ()

    def find(self, kind: str | None, name: str) -> ProductFeature | None:
        """The type's feature this name spells, or None."""
        key = spelling_key(name)
        return next((f for f in self.of(kind) if spelling_key(f.name) == key), None)


NO_FEATURES = ProductFeatures()


def build_features(rows: Iterable[FeatureRow], skipped: list[str]) -> ProductFeatures:
    """The features from their rows. A row that cannot be used is left out and
    logged, never a reason to stop."""
    by_kind: dict[str, dict[str, ProductFeature]] = {}
    for row in rows:
        kind, name = row.kind.strip(), row.name.strip()
        if not kind or not name or name in by_kind.get(kind, {}):
            continue
        if row.type not in tuple(FeatureType):
            skipped.append(f"feature {kind}/{name}: {row.type!r} is not a known type")
            continue
        by_kind.setdefault(kind, {})[name] = ProductFeature(
            name=name,
            type=FeatureType(row.type),
            arabic=row.arabic.strip() or None,
            is_filter=row.is_filter,
            options={
                option.value: option.arabic.strip() or None
                for option in row.options
                if option.value.strip()
            },
        )
    return ProductFeatures(by_kind)
