"""What a product type no reviewed file covers is like, written by a model at
runtime (CLAUDE.md 14.1).

The reviewed files - compare groups, complements, rooms, seating, sizes - say
what each type they name is like, and they are never edited at runtime. A type
the pipeline adds later (a pen, a kettle) is named in none of them, so it
compared only with itself, had nothing offered beside it, belonged to no room
and was read as a solid piece. Its profile fills those gaps for that type
alone: written once by a model (`app/services/type_profiles.py`), kept in Redis
while the type is live, and folded in here beside the reviewed data.

What a profile may never do is change a reviewed type: it adds the new type to
a reviewed compare family, gives the new type its own companions, room, flat
reading or seats - and nothing more. A type any reviewed file names never gets
one. Every value is checked against the live vocabulary when it is folded in,
since the vocabulary may have changed since it was written; what no longer
holds is left out and logged, never a reason to stop.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from app.taxonomy.compare_groups import DEFAULT_COMPARE_GROUPS_PATH, CompareGroups
from app.taxonomy.complements import (
    DEFAULT_COMPLEMENTS_PATH,
    MAX_COMPANIONS,
    MAX_LABEL_CHARS,
    Companion,
    Complements,
)
from app.taxonomy.dimensions import DEFAULT_DIMENSION_SEMANTICS_PATH, DimensionSemantics
from app.taxonomy.registry import CommerceTaxonomy
from app.taxonomy.rooms import DEFAULT_ROOM_PIECES_PATH, RoomPieces, room_words_key
from app.taxonomy.seating import DEFAULT_SEATING_PATH, SEATING_CATEGORY, SeatingSemantics

REVIEWED_FILES: Final[tuple[Path, ...]] = (
    DEFAULT_COMPARE_GROUPS_PATH,
    DEFAULT_COMPLEMENTS_PATH,
    DEFAULT_ROOM_PIECES_PATH,
    DEFAULT_SEATING_PATH,
    DEFAULT_DIMENSION_SEMANTICS_PATH,
)
"""The reviewed files a type is covered by when any of them names it."""

MAX_ARABIC_CHARS: Final[int] = 40
MAX_COMPARES_WITH: Final[int] = 5
_ARABIC_LETTER = re.compile(r"[؀-ۿ]")

Seats = Literal["one", "several", "unknown"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class ProfileCompanion(_Frozen):
    """A type worth offering beside the profiled one, worded for a chip."""

    kind: str
    label: str
    """Plural, lower case, as it reads on a chip: "Matching <label>"."""
    label_ar: str


class TypeProfile(_Frozen):
    """One type's profile, as kept and as folded in."""

    family: str
    kind: str
    written_by: str
    """The instructions' version it was written with - part of its key, so new
    instructions write new profiles, one refresh at a time."""
    name_ar: str = ""
    """The type's Arabic name, used only while the tables give it none."""
    family_name_ar: str = ""
    """Its family's, likewise - for a family the pipeline proposed."""
    compares_with: tuple[str, ...] = ()
    """Types of its own family that do the same job, so a customer may compare
    them side by side."""
    goes_with: tuple[ProfileCompanion, ...] = ()
    """What is offered beside it once chosen, in priority order."""
    room: str | None = None
    """The one room it belongs to, in the rooms' words; None when it may stand
    in more than one, so its room is asked, never assumed."""
    bought_once: bool = False
    """Never bought as identical copies in one room (art, a vase)."""
    flat: bool = False
    """Read as its two sides, like a rug or a print: no depth."""
    seats: Seats = "unknown"
    """For a seating type: one person, several, or not known."""

    @property
    def pair(self) -> tuple[str, str]:
        return (self.family, self.kind)


@lru_cache(maxsize=1)
def reviewed_mentions() -> frozenset[str]:
    """Every word the reviewed files hold - keys, values and list items. A
    type among them is covered by review and never profiled. A label that
    happens to read like a type ("desks") only keeps a profile away from it."""
    words: set[str] = set()
    for path in REVIEWED_FILES:
        _collect(yaml.safe_load(path.read_text(encoding="utf-8")), words)
    return frozenset(words)


def _collect(node: Any, words: set[str]) -> None:
    if isinstance(node, str):
        words.add(node)
    elif isinstance(node, dict):
        for key, value in node.items():
            _collect(key, words)
            _collect(value, words)
    elif isinstance(node, list):
        for item in node:
            _collect(item, words)


def unreviewed_types(
    taxonomy: CommerceTaxonomy, first: Iterable[tuple[str, str]] = ()
) -> tuple[tuple[str, str], ...]:
    """Every live (family, type) no reviewed file names: `first` (those still
    without an Arabic name) ahead of the rest, each part alphabetical."""
    reviewed = reviewed_mentions()
    live = {
        (family, kind)
        for family in taxonomy.categories
        for kind in taxonomy.subcategories(family)
        if kind not in reviewed
    }
    ahead = sorted(live & set(first))
    return (*ahead, *sorted(live - set(ahead)))


def arabic_name(text: str) -> str | None:
    """`text` as an Arabic display name, or None when it is not one."""
    name = " ".join(text.split())
    if not name or len(name) > MAX_ARABIC_CHARS or not _ARABIC_LETTER.search(name):
        return None
    return name


def checked(
    profile: TypeProfile, taxonomy: CommerceTaxonomy, rooms: RoomPieces
) -> tuple[TypeProfile | None, tuple[str, ...]]:
    """The profile with only what the live vocabulary still allows, and what
    was left out (for the log). None when the type itself is not one to
    profile: no longer live under its family, or named by a reviewed file."""
    where = f"{profile.family}/{profile.kind}"
    if not taxonomy.is_pair(profile.family, profile.kind):
        return None, (f"{where}: no longer a live type of its family",)
    if profile.kind in reviewed_mentions():
        return None, (f"{where}: covered by a reviewed file",)
    dropped: list[str] = []
    compares = _compares_with(profile, taxonomy, dropped)
    goes_with = _goes_with(profile, taxonomy, dropped)
    room: str | None = None
    if profile.room is not None:
        room = next(
            (w for w in rooms.room_words if room_words_key(w) == room_words_key(profile.room)),
            None,
        )
        if room is None:
            dropped.append(f"room {profile.room!r} is not one the rooms know")
    seats = profile.seats
    if seats != "unknown" and profile.family != SEATING_CATEGORY:
        dropped.append("seats are only for a seating type")
        seats = "unknown"
    clean = profile.model_copy(
        update={
            "name_ar": arabic_name(profile.name_ar) or "",
            "family_name_ar": arabic_name(profile.family_name_ar) or "",
            "compares_with": compares,
            "goes_with": goes_with,
            "room": room,
            "seats": seats,
        }
    )
    return clean, tuple(f"{where}: {why}" for why in dropped)


def _compares_with(
    profile: TypeProfile, taxonomy: CommerceTaxonomy, dropped: list[str]
) -> tuple[str, ...]:
    kept: list[str] = []
    for kind in profile.compares_with:
        if kind == profile.kind or kind in kept:
            continue
        if not taxonomy.is_pair(profile.family, kind):
            dropped.append(f"compares_with {kind!r}: not a live type of {profile.family}")
            continue
        kept.append(kind)
    return tuple(kept[:MAX_COMPARES_WITH])


def _goes_with(
    profile: TypeProfile, taxonomy: CommerceTaxonomy, dropped: list[str]
) -> tuple[ProfileCompanion, ...]:
    kept: list[ProfileCompanion] = []
    for companion in profile.goes_with:
        label = " ".join(companion.label.casefold().split())
        label_ar = arabic_name(companion.label_ar)
        if companion.kind == profile.kind or any(c.kind == companion.kind for c in kept):
            continue
        if not taxonomy.is_subcategory(companion.kind):
            dropped.append(f"goes_with {companion.kind!r}: not a live type")
            continue
        if not label or len(label) > MAX_LABEL_CHARS or label_ar is None:
            dropped.append(f"goes_with {companion.kind!r}: its chip words do not fit")
            continue
        kept.append(ProfileCompanion(kind=companion.kind, label=label, label_ar=label_ar))
    return tuple(kept[:MAX_COMPANIONS])


@dataclass(frozen=True, slots=True)
class Profiled:
    """The reviewed data with every live profile folded in."""

    compare_groups: CompareGroups
    complements: Complements
    rooms: RoomPieces
    seating: SeatingSemantics
    dimensions: DimensionSemantics
    applied: tuple[str, ...]
    """The types whose profiles were folded in."""
    dropped: tuple[str, ...]
    """What was left out, each with why - for the log."""


def apply_profiles(
    profiles: Sequence[TypeProfile],
    *,
    taxonomy: CommerceTaxonomy,
    compare_groups: CompareGroups,
    complements: Complements,
    rooms: RoomPieces,
    seating: SeatingSemantics,
    dimensions: DimensionSemantics,
) -> Profiled:
    """Fold each profile in beside the reviewed data, which keeps every value
    it had."""
    live: list[TypeProfile] = []
    dropped: list[str] = []
    for profile in sorted(profiles, key=lambda p: p.pair):
        clean, why = checked(profile, taxonomy, rooms)
        dropped.extend(why)
        if clean is not None and all(p.kind != clean.kind for p in live):
            live.append(clean)
    if not live:
        return Profiled(compare_groups, complements, rooms, seating, dimensions, (), tuple(dropped))
    return Profiled(
        compare_groups=CompareGroups(
            compare_groups.version, _compare_families(live, compare_groups)
        ),
        complements=complements.with_anchors(
            {
                p.kind: tuple(
                    Companion(
                        commerce_category=taxonomy.category_of(c.kind) or "",
                        commerce_subcategory=c.kind,
                        label=c.label,
                        label_ar=c.label_ar,
                    )
                    for c in p.goes_with
                )
                for p in live
                if p.goes_with
            }
        ),
        rooms=rooms.with_kinds(
            one_room={p.kind: p.room for p in live if p.room is not None},
            bought_once=frozenset(p.kind for p in live if p.bought_once),
        ),
        seating=seating.with_types(
            one_seat=frozenset(p.kind for p in live if p.seats == "one"),
            several=frozenset(p.kind for p in live if p.seats == "several"),
        ),
        dimensions=dimensions.with_flat(frozenset(p.kind for p in live if p.flat)),
        applied=tuple(p.kind for p in live),
        dropped=tuple(dropped),
    )


def _compare_families(
    profiles: Sequence[TypeProfile], reviewed: CompareGroups
) -> Mapping[str, str]:
    """Each profiled type's compare family. Profiled types that name each
    other are one family; a family that names a reviewed type joins that
    type's own family (its group, or the type alone). A reviewed type never
    moves, and two reviewed families are never joined: the first wins."""
    profiled = {p.kind for p in profiles}
    parent = {kind: kind for kind in profiled}
    anchor: dict[str, str] = {}
    """A component's root -> the reviewed family it joined."""

    def root(kind: str) -> str:
        while parent[kind] != kind:
            parent[kind] = parent[parent[kind]]
            kind = parent[kind]
        return kind

    for profile in profiles:
        for other in profile.compares_with:
            mine = root(profile.kind)
            if other in profiled:
                theirs = root(other)
                if mine == theirs:
                    continue
                if mine in anchor and theirs in anchor and anchor[mine] != anchor[theirs]:
                    continue
                parent[theirs] = mine
                if theirs in anchor:
                    anchor.setdefault(mine, anchor.pop(theirs))
            else:
                anchor.setdefault(mine, reviewed.family(other) or other)
    families = dict(reviewed.grouped)
    members: dict[str, list[str]] = {}
    for kind in profiled:
        members.setdefault(root(kind), []).append(kind)
    for top, kinds in members.items():
        if top in anchor:
            families.update(dict.fromkeys(kinds, anchor[top]))
        elif len(kinds) > 1:
            families.update(dict.fromkeys(kinds, f"profiled:{min(kinds)}"))
    return families
