"""Where a conversation lives between requests.

Every Redis command for sessions is here. Graph and runtime code asks for a
session and offers a new one; it never builds a key, never serialises, and
never reasons about transactions (M13 27).

Three decisions carry the weight.

**The key is the only place scope lives.** `store_id` and `session_id` are in
the key and nowhere in the value, so the same session id under two retailers is
two unrelated records with no field that could disagree about which is which.

**Writes are compare-and-set, never read-then-write.** Two requests can load
revision 4 concurrently; only one may write revision 5. A plain `SET` would let
the slower one overwrite the faster one's committed turn, losing a state
transition the customer was already told about.

**Absent and unreadable are different answers.** A missing key is a new
conversation. A key holding something this version cannot validate is a
refusal - resetting it would discard a room the customer built and then
reinterpret "the second one" against an empty session.
"""

from __future__ import annotations

import asyncio
import random
import re
from collections.abc import Callable

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError, WatchError

from app.core.config import SessionSettings
from app.core.exceptions import (
    InvalidRequestError,
    SessionStateInvalidError,
    SessionStoreUnavailableError,
)
from app.core.logging import get_logger
from app.schemas.agent_state import AgentStateV1, ShopperMemory
from app.schemas.session import SessionEnvelope, ShopperCart

logger = get_logger(__name__)

KEY_TEMPLATE = "zory:store:{store_id}:session:{session_id}"

MAX_SESSION_ID_CHARS = 128
_SESSION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
"""What a session id may contain.

Restricted rather than escaped. `:` is the key separator, so a permissive id
could address a key in another retailer's namespace - and an id containing a
glob character would match patterns nobody intended. Refusing the input is one
rule; escaping correctly everywhere a key is built is several, and only one of
them has to be missed.
"""


SHOPPER_CART_KEY_TEMPLATE = "zory:store:{store_id}:shopper:{shopper}:cart"

SHOPPER_MEMORY_KEY_TEMPLATE = "zory:store:{store_id}:shopper:{shopper}:memory"
"""What the shopper told us in this store (`ShopperMemory`), beside their
cart and kept exactly as long (docs/same-store-memory-plan.md)."""

MEMORY_WRITE_ATTEMPTS = 12
"""Tries at writing a shopper's record when another chat of theirs wrote it
at the same moment - each try reads the record again, after a short random
pause so writers racing each other spread out. All within the operation
timeout."""

CROSS_SELL_PLAN_KEY_TEMPLATE = "zory:store:{store_id}:cross_sell_plan:{plan_version}:{product_id}"
"""Nora's plan for what goes with one product (`repositories/cross_sell_plans.py`):
keyed by store, so one shop's plan is never reused in another."""

PREFERENCES_READ_KEY_TEMPLATE = "zory:store:{store_id}:shopper:{shopper}:preferences_read"
"""This store's last read of the shopper's cross-store preferences from Zory -
when (Zory's clock), the person it named and what Zory held then
(`repositories/preferences_read.py`), beside their record."""

PREFERENCES_PENDING_SET_KEY = "zory:shopper_preferences:pending"
"""Every person with changes waiting to be saved to Zory
(`repositories/preferences_pending.py`): one for the service, not a store's -
a person is the same in every store."""
PREFERENCES_PENDING_KEY_TEMPLATE = "zory:shopper_preferences:pending:{person_ref}"
PREFERENCES_FLUSH_LOCK_KEY = "zory:shopper_preferences:flush_lock"
"""Held by the one process saving waiting changes, so two never send the same."""

VOCABULARY_COPY_KEY = "zory:vocabulary:last_good"
"""The vocabulary's tables as last read (`repositories/vocabulary_copy.py`): one
for the service, not a store's - the vocabulary is the same for every store."""

TYPE_PROFILE_KEY_TEMPLATE = "zory:vocabulary:type_profile:{written_by}:{family}:{kind}"
"""One product type's model-written profile (`repositories/type_profiles.py`):
for the service, like the vocabulary, and keyed by the instructions that wrote
it, so new instructions write new profiles. `:claim` beside it is held by the
process writing it."""

CATALOG_OVERVIEW_KEY_TEMPLATE = "zory:store:{store_id}:catalog_overview:{taxonomy_version}"
STORE_TOPICS_KEY_TEMPLATE = "zory:store:{store_id}:knowledge_topics"
"""The store's shelf summary (`repositories/catalog_cache.py`): keyed by store
like every key here, so one shop's summary is never read for another."""

_SHOPPER = re.compile(r"\A([0-9a-f]{16})\.")
"""The shopper the platform names at the front of every conversation id it
sends: the first sixteen hex characters of the shopper's own opaque key, a dot,
then the widget's id for the chat. The console and direct calls name none."""


def shopper_of(session_id: str) -> str | None:
    """The shopper a conversation id names, or None when it names none."""
    match = _SHOPPER.match(session_id)
    return match.group(1) if match else None


def session_key(store_id: int, session_id: str) -> str:
    """The one place a session key is constructed.

    Validates on every call rather than trusting the transport to have done it.
    The API layer checks the same rule, which is duplication on purpose: this is
    the function that turns a string into a Redis address.
    """
    if not _SESSION_ID.fullmatch(session_id):
        raise InvalidRequestError(
            public_message="That session identifier is not valid.",
            session_id_length=len(session_id),
        )
    return KEY_TEMPLATE.format(store_id=store_id, session_id=session_id)


def cross_sell_plan_key(store_id: int, plan_version: str, product_id: int) -> str:
    return CROSS_SELL_PLAN_KEY_TEMPLATE.format(
        store_id=store_id, plan_version=plan_version, product_id=product_id
    )


def preferences_read_key(store_id: int, shopper: str) -> str:
    return PREFERENCES_READ_KEY_TEMPLATE.format(store_id=store_id, shopper=shopper)


def preferences_pending_key(person_ref: str) -> str:
    return PREFERENCES_PENDING_KEY_TEMPLATE.format(person_ref=person_ref)


def type_profile_key(written_by: str, family: str, kind: str) -> str:
    return TYPE_PROFILE_KEY_TEMPLATE.format(written_by=written_by, family=family, kind=kind)


def store_topics_key(store_id: int) -> str:
    return STORE_TOPICS_KEY_TEMPLATE.format(store_id=store_id)


def catalog_overview_key(store_id: int, taxonomy_version: str) -> str:
    return CATALOG_OVERVIEW_KEY_TEMPLATE.format(
        store_id=store_id, taxonomy_version=taxonomy_version
    )


class SessionStore:
    """Load a conversation, or replace it only if nobody else did first."""

    def __init__(self, client: Redis, settings: SessionSettings) -> None:
        self._client = client
        self._settings = settings

    async def load(self, store_id: int, session_id: str) -> SessionEnvelope | None:
        """The stored conversation, or None when there has never been one.

        `None` means the key is genuinely absent - a new conversation, or one
        whose TTL elapsed. Anything present but unreadable raises instead, so a
        caller cannot treat corruption as a fresh start.
        """
        key = session_key(store_id, session_id)
        raw = await self._read(key)
        if raw is None:
            return None
        return self._decode(raw, store_id=store_id)

    async def save_if_revision(
        self,
        store_id: int,
        session_id: str,
        *,
        expected_revision: int,
        envelope: SessionEnvelope,
    ) -> bool:
        """Write the next snapshot, but only over the revision we started from.

        Returns False when someone else committed first - never an exception,
        because losing the race is an ordinary outcome that the caller answers
        with a conflict rather than an error.

        `WATCH` covers the absent case too, which is what protects two
        simultaneous first requests: both see no key, both try to write
        revision 1, and the transaction of whichever runs second aborts because
        the key it was watching came into existence (M13 19).
        """
        key = session_key(store_id, session_id)
        payload = envelope.model_dump_json()
        ttl = self._settings.ttl_s

        try:
            async with asyncio.timeout(self._settings.operation_timeout_s):
                async with self._client.pipeline() as pipe:
                    await pipe.watch(key)
                    current = await pipe.get(key)
                    if not self._revision_matches(current, expected_revision, store_id):
                        # redis-py leaves `reset` and `multi` untyped; the
                        # transaction semantics they provide are the point of
                        # this method, so they are used and annotated here.
                        await pipe.reset()  # type: ignore[no-untyped-call]
                        return False

                    pipe.multi()  # type: ignore[no-untyped-call]
                    await pipe.set(key, payload, ex=ttl)
                    await pipe.execute()
        except WatchError:
            # The key changed between the check and the write. Whoever changed
            # it committed a turn we have not seen.
            logger.info(
                "session_save_conflict",
                store_id=store_id,
                expected_revision=expected_revision,
            )
            return False
        except TimeoutError as exc:
            raise SessionStoreUnavailableError(dependency="redis") from exc
        except RedisError as exc:
            logger.warning("session_save_failed", error_type=type(exc).__name__)
            raise SessionStoreUnavailableError(dependency="redis") from exc

        logger.info(
            "session_saved",
            store_id=store_id,
            session_revision=envelope.session_revision,
            ttl_s=ttl,
        )
        await self._remember_cart(store_id, session_id, envelope.state)
        return True

    # ── the shopper's cart, beside their conversations ──────────────────────

    async def shopper_cart(self, store_id: int, session_id: str) -> ShopperCart | None:
        """The cart this conversation's shopper last had in this store, or None.

        None also when the id names no shopper, the feature is off, or the
        record cannot be read: a convenience never fails a turn, and the
        conversation then keeps its own cart as before (CLAUDE.md 36).
        """
        shopper = shopper_of(session_id)
        if shopper is None or self._settings.shopper_cart_ttl_s == 0:
            return None
        key = SHOPPER_CART_KEY_TEMPLATE.format(store_id=store_id, shopper=shopper)
        try:
            raw = await self._read(key)
        except SessionStoreUnavailableError:
            logger.warning("shopper_cart_unavailable", store_id=store_id)
            return None
        if raw is None:
            return None
        try:
            return ShopperCart.model_validate_json(raw)
        except ValidationError:
            logger.warning("shopper_cart_unreadable", store_id=store_id)
            return None

    async def _remember_cart(self, store_id: int, session_id: str, state: AgentStateV1) -> None:
        """Keep the cart this turn committed for the shopper's next chat.

        After the session's own write, and never able to undo it: a turn the
        customer was told about stays committed even if this write fails.
        """
        shopper = shopper_of(session_id)
        ttl = self._settings.shopper_cart_ttl_s
        if shopper is None or ttl == 0:
            return
        interaction = state.product_interaction
        cart = ShopperCart(
            selected_product_ids=interaction.selected_product_ids,
            cart_quantities=interaction.cart_quantities,
            liked_product_ids=interaction.liked_product_ids,
            turned_down_product_ids=interaction.turned_down_product_ids,
            seen_product_ids=interaction.seen_product_ids,
        )
        key = SHOPPER_CART_KEY_TEMPLATE.format(store_id=store_id, shopper=shopper)
        memory = SHOPPER_MEMORY_KEY_TEMPLATE.format(store_id=store_id, shopper=shopper)
        try:
            async with asyncio.timeout(self._settings.operation_timeout_s):
                await self._client.set(key, cart.model_dump_json(), ex=ttl)
                # What they told us lives as long as their cart: every turn
                # renews both.
                await self._client.expire(memory, ttl)
        except (TimeoutError, RedisError) as exc:
            logger.warning(
                "shopper_cart_not_saved", store_id=store_id, error_type=type(exc).__name__
            )

    # ── what the shopper told us, beside their cart ─────────────────────────

    async def shopper_memory(self, store_id: int, session_id: str) -> ShopperMemory | None:
        """What this conversation's shopper told us before in this store, or
        None - also when the id names no shopper, the cart's lifetime is 0, or
        the record cannot be read: a convenience never fails a turn."""
        key = self._memory_key(store_id, session_id)
        if key is None:
            return None
        try:
            raw = await self._read(key)
        except SessionStoreUnavailableError:
            logger.warning("shopper_memory_unavailable", store_id=store_id)
            return None
        return self._memory(raw, store_id)

    async def change_shopper_memory(
        self,
        store_id: int,
        session_id: str,
        change: Callable[[ShopperMemory | None], ShopperMemory],
    ) -> None:
        """Write `change(record)` as the shopper's record, read and written
        in one transaction so two of their chats saving at once lose nothing.

        After the turn's own write and never able to undo it: a failure is
        logged and the chat goes on as it is today."""
        key = self._memory_key(store_id, session_id)
        if key is None:
            return
        ttl = self._settings.shopper_cart_ttl_s
        try:
            async with asyncio.timeout(self._settings.operation_timeout_s):
                for attempt in range(MEMORY_WRITE_ATTEMPTS):
                    if attempt:
                        # Jitter only, not security: spreads racing writers apart.
                        await asyncio.sleep(random.uniform(0, 0.01 * attempt))  # noqa: S311
                    try:
                        async with self._client.pipeline() as pipe:
                            await pipe.watch(key)
                            raw = await pipe.get(key)
                            text = raw if raw is None or isinstance(raw, str) else raw.decode()
                            current = self._memory(text, store_id)
                            if text is not None and current is None:
                                # Written by a newer version, or damaged: left as
                                # it is rather than replaced by this turn's change.
                                await pipe.reset()  # type: ignore[no-untyped-call]
                                return
                            record = change(current)
                            pipe.multi()  # type: ignore[no-untyped-call]
                            if record.empty:
                                await pipe.delete(key)
                            else:
                                await pipe.set(key, record.model_dump_json(), ex=ttl)
                            await pipe.execute()
                            return
                    except WatchError:
                        continue
        except (TimeoutError, RedisError, ValidationError) as exc:
            # A record the change cannot be written into is left as it was.
            logger.warning(
                "shopper_memory_not_saved", store_id=store_id, error_type=type(exc).__name__
            )
            return
        logger.warning("shopper_memory_not_saved", store_id=store_id, error_type="raced")

    def _memory_key(self, store_id: int, session_id: str) -> str | None:
        shopper = shopper_of(session_id)
        if shopper is None or self._settings.shopper_cart_ttl_s == 0:
            return None
        return SHOPPER_MEMORY_KEY_TEMPLATE.format(store_id=store_id, shopper=shopper)

    @staticmethod
    def _memory(raw: str | None, store_id: int) -> ShopperMemory | None:
        if raw is None:
            return None
        try:
            return ShopperMemory.model_validate_json(raw)
        except ValidationError:
            # Read as no record: the next change starts it again.
            logger.warning("shopper_memory_unreadable", store_id=store_id)
            return None

    # ── the parts that touch Redis or JSON ──────────────────────────────────

    async def _read(self, key: str) -> str | None:
        try:
            async with asyncio.timeout(self._settings.operation_timeout_s):
                value = await self._client.get(key)
        except TimeoutError as exc:
            raise SessionStoreUnavailableError(dependency="redis") from exc
        except RedisError as exc:
            logger.warning("session_load_failed", error_type=type(exc).__name__)
            raise SessionStoreUnavailableError(dependency="redis") from exc
        if value is None:
            return None
        # The client decodes responses, but a bytes value would still validate
        # fine and then compare unequal everywhere else.
        return value if isinstance(value, str) else value.decode()

    @staticmethod
    def _decode(raw: str, *, store_id: int) -> SessionEnvelope:
        """Stored bytes as a real envelope, or a controlled refusal.

        Validated through the actual contracts, so an agent state written by an
        older schema fails here rather than being coerced into a shape that
        happens to parse (M13 7).
        """
        try:
            return SessionEnvelope.model_validate_json(raw)
        except ValidationError as exc:
            # The payload itself is never logged: it is the customer's room and
            # conversation, and this is a diagnostic.
            logger.warning(
                "session_state_unreadable",
                store_id=store_id,
                error_count=len(exc.errors()),
            )
            raise SessionStateInvalidError(store_id=store_id) from exc

    @staticmethod
    def _revision_matches(current: str | bytes | None, expected: int, store_id: int) -> bool:
        """Whether what is stored now is still the revision we loaded.

        An absent key matches expectation zero and nothing else: expecting
        revision 4 and finding no key means the session expired underneath this
        request, which is a conflict rather than a licence to create it.
        """
        if current is None:
            return expected == 0
        text = current if isinstance(current, str) else current.decode()
        try:
            stored = SessionEnvelope.model_validate_json(text)
        except ValidationError as exc:
            raise SessionStateInvalidError(store_id=store_id) from exc
        return stored.session_revision == expected
