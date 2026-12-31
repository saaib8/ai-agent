"""Product types' model-written profiles, kept in Redis with a rolling expiry.

Each profile is one key (`type_profile_key`), written once and kept for
`ttl_s`. Every vocabulary check that still finds the type live reads it and
renews that time in the same round trip, so a profile lasts exactly as long as
its type is sold, plus `ttl_s`, and needs no clean-up job. It holds names and
words about a type - never a product, a price or anything of a shopper's.

Several processes run the same check, so a profile is written by one of them:
the writer first claims the type (`:claim`, held for `retry_after_s`), and a
claimed type is left to its claimant. A claim that ends without a profile - a
failed call, a process gone - lets the type be tried again once it expires.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from pydantic import ValidationError
from redis.asyncio import Redis

from app.core.logging import get_logger
from app.repositories.sessions import type_profile_key
from app.taxonomy.type_profiles import TypeProfile

logger = get_logger(__name__)


class TypeProfileStore:
    def __init__(
        self,
        client: Redis,
        *,
        written_by: str,
        ttl_s: int,
        retry_after_s: int,
        timeout_s: float,
    ) -> None:
        self._client = client
        self._written_by = written_by
        self._ttl_s = ttl_s
        self._retry_after_s = retry_after_s
        self._timeout_s = timeout_s

    @property
    def written_by(self) -> str:
        return self._written_by

    def _key(self, family: str, kind: str) -> str:
        return type_profile_key(self._written_by, family, kind)

    async def read(self, pairs: Sequence[tuple[str, str]]) -> dict[tuple[str, str], TypeProfile]:
        """The profiles these (family, type) pairs have, each kept another
        `ttl_s` from now. Raises Redis's own errors: the caller keeps what it
        has rather than read a failure as "no profiles"."""
        if not pairs:
            return {}
        async with asyncio.timeout(self._timeout_s):
            async with self._client.pipeline(transaction=False) as pipe:
                for family, kind in pairs:
                    key = self._key(family, kind)
                    pipe.get(key)
                    pipe.expire(key, self._ttl_s)
                replies = await pipe.execute()
        found: dict[tuple[str, str], TypeProfile] = {}
        for pair, raw in zip(pairs, replies[::2], strict=True):
            if raw is None:
                continue
            try:
                profile = TypeProfile.model_validate_json(raw)
            except ValidationError as exc:
                # Unreadable is the same as absent: it is written again.
                logger.warning("type_profile_unreadable", error_count=len(exc.errors()))
                continue
            if profile.pair == pair:
                found[pair] = profile
        return found

    async def claim(self, family: str, kind: str) -> bool:
        """Whether this process may write the type's profile now."""
        async with asyncio.timeout(self._timeout_s):
            claimed = await self._client.set(
                self._key(family, kind) + ":claim", "1", nx=True, ex=self._retry_after_s
            )
        return bool(claimed)

    async def save(self, profile: TypeProfile) -> None:
        async with asyncio.timeout(self._timeout_s):
            await self._client.set(
                self._key(profile.family, profile.kind),
                profile.model_dump_json(),
                ex=self._ttl_s,
            )
