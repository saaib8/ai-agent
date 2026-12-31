"""Profiles for product types no reviewed file names, written by a model at
runtime and kept in Redis (CLAUDE.md 14.1).

The vocabulary check (`app/core/vocabulary.py`) calls `TypeProfiling.attach`
with what it just read. Every live type the reviewed files leave out has its
profile read - and its time renewed - and, at a check that may write, the
types still without one get one: a few a check, one process each, never at
startup. The profiles travel with the tables, so a new one is a new
vocabulary, swapped in whole like any other change, and kept in the last good
copy.

A model writes a profile; nothing in it is trusted. `checked` keeps only what
the live vocabulary allows - listed types, known rooms, Arabic that is Arabic -
both when it is written and every time it is folded in.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel
from redis.exceptions import RedisError

from app.core.config import TypeProfileSettings
from app.core.exceptions import (
    IntegrationUnavailableError,
    LLMRequestError,
    LLMResponseInvalidError,
)
from app.core.logging import get_logger
from app.integrations.llm import StructuredLLMClient
from app.prompts.type_profile.v1 import INSTRUCTIONS, VERSION
from app.repositories.type_profiles import TypeProfileStore
from app.taxonomy.registry import CommerceTaxonomy
from app.taxonomy.rooms import RoomPieces, load_room_pieces
from app.taxonomy.seating import SEATING_CATEGORY
from app.taxonomy.tables import VocabularyTables, build_vocabulary
from app.taxonomy.type_profiles import (
    ProfileCompanion,
    TypeProfile,
    checked,
    unreviewed_types,
)

logger = get_logger(__name__)

PROMPT_VERSION = VERSION

STORE_FAILURES = (RedisError, OSError, TimeoutError)


class CompanionAnswer(BaseModel):
    kind: str
    label: str
    label_ar: str


class TypeProfileAnswer(BaseModel):
    """What the model is asked for - every field required, as structured
    output needs; nothing in it is trusted until `checked`."""

    name_ar: str
    family_name_ar: str
    compares_with: list[str]
    goes_with: list[CompanionAnswer]
    room: str | None
    bought_once: bool
    flat: bool
    seats: Literal["one", "several", "unknown"]


class TypeProfileWriter:
    """Asks the model for one type's profile."""

    def __init__(self, client: StructuredLLMClient, settings: TypeProfileSettings) -> None:
        self._client = client
        self._settings = settings

    async def write(
        self, family: str, kind: str, taxonomy: CommerceTaxonomy, rooms: RoomPieces
    ) -> TypeProfile | None:
        """The type's checked profile, or None when the model could not give
        one in time - the type is tried again at a later check."""
        try:
            async with asyncio.timeout(self._settings.timeout_s):
                answer = await self._client.parse(
                    instructions=INSTRUCTIONS,
                    user_input=_about(family, kind, taxonomy, rooms),
                    schema=TypeProfileAnswer,
                )
        except TimeoutError:
            logger.warning("type_profile_not_written", family=family, kind=kind, reason="timeout")
            return None
        except (IntegrationUnavailableError, LLMRequestError, LLMResponseInvalidError) as exc:
            logger.warning(
                "type_profile_not_written", family=family, kind=kind, reason=type(exc).__name__
            )
            return None
        profile, dropped = checked(
            TypeProfile(
                family=family,
                kind=kind,
                written_by=PROMPT_VERSION,
                name_ar=answer.name_ar,
                family_name_ar=answer.family_name_ar,
                compares_with=tuple(answer.compares_with),
                goes_with=tuple(
                    ProfileCompanion(kind=c.kind, label=c.label, label_ar=c.label_ar)
                    for c in answer.goes_with
                ),
                room=answer.room,
                bought_once=answer.bought_once,
                flat=answer.flat,
                seats=answer.seats,
            ),
            taxonomy,
            rooms,
        )
        if dropped:
            logger.info("type_profile_values_left_out", values=list(dropped))
        return profile


def _about(family: str, kind: str, taxonomy: CommerceTaxonomy, rooms: RoomPieces) -> str:
    others = sorted(taxonomy.subcategories(family) - {kind})
    every = "\n".join(
        f"- {name}: {', '.join(sorted(taxonomy.subcategories(name)))}"
        for name in sorted(taxonomy.categories)
    )
    return (
        f"Type to describe: {kind}\n"
        f"Its family: {family}\n"
        f"Seating: {'yes' if family == SEATING_CATEGORY else 'no'}\n"
        f"Other types in its family: {', '.join(others) or '(none)'}\n"
        f"Rooms: {', '.join(rooms.room_words)}\n"
        f"All types, by family:\n{every}"
    )


class TypeProfiling:
    """Reads, renews and writes the profiles a vocabulary check needs."""

    def __init__(
        self,
        store: TypeProfileStore,
        writer: TypeProfileWriter | None,
        settings: TypeProfileSettings,
    ) -> None:
        self._store = store
        self._writer = writer
        self._settings = settings
        # The reviewed rooms, read once: which rooms a type may belong to.
        self._rooms = load_room_pieces()

    async def attach(
        self,
        tables: VocabularyTables,
        *,
        write: bool,
        in_use: Sequence[TypeProfile] = (),
    ) -> VocabularyTables:
        """`tables` with the profiles of their unreviewed types. Redis that
        cannot be read keeps the profiles `in_use` for the types still live,
        so a Redis outage never takes a profile away."""
        taxonomy = build_vocabulary(tables).taxonomy
        wanted = unreviewed_types(taxonomy, first=((o.family, o.kind) for o in tables.observed))
        try:
            found = await self._store.read(wanted)
        except STORE_FAILURES as exc:
            logger.warning("type_profiles_unread", error_type=type(exc).__name__)
            live = set(wanted)
            found = {p.pair: p for p in in_use if p.pair in live}
            write = False
        if write and self._writer is not None and self._settings.per_refresh:
            missing = [pair for pair in wanted if pair not in found]
            found.update(await self._write(missing[: self._settings.per_refresh], taxonomy))
        return tables.model_copy(update={"profiles": tuple(found[pair] for pair in sorted(found))})

    async def _write(
        self, pairs: Sequence[tuple[str, str]], taxonomy: CommerceTaxonomy
    ) -> Mapping[tuple[str, str], TypeProfile]:
        writer = self._writer
        if writer is None or not pairs:
            return {}
        gate = asyncio.Semaphore(self._settings.concurrency)

        async def one(family: str, kind: str) -> TypeProfile | None:
            async with gate:
                try:
                    if not await self._store.claim(family, kind):
                        return None
                except STORE_FAILURES as exc:
                    logger.warning("type_profile_unclaimed", error_type=type(exc).__name__)
                    return None
                profile = await writer.write(family, kind, taxonomy, self._rooms)
                if profile is None:
                    return None
                try:
                    await self._store.save(profile)
                except STORE_FAILURES as exc:
                    # Used now and written again once the claim expires.
                    logger.warning("type_profile_unsaved", error_type=type(exc).__name__)
                logger.info("type_profile_written", family=family, kind=kind)
                return profile

        written = await asyncio.gather(*(one(family, kind) for family, kind in pairs))
        return {p.pair: p for p in written if p is not None}
