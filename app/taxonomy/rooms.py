"""Which pieces a room is made of, as reviewed domain data.

A room the customer asks to have designed is built from pieces they chose, not
from a composition a model invents: the chips they pick from come from here,
intersected with what the store actually stocks (CLAUDE.md 9.1, 10.3). Each
piece has a tier - essential, recommended or optional - which decides whether
it starts selected and what a short budget gives up first.

One piece may be built from several types. The living room's seating is met
with however many sofas, sets, sectionals or single seats the customer's head
count needs (CLAUDE.md 27.1), and the chip names it simply "Sofa".

The loader mirrors the other registries: read the versioned file, validate its
shape, and reject any type the commerce taxonomy does not approve, so this file
cannot drift from the vocabulary.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import yaml

from app.core.exceptions import TaxonomyConfigurationError
from app.taxonomy.arabic import parse_arabic_labels
from app.taxonomy.registry import CommerceTaxonomy
from app.taxonomy.seating import SEATING_CATEGORY, SeatingSemantics

DEFAULT_ROOM_PIECES_PATH: Final[Path] = Path(__file__).parent / "room_pieces_v1.yaml"

MAX_PIECE_QUANTITY: Final[int] = 4

MAX_HEAD_COUNT: Final[int] = 200
"""The most a room form's seats chip may record - the head count's own limit."""


class PieceTier(StrEnum):
    """How much a room needs a piece. Ordered by what a short budget keeps."""

    ESSENTIAL = "essential"
    RECOMMENDED = "recommended"
    OPTIONAL = "optional"

    @property
    def starts_selected(self) -> bool:
        return self is not PieceTier.OPTIONAL


@dataclass(frozen=True, slots=True)
class RoomPiece:
    """One chip: a piece of one approved type, or the room's seating."""

    key: str
    label: str
    tier: PieceTier
    commerce_category: str
    commerce_subcategory: str | None
    quantity: int = 1
    seating_types: tuple[str, ...] = ()
    """For seating built to a head count: every type it may use. The first is
    the single piece used when the customer gives no count."""

    label_ar: str | None = None
    """`label` as it reads to a customer answered in Arabic. Always set by the
    loader; None only where a test builds a piece by hand."""

    @property
    def is_seating(self) -> bool:
        return bool(self.seating_types)

    @property
    def types(self) -> tuple[str, ...]:
        """Every subcategory this piece may be filled with."""
        if self.seating_types:
            return self.seating_types
        return (self.commerce_subcategory,) if self.commerce_subcategory else ()


@dataclass(frozen=True, slots=True)
class RoomTemplate:
    """The pieces one kind of room may hold, in the order they are offered."""

    kind: str
    pieces: tuple[RoomPiece, ...]
    asks_seats: bool

    def piece(self, key: str) -> RoomPiece | None:
        return next((p for p in self.pieces if p.key == key), None)

    @property
    def seating(self) -> RoomPiece | None:
        return next((p for p in self.pieces if p.is_seating), None)


@dataclass(frozen=True, slots=True)
class RoomFormAsks:
    """What the room form asks of one room beyond the budget, size and look
    (docs/room-one-form-plan.md): its seats chips, each with the head count it
    records, and whether it asks what the room is mostly for."""

    seats: tuple[tuple[str, int], ...] = ()
    purpose: bool = False


class RoomPieces:
    """Every room template, keyed by room kind."""

    def __init__(
        self,
        version: str,
        rooms: Mapping[str, RoomTemplate],
        bought_once: frozenset[str] = frozenset(),
        grows_a_room: frozenset[str] = frozenset(),
        one_room: Mapping[str, str] | None = None,
        must_have: Mapping[str, tuple[tuple[str, ...], ...]] | None = None,
        form: Mapping[str, RoomFormAsks] | None = None,
    ) -> None:
        self._must_have = {_room_key(room): needs for room, needs in (must_have or {}).items()}
        self._form = {_room_key(room): asks for room, asks in (form or {}).items()}
        self._version = version
        self._rooms = dict(rooms)
        self._bought_once = bought_once
        self._grows_a_room = grows_a_room
        self._one_room = dict(one_room or {})

    @property
    def bought_once(self) -> frozenset[str]:
        """Kinds never bought as identical copies: more than one of them is
        different pieces, or a set sold as one."""
        return self._bought_once

    def one_room(self, kind: str | None) -> str | None:
        """The one room this kind belongs to (a bed: "bedroom"), or None when it
        may stand in more than one - then its room is never assumed."""
        return self._one_room.get(kind) if kind else None

    @property
    def grows_a_room(self) -> frozenset[str]:
        """Kinds a whole room is designed around once one is chosen - a sofa,
        a bed, a dining table - never what only finishes a room."""
        return self._grows_a_room

    @property
    def version(self) -> str:
        return self._version

    @property
    def designed_rooms(self) -> tuple[str, ...]:
        """The rooms whose must-haves are reviewed, in words ("home office")."""
        return tuple(self._must_have)

    def missing(
        self, room: str | None, stocks: Callable[[str], bool]
    ) -> tuple[tuple[str, ...], ...]:
        """The must-haves of this room (`must_have`) the store stocks none of -
        each as its kinds; empty when nothing is missing, or the room's
        must-haves are not reviewed. `room` is in words or as a kind
        ("home office", "home_office")."""
        if not room:
            return ()
        needs = self._must_have.get(_room_key(room), ())
        return tuple(need for need in needs if not any(stocks(kind) for kind in need))

    def main_kinds(self, room: str | None) -> tuple[str, ...]:
        """The kinds of this room's first must-have - its main piece (a living
        room's sofas, a bedroom's bed) - or () when the room's must-haves are
        not reviewed. What the room form's looks are read from."""
        if not room:
            return ()
        needs = self._must_have.get(_room_key(room), ())
        return needs[0] if needs else ()

    def form_asks(self, room: str | None) -> RoomFormAsks:
        """What the room form asks of this room beyond the budget, size and
        look - nothing for a room the file does not list. `room` is in words or
        as a kind ("living room", "living_room")."""
        return self._form.get(_room_key(room), RoomFormAsks()) if room else RoomFormAsks()

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(self._rooms)

    @property
    def room_words(self) -> tuple[str, ...]:
        """Every room this registry knows, in words ("dining room") - the rooms
        a kind may belong to."""
        words = {
            *self._one_room.values(),
            *self._must_have,
            *(_room_key(kind) for kind in self._rooms),
        }
        return tuple(sorted({_room_key(w): w for w in words}.values()))

    def with_kinds(self, *, one_room: Mapping[str, str], bought_once: frozenset[str]) -> RoomPieces:
        """A copy that also knows these kinds' room and that they are bought
        once - for kinds no reviewed file names (`app/taxonomy/type_profiles.py`).
        A kind the review already places keeps its own entry."""
        return RoomPieces(
            version=self._version,
            rooms=self._rooms,
            bought_once=self._bought_once | bought_once,
            grows_a_room=self._grows_a_room,
            one_room={**one_room, **self._one_room},
            must_have=self._must_have,
            form=self._form,
        )

    def template(self, kind: str | None) -> RoomTemplate | None:
        return None if kind is None else self._rooms.get(kind)

    def __repr__(self) -> str:
        return f"RoomPieces(version={self._version!r}, rooms={sorted(self._rooms)})"


def load_room_pieces(
    path: Path | None = None,
    taxonomy: CommerceTaxonomy | None = None,
    seating: SeatingSemantics | None = None,
) -> RoomPieces:
    """Load and validate the room registry. Raises on anything malformed."""
    source = path or DEFAULT_ROOM_PIECES_PATH
    try:
        document: Any = yaml.safe_load(source.read_text(encoding="utf-8"))
    except OSError as exc:
        raise TaxonomyConfigurationError(
            detail=f"cannot read room pieces at {source}: {type(exc).__name__}"
        ) from exc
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
    raw_rooms = document.get("rooms")
    if not isinstance(raw_rooms, dict) or not raw_rooms:
        raise TaxonomyConfigurationError(detail=f"{source.name}: 'rooms' must be a mapping")

    rooms: dict[str, RoomTemplate] = {}
    for kind, raw in raw_rooms.items():
        if not isinstance(kind, str) or not kind or not isinstance(raw, dict):
            raise TaxonomyConfigurationError(detail=f"{source.name}: each room must be a mapping")
        rooms[kind] = _room(kind, raw, source, taxonomy, seating)
    bought_once = _kinds(document.get("bought_once", []), "bought_once", source, taxonomy)
    grows_a_room = _kinds(document.get("grows_a_room", []), "grows_a_room", source, taxonomy)
    one_room = _one_room(document.get("one_room", {}), source, taxonomy)
    must_have = _must_have(document.get("must_have", {}), source, taxonomy)
    form = _form(document.get("form", {}), source)
    arabic = parse_arabic_labels(
        document.get("arabic"),
        {piece.label for room in rooms.values() for piece in room.pieces},
        where=source.name,
    )
    return RoomPieces(
        version=version,
        rooms={
            kind: replace(
                room,
                pieces=tuple(replace(p, label_ar=arabic[p.label]) for p in room.pieces),
            )
            for kind, room in rooms.items()
        },
        bought_once=bought_once,
        grows_a_room=grows_a_room,
        one_room=one_room,
        must_have=must_have,
        form=form,
    )


def _form(raw: Any, source: Path) -> dict[str, RoomFormAsks]:
    if not isinstance(raw, dict):
        raise TaxonomyConfigurationError(detail=f"{source.name}: 'form' must be a mapping")
    rooms: dict[str, RoomFormAsks] = {}
    for room, asks in raw.items():
        if not isinstance(room, str) or not room or not isinstance(asks, dict):
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'form' maps a room to what its form asks"
            )
        unknown = set(asks) - {"seats", "purpose"}
        if unknown:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'form' {room} asks only seats and purpose"
            )
        seats = asks.get("seats", {})
        if not isinstance(seats, dict) or not all(
            isinstance(label, str)
            and label
            and isinstance(count, int)
            and not isinstance(count, bool)
            and 1 <= count <= MAX_HEAD_COUNT
            for label, count in seats.items()
        ):
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'form' {room} seats map each chip to a head count"
            )
        purpose = asks.get("purpose", False)
        if not isinstance(purpose, bool):
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'form' {room} purpose must be a bool"
            )
        rooms[room] = RoomFormAsks(seats=tuple(seats.items()), purpose=purpose)
    return rooms


def _one_room(raw: Any, source: Path, taxonomy: CommerceTaxonomy | None) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise TaxonomyConfigurationError(detail=f"{source.name}: 'one_room' must be a mapping")
    rooms: dict[str, str] = {}
    for room, kinds in raw.items():
        if not isinstance(room, str) or not room:
            raise TaxonomyConfigurationError(detail=f"{source.name}: 'one_room' rooms are words")
        for kind in _kinds(kinds, "one_room", source, taxonomy):
            if kind in rooms:
                raise TaxonomyConfigurationError(
                    detail=f"{source.name}: 'one_room' lists {kind} in two rooms"
                )
            rooms[kind] = room
    return rooms


def _must_have(
    raw: Any, source: Path, taxonomy: CommerceTaxonomy | None
) -> dict[str, tuple[tuple[str, ...], ...]]:
    if not isinstance(raw, dict):
        raise TaxonomyConfigurationError(detail=f"{source.name}: 'must_have' must be a mapping")
    rooms: dict[str, tuple[tuple[str, ...], ...]] = {}
    for room, needs in raw.items():
        if not isinstance(room, str) or not room or not isinstance(needs, list) or not needs:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: 'must_have' maps a room to a list of must-haves"
            )
        rooms[room] = tuple(
            tuple(sorted(_kinds(need, "must_have", source, taxonomy))) for need in needs
        )
    return rooms


def _room_key(words: str) -> str:
    """A room's words as rooms compare them: "home_office" is "home office"."""
    return " ".join(words.replace("_", " ").casefold().split())


def room_words_key(words: str) -> str:
    """A room's words as rooms compare them (`_room_key`), for other modules."""
    return _room_key(words)


def _kinds(raw: Any, field: str, source: Path, taxonomy: CommerceTaxonomy | None) -> frozenset[str]:
    if not isinstance(raw, list) or not all(isinstance(k, str) and k for k in raw):
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: '{field}' must be a list of product types"
        )
    if taxonomy is not None:
        unknown = sorted(k for k in raw if taxonomy.category_of(k) is None)
        if unknown:
            raise TaxonomyConfigurationError(
                detail=f"{source.name}: '{field}' names unapproved types {unknown}"
            )
    return frozenset(raw)


def _room(
    kind: str,
    raw: dict[str, Any],
    source: Path,
    taxonomy: CommerceTaxonomy | None,
    seating: SeatingSemantics | None,
) -> RoomTemplate:
    asks_seats = raw.get("asks_seats", False)
    if not isinstance(asks_seats, bool):
        raise TaxonomyConfigurationError(detail=f"{source.name}: {kind}.asks_seats must be a bool")
    raw_pieces = raw.get("pieces")
    if not isinstance(raw_pieces, list) or not raw_pieces:
        raise TaxonomyConfigurationError(detail=f"{source.name}: {kind} needs pieces")
    pieces = tuple(_piece(kind, entry, source, taxonomy, seating) for entry in raw_pieces)

    keys = [p.key for p in pieces]
    if len(keys) != len(set(keys)):
        raise TaxonomyConfigurationError(detail=f"{source.name}: {kind} repeats a piece key")
    if sum(p.is_seating for p in pieces) > 1:
        raise TaxonomyConfigurationError(detail=f"{source.name}: {kind} has two seating pieces")
    if asks_seats and not any(p.is_seating for p in pieces):
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: {kind} asks for seats but has no seating piece"
        )
    if not any(p.tier is PieceTier.ESSENTIAL for p in pieces):
        raise TaxonomyConfigurationError(detail=f"{source.name}: {kind} has no essential piece")
    return RoomTemplate(kind=kind, pieces=pieces, asks_seats=asks_seats)


def _piece(
    kind: str,
    raw: Any,
    source: Path,
    taxonomy: CommerceTaxonomy | None,
    seating: SeatingSemantics | None,
) -> RoomPiece:
    if not isinstance(raw, dict):
        raise TaxonomyConfigurationError(detail=f"{source.name}: {kind} pieces must be mappings")
    key, label = raw.get("key"), raw.get("label")
    if not isinstance(key, str) or not key or not isinstance(label, str) or not label:
        raise TaxonomyConfigurationError(
            detail=f"{source.name}: {kind} piece needs a key and a label"
        )
    where = f"{source.name}: {kind}.{key}"
    try:
        tier = PieceTier(str(raw.get("tier")))
    except ValueError as exc:
        raise TaxonomyConfigurationError(detail=f"{where}: unknown tier") from exc
    quantity = raw.get("quantity", 1)
    if (
        not isinstance(quantity, int)
        or isinstance(quantity, bool)
        or not 1 <= quantity <= MAX_PIECE_QUANTITY
    ):
        raise TaxonomyConfigurationError(detail=f"{where}: quantity must be 1-{MAX_PIECE_QUANTITY}")

    types = raw.get("seating")
    if types is not None:
        return _seating_piece(key, label, tier, quantity, types, where, taxonomy, seating)

    category, subcategory = raw.get("category"), raw.get("subcategory")
    if not isinstance(category, str) or not isinstance(subcategory, str):
        raise TaxonomyConfigurationError(detail=f"{where}: needs a category and a subcategory")
    if taxonomy is not None and not taxonomy.is_pair(category, subcategory):
        raise TaxonomyConfigurationError(detail=f"{where}: not an approved pair")
    return RoomPiece(
        key=key,
        label=label,
        tier=tier,
        commerce_category=category,
        commerce_subcategory=subcategory,
        quantity=quantity,
    )


def _seating_piece(
    key: str,
    label: str,
    tier: PieceTier,
    quantity: int,
    types: Any,
    where: str,
    taxonomy: CommerceTaxonomy | None,
    seating: SeatingSemantics | None,
) -> RoomPiece:
    if not isinstance(types, list) or not types or not all(isinstance(t, str) for t in types):
        raise TaxonomyConfigurationError(detail=f"{where}: seating must list subcategories")
    if len(types) != len(set(types)):
        raise TaxonomyConfigurationError(detail=f"{where}: seating repeats a type")
    if quantity != 1:
        raise TaxonomyConfigurationError(detail=f"{where}: seating is sized by head count")
    for value in types:
        if taxonomy is not None and not taxonomy.is_pair(SEATING_CATEGORY, value):
            raise TaxonomyConfigurationError(detail=f"{where}: {value!r} is not approved seating")
        if seating is not None and not (seating.seats_several(value) or seating.seats_one(value)):
            # A type whose seat count nobody reviewed cannot be counted toward
            # a head count (CLAUDE.md 6.2).
            raise TaxonomyConfigurationError(
                detail=f"{where}: {value!r} has no reviewed seat count"
            )
    if seating is not None and not seating.seats_several(types[0]):
        raise TaxonomyConfigurationError(
            detail=f"{where}: the first seating type must seat several"
        )
    return RoomPiece(
        key=key,
        label=label,
        tier=tier,
        commerce_category=SEATING_CATEGORY,
        commerce_subcategory=None,
        seating_types=tuple(types),
    )
