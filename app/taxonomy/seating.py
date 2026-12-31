"""How many people a seating type seats by its nature, as reviewed domain data.

A chair or a single-seater sofa seats one person by definition, but the catalog
records that as ``NULL`` rather than ``1``; a sofa, a set, a sectional or a sofa
bed always seats two or more. This is where those reviewed facts live -
versioned, cross-validated against the commerce taxonomy, never guessed in code
or by a model (CLAUDE.md 6.2, 31).

It answers four questions:

* when a product of a type has no recorded seat count, how many does a reviewer
  say it seats? (a combination fills a seat with it)
* does the type seat exactly one? (it never carries a seat filter)
* does it always seat several? ("one seat" of it is a misreading)
* which types does a search for it also show? (sofa sets and sectionals beside
  sofas)

A type the review has not settled - ``recliner``, where some seat 2-3 - is in
neither list, and absence means unknown, never one. The loader mirrors the
dimension-semantics registry: read the versioned file, validate its shape, and
reject any type that is not an approved *seating* subcategory.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import yaml

from app.core.exceptions import TaxonomyConfigurationError
from app.taxonomy.registry import CommerceTaxonomy

DEFAULT_SEATING_PATH: Final[Path] = Path(__file__).parent / "seating_v1.yaml"

SEATING_CATEGORY: Final[str] = "seating"
"""Implied seat counts are only meaningful for seating. Every entry is validated
as an approved *seating* subcategory, so a table type can never acquire one."""


class SeatingSemantics:
    """Reviewed seat facts, keyed by approved seating subcategory."""

    def __init__(
        self,
        version: str,
        implied: Mapping[str, int],
        multi_seat: frozenset[str] = frozenset(),
        combination_extras: frozenset[str] = frozenset(),
        combination_main: frozenset[str] | None = None,
        shown_with: Mapping[str, tuple[str, ...]] | None = None,
        never_counted: frozenset[str] = frozenset(),
        shapes: Mapping[str, tuple[tuple[str, str], ...]] | None = None,
    ) -> None:
        self._version = version
        self._implied = dict(implied)
        self._multi_seat = multi_seat
        self._combination_extras = combination_extras
        self._combination_main = multi_seat if combination_main is None else combination_main
        self._shown_with = dict(shown_with or {})
        self._never_counted = never_counted
        self._shapes = dict(shapes or {})

    @property
    def version(self) -> str:
        return self._version

    def with_types(self, *, one_seat: frozenset[str], several: frozenset[str]) -> SeatingSemantics:
        """A copy that also knows these types seat one, or several - for types
        no reviewed file names (`app/taxonomy/type_profiles.py`). A reviewed
        type keeps its own facts, and none becomes part of a combination."""
        reviewed = {*self._implied, *self._multi_seat, *self._never_counted}
        return SeatingSemantics(
            version=self._version,
            implied={**dict.fromkeys(one_seat - reviewed, 1), **self._implied},
            multi_seat=self._multi_seat | (several - reviewed),
            combination_extras=self._combination_extras,
            combination_main=self._combination_main,
            shown_with=self._shown_with,
            never_counted=self._never_counted,
            shapes=self._shapes,
        )

    def implied_capacity(self, subcategory: str | None) -> int | None:
        """The reviewed seat count for a piece of this type when the catalog
        records none, or ``None`` when no review has settled one.

        Never a fallback for a *missing* subcategory and never applied over a
        recorded count: it is the reviewed floor for a type whose catalog rows
        are blank, and nothing more.
        """
        if subcategory is None:
            return None
        return self._implied.get(subcategory)

    def seats_one(self, subcategory: str | None) -> bool:
        """Every product of this type seats exactly one person."""
        return self.implied_capacity(subcategory) == 1

    def one_seat_types(self) -> tuple[str, ...]:
        """Every reviewed type that seats exactly one person."""
        return tuple(sorted(k for k, seats in self._implied.items() if seats == 1))

    def seats_several(self, subcategory: str | None) -> bool:
        """Every product of this type seats two or more."""
        return subcategory is not None and subcategory in self._multi_seat

    def counts_as_seats(self, subcategory: str | None) -> bool:
        """Whether a piece of this type may count toward a room's head count.
        False for the reviewed types that never do (a chaise lounge, a
        recliner) - said as not counted, never as seating none."""
        return subcategory is None or subcategory not in self._never_counted

    def never_counted_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._never_counted))

    def is_combination_main(self, subcategory: str | None) -> bool:
        """A multi-seat type a combination may be built around unasked. Any
        other multi-seat type only when the customer asked for that type."""
        return subcategory is not None and subcategory in self._combination_main

    def is_combination_extra(self, subcategory: str | None) -> bool:
        """A one-seat type that may add seats to a seating combination."""
        return subcategory is not None and subcategory in self._combination_extras

    def shown_with(self, subcategory: str | None) -> tuple[str, ...]:
        """The types a customer's search for this one also shows - sofa sets
        and sectional sofas beside sofas - in their reviewed order; empty for
        a type nothing is shown beside."""
        if subcategory is None:
            return ()
        return self._shown_with.get(subcategory, ())

    def shapes(self, subcategory: str | None) -> tuple[tuple[str, str], ...]:
        """The types a shopper asking for this kind chooses one of, each with
        the type it searches - a sofa straight (`sofa`), sectional
        (`sectional-sofa`), a single seater or a chaise lounge - in the file's
        order; empty for any other kind."""
        if subcategory is None:
            return ()
        return self._shapes.get(subcategory, ())

    def shapes_with(self, subcategory: str | None) -> tuple[tuple[str, str], ...]:
        """The shapes a list of this kind may change to - a sectional sofa's are
        a sofa's; empty for a single seater or a chaise lounge, which compare
        with chairs, and for any other kind."""
        if subcategory is None or not self.seats_several(subcategory):
            return ()
        for kind, shapes in self._shapes.items():
            if subcategory == kind or any(searched == subcategory for _, searched in shapes):
                return shapes
        return ()

    def __repr__(self) -> str:
        return (
            f"SeatingSemantics(version={self._version!r}, implied={len(self._implied)}, "
            f"multi_seat={len(self._multi_seat)})"
        )


def load_seating_semantics(
    path: Path | None = None, taxonomy: CommerceTaxonomy | None = None
) -> SeatingSemantics:
    """Load and validate the seating registry. Raises on anything malformed.

    When a ``taxonomy`` is given, every entry must be an approved seating
    subcategory - the same cross-check the dimension-semantics registry applies,
    so this file cannot drift from the vocabulary.
    """
    source = path or DEFAULT_SEATING_PATH
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise TaxonomyConfigurationError(
            detail=f"cannot read seating semantics at {source}: {type(exc).__name__}"
        ) from exc
    try:
        document: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise TaxonomyConfigurationError(
            detail=f"{source.name} is not valid YAML: {type(exc).__name__}"
        ) from exc
    if not isinstance(document, dict):
        raise TaxonomyConfigurationError(detail=f"{source.name}: top level must be a mapping")

    version = document.get("version")
    if not isinstance(version, str) or not version:
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: 'version' must be a non-empty string"
        )

    implied = _implied_capacity(document.get("implied_capacity"), source, taxonomy)
    multi_seat = _type_list(document.get("multi_seat", []), "multi_seat", source, taxonomy)
    extras = _type_list(
        document.get("combination_extras", []), "combination_extras", source, taxonomy
    )
    main = (
        _type_list(document["combination_main"], "combination_main", source, taxonomy)
        if "combination_main" in document
        else None
    )
    not_one_seat = sorted(t for t in extras if implied.get(t) != 1)
    if not_one_seat:
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: combination extras {not_one_seat} must each seat one"
        )

    one_seat_and_several = sorted(t for t in multi_seat if implied.get(t) == 1)
    if one_seat_and_several:
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: {one_seat_and_several} cannot seat one and several"
        )
    if main is not None and not main <= multi_seat:
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: combination_main {sorted(main - multi_seat)} must seat several"
        )
    shown_with = _shown_with(document.get("shown_with", {}), multi_seat, source, taxonomy)
    never_counted = _type_list(
        document.get("never_counts_as_seats", []), "never_counts_as_seats", source, taxonomy
    )
    counted_and_not = sorted(never_counted & (multi_seat | frozenset(implied)))
    if counted_and_not:
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: {counted_and_not} cannot both seat and never count as seats"
        )
    return SeatingSemantics(
        version=version,
        implied=implied,
        multi_seat=multi_seat,
        combination_extras=extras,
        combination_main=main,
        shown_with=shown_with,
        never_counted=never_counted,
        shapes=_shapes(document.get("shapes", {}), multi_seat, source, taxonomy),
    )


SHAPES = ("straight", "sectional", "single", "chaise")
"""The shapes a seating kind may be asked in."""


def _shapes(
    raw: Any, multi_seat: frozenset[str], source: Path, taxonomy: CommerceTaxonomy | None
) -> dict[str, tuple[tuple[str, str], ...]]:
    """Which shape searches which type, per kind asked about: at least two
    known shapes, each naming a different seating type, the first of them one
    that seats several - the kind's own plain shape."""
    if not isinstance(raw, dict):
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: 'shapes' must map a type to its shapes"
        )
    shapes: dict[str, tuple[tuple[str, str], ...]] = {}
    for key, values in raw.items():
        if not isinstance(key, str) or not key or not isinstance(values, dict):
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'shapes' must map a type to shape: type"
            )
        _require_seating(key, source, taxonomy)
        if len(values) < 2 or not set(values) <= set(SHAPES):
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'shapes.{key}' must name two or more of {list(SHAPES)}"
            )
        # Each a seating type, none named twice.
        _type_list(list(values.values()), f"shapes.{key}", source, taxonomy)
        if next(iter(values.values())) not in multi_seat:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'shapes.{key}' must start with a type that seats several"
            )
        shapes[key] = tuple((str(shape), str(kind)) for shape, kind in values.items())
    return shapes


def _shown_with(
    raw: Any, multi_seat: frozenset[str], source: Path, taxonomy: CommerceTaxonomy | None
) -> dict[str, tuple[str, ...]]:
    """Which types a search for one type also shows. Each side seats several,
    so a head count means the same thing on every card, and a type is never
    shown beside itself."""
    if not isinstance(raw, dict):
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: 'shown_with' must map a type to a list of types"
        )
    shown: dict[str, tuple[str, ...]] = {}
    for key, values in raw.items():
        if not isinstance(key, str) or not key:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: each 'shown_with' type must be a non-empty string"
            )
        beside = _type_list(values, f"shown_with.{key}", source, taxonomy)
        if not beside:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'shown_with.{key}' must name at least one type"
            )
        _require_seating(key, source, taxonomy)
        if key in beside:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: {key!r} cannot be shown beside itself"
            )
        not_several = sorted(t for t in (key, *beside) if t not in multi_seat)
        if not_several:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'shown_with' types {not_several} must seat several"
            )
        # The file's order, not the set's: it is the order cards take turns in.
        shown[key] = tuple(values)
    return shown


def _implied_capacity(raw: Any, source: Path, taxonomy: CommerceTaxonomy | None) -> dict[str, int]:
    if not isinstance(raw, dict) or not raw:
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: 'implied_capacity' must be a non-empty mapping"
        )
    implied: dict[str, int] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: each seating type must be a non-empty string"
            )
        # `bool` is an `int` subclass; a stray `true` must not read as 1.
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: implied capacity for {key!r} must be a positive integer"
            )
        _require_seating(key, source, taxonomy)
        implied[key] = value
    return implied


def _type_list(
    raw: Any, key: str, source: Path, taxonomy: CommerceTaxonomy | None
) -> frozenset[str]:
    if not isinstance(raw, list) or not all(isinstance(v, str) and v for v in raw):
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: '{key}' must be a list of subcategories"
        )
    if len(raw) != len(set(raw)):
        raise TaxonomyConfigurationError(detail=f"{source.name}: '{key}' repeats a value")
    for value in raw:
        _require_seating(value, source, taxonomy)
    return frozenset(raw)


def _require_seating(subcategory: str, source: Path, taxonomy: CommerceTaxonomy | None) -> None:
    if taxonomy is not None and not taxonomy.is_pair(SEATING_CATEGORY, subcategory):
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: {subcategory!r} is not an approved seating subcategory"
        )
