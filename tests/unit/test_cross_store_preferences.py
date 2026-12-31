"""A verified shopper's preferences, carried from store to store.

Zory keeps one copy per person (a widget visitor with a verified email). A new
chat reads it with the shopper's forwarded widget token; what a turn changes
waits in Redis and is saved for many shoppers at once, every few minutes, and
only what differs from Zory's copy. These tests stand in for Zory with a small
in-memory copy of its routes, and use the real session store, read record,
waiting list and flusher over an in-memory Redis.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from app.core.config import (
    FurnitureFinderSettings,
    SessionSettings,
    Settings,
    ShopperPreferencesSettings,
)
from app.core.lifespan import _shopper_preferences_client
from app.integrations.zory_preferences import (
    PREFERENCES_PATH,
    SAVE_MANY_PATH,
    ZoryPreferencesClient,
)
from app.repositories.preferences_pending import PendingPreferences
from app.repositories.preferences_read import PreferencesReads
from app.repositories.sessions import (
    PREFERENCES_FLUSH_LOCK_KEY,
    PREFERENCES_PENDING_SET_KEY,
    SessionStore,
    session_key,
)
from app.schemas.agent_state import RememberedRoom, ShopperMemory, ShopperNote
from app.schemas.chat import ChatRequest
from app.schemas.furniture_finder import ShopperCredentials
from app.services.chat_runtime import ChatRuntime
from app.services.cross_store_preferences import (
    CrossStorePreferences,
    carried,
    with_carried,
)
from app.services.preferences_flush import PreferencesFlusher
from pydantic import SecretStr
from redis.asyncio import Redis
from redis.exceptions import WatchError

STORE_A = 50
STORE_B = 151
SHOPPER = "0123456789abcdef"
TOKEN = "widget-token-for-huda"
CREDENTIALS = ShopperCredentials(
    token=SecretStr(TOKEN),
    widget_key="zory-widget",
    store_public_id="store-50",
    origin="https://shop.example.com",
)
BEIGE = ShopperMemory(colours=("Beige",), styles=("Modern",))
OLIVE = ShopperMemory(colours=("Olive",), styles=("Modern",))


def chat(name: str) -> str:
    return f"{SHOPPER}.{name}"


def forgotten(**fields: Any) -> ShopperMemory:
    """A record as "forget everything" leaves it - one forget, asked now and
    not yet told to Zory - holding `fields` said after."""
    now = datetime.now(UTC)
    return ShopperMemory(forgets=1, forgotten_at=now, forget_to_share=now, **fields)


# ── an in-memory Redis with the commands used here ──────────────────────────


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.ttls_ms: dict[str, int] = {}
        self.races = 0

    async def get(self, key: str) -> str | None:
        value = self.values.get(key)
        return value if isinstance(value, str) or value is None else None

    async def set(
        self, key: str, value: str, ex: int | None = None, px: int | None = None, nx: bool = False
    ) -> bool | None:
        if nx and key in self.values:
            return None
        self.values[key] = value
        self.ttls_ms[key] = px if px is not None else (ex or 0) * 1000
        return True

    async def exists(self, key: str) -> int:
        return int(key in self.values)

    async def expire(self, key: str, seconds: int) -> int:
        if key not in self.values:
            return 0
        self.ttls_ms[key] = seconds * 1000
        return 1

    async def delete(self, *keys: str) -> int:
        return sum(self.values.pop(k, None) is not None for k in keys)

    async def sadd(self, key: str, member: str) -> int:
        members = self.values.setdefault(key, set())
        added = member not in members
        members.add(member)
        return int(added)

    async def srem(self, key: str, member: str) -> int:
        members = self.values.get(key, set())
        removed = member in members
        members.discard(member)
        if not members:
            self.values.pop(key, None)
        return int(removed)

    async def scard(self, key: str) -> int:
        return len(self.values.get(key, set()))

    async def srandmember(self, key: str, count: int) -> list[str]:
        return sorted(self.values.get(key, set()))[:count]

    async def scan_iter(self, match: str) -> AsyncIterator[str]:
        for key in list(self.values):
            if fnmatchcase(key, match):
                yield key

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self._redis = redis
        self._queued: list[tuple[str, tuple[Any, ...]]] = []

    async def __aenter__(self) -> FakePipeline:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def watch(self, *_: str) -> None:
        return None

    async def get(self, key: str) -> str | None:
        return await self._redis.get(key)

    async def reset(self) -> None:
        self._queued.clear()

    def multi(self) -> None:
        self._queued.clear()

    async def set(self, key: str, value: str, ex: int | None = None, px: int | None = None) -> None:
        self._queued.append(("set", (key, value, ex, px)))

    async def delete(self, *keys: str) -> None:
        self._queued.append(("delete", keys))

    async def sadd(self, key: str, member: str) -> None:
        self._queued.append(("sadd", (key, member)))

    async def srem(self, key: str, member: str) -> None:
        self._queued.append(("srem", (key, member)))

    async def execute(self) -> None:
        if self._redis.races:
            self._redis.races -= 1
            self._queued.clear()
            raise WatchError("a watched key changed")
        for command, args in self._queued:
            if command == "set":
                key, value, ex, px = args
                await self._redis.set(key, value, ex=ex, px=px)
            elif command == "delete":
                await self._redis.delete(*args)
            elif command == "sadd":
                await self._redis.sadd(*args)
            else:
                await self._redis.srem(*args)


# ── an in-memory Zory ───────────────────────────────────────────────────────


class FakeZory:
    """Zory's preferences routes for one person, kept in memory: newest and
    different section wins, a forget leaves only when they asked, a save read
    before the latest forget is refused - as the backend does."""

    REF = "1:signed-ref"

    def __init__(self, *, eligible: bool = True, status: int = 200) -> None:
        self.eligible = eligible
        self.status = status
        self.sections: dict[str, dict[str, Any]] = {}
        self.forgotten_at: datetime | None = None
        self.clock = datetime.now(UTC)
        self.requests: list[httpx.Request] = []

    def tick(self) -> datetime:
        """Zory's clock: in step with this service's, as the network time
        service keeps both, and never the same instant twice."""
        self.clock = max(datetime.now(UTC), self.clock + timedelta(microseconds=1))
        return self.clock

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"detail": "no"})
        if request.url.path == SAVE_MANY_PATH:
            return self._save_many(request)
        if not self.eligible:
            return httpx.Response(200, json={"eligible": False})
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "eligible": True,
                    "sections": self.sections,
                    "forgotten_at": self.forgotten_at.isoformat() if self.forgotten_at else None,
                    "read_at": self.tick().isoformat(),
                    "person_ref": self.REF,
                },
            )
        self.sections = {}
        self.forgotten_at = self.tick()
        return httpx.Response(
            200,
            json={
                "eligible": True,
                "forgotten": True,
                "forgotten_at": self.forgotten_at.isoformat(),
            },
        )

    def _save_many(self, request: httpx.Request) -> httpx.Response:
        results = {}
        for person in json.loads(request.content)["people"]:
            ref = person["person_ref"]
            read_at = datetime.fromisoformat(person["read_at"])
            if self.forgotten_at is not None and read_at < self.forgotten_at:
                results[ref] = "forgotten_since_read"
                continue
            saved = False
            for name, section in person["sections"].items():
                held = self.sections.get(name)
                if held is not None and (
                    held["value"] == section["value"] or held["at"] >= section["at"]
                ):
                    continue
                self.sections[name] = section
                saved = True
            results[ref] = "saved" if saved else "unchanged"
        return httpx.Response(200, json={"results": results})

    def client(self) -> ZoryPreferencesClient:
        return ZoryPreferencesClient(
            "https://zory.test",
            3.0,
            transport=httpx.MockTransport(self.handler),
        )

    def calls(self, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path == path]


class World:
    """One shopper, Zory and one Redis holding every store's records."""

    def __init__(self, zory: FakeZory | None = None) -> None:
        self.zory = zory or FakeZory()
        self.redis = FakeRedis()
        self.settings = SessionSettings()
        self.preference_settings = ShopperPreferencesSettings()
        self.sessions = SessionStore(cast(Redis, self.redis), self.settings)
        self.client = self.zory.client()

    def pending(self) -> PendingPreferences:
        return PendingPreferences(
            cast(Redis, self.redis),
            self.preference_settings.pending_ttl_s,
            self.settings.operation_timeout_s,
        )

    def preferences(self) -> CrossStorePreferences:
        reads = PreferencesReads(
            cast(Redis, self.redis),
            self.settings.shopper_cart_ttl_s,
            self.settings.operation_timeout_s,
        )
        return CrossStorePreferences(self.client, reads, self.pending())

    def flusher(self) -> PreferencesFlusher:
        return PreferencesFlusher(self.pending(), self.client, self.preference_settings)

    async def flush(self) -> int:
        return await self.flusher().flush()

    async def record(self, store_id: int, session_id: str) -> ShopperMemory | None:
        return await self.sessions.shopper_memory(store_id, session_id)

    async def turn(
        self,
        store_id: int,
        session_id: str,
        change: ShopperMemory | None = None,
        *,
        shopper: ShopperCredentials | None = CREDENTIALS,
        handed_over: bool = False,
    ) -> None:
        """One chat turn: read before, the turn writes `change` into the
        record (as `remember_turn` would), the chat is saved, kept after."""
        preferences = self.preferences()
        await preferences.before_turn(
            self.sessions,
            store_id=store_id,
            session_id=session_id,
            shopper=shopper,
            chat_is_new=session_key(store_id, session_id) not in self.redis.values,
            handed_over=handed_over,
        )
        if change is not None:
            await self.sessions.change_shopper_memory(store_id, session_id, lambda _: change)
        self.redis.values[session_key(store_id, session_id)] = '{"session_revision": 1}'
        await preferences.after_turn(
            self.sessions, store_id=store_id, session_id=session_id, shopper=shopper
        )

    def waiting(self) -> int:
        return len(self.redis.values.get(PREFERENCES_PENDING_SET_KEY, set()))


# ── what travels ────────────────────────────────────────────────────────────


def test_a_room_travels_without_this_stores_design_and_delivery_stays_here() -> None:
    record = ShopperMemory(
        rooms=(RememberedRoom(room="Living room", head_count=4, design=(7, 9), in_cart=True),),
        notes=(
            ShopperNote(topic="household", words="two cats"),
            ShopperNote(topic="delivery", words="Riyadh"),
        ),
    )

    sections = carried(record)

    (room,) = sections["rooms"]
    assert {"design", "in_cart", "finished"}.isdisjoint(room)
    assert (room["room"], room["head_count"]) == ("Living room", 4)
    assert sections["notes"] == [{"topic": "household", "words": "two cats"}]


def test_what_zory_sends_keeps_this_stores_design_and_delivery_note() -> None:
    here = ShopperMemory(
        rooms=(RememberedRoom(room="Living room", design=(7,), in_cart=True),),
        notes=(ShopperNote(topic="delivery", words="Jeddah"),),
    )

    merged = with_carried(
        here,
        {
            "rooms": [{"room": "living room", "head_count": 6}],
            "notes": [{"topic": "home", "words": "rented flat"}],
            "taste": {"colours": ["Olive"]},
        },
    )

    assert merged is not None
    assert merged.rooms[0].head_count == 6
    assert (merged.rooms[0].design, merged.rooms[0].in_cart) == ((7,), True)
    assert [n.topic for n in merged.notes] == ["home", "delivery"]
    assert merged.colours == ("Olive",)


def test_a_section_that_does_not_read_is_left_as_this_store_has_it() -> None:
    merged = with_carried(BEIGE, {"taste": "not a taste", "first_name": "Huda"})

    assert merged is not None
    assert merged.colours == ("Beige",)
    assert merged.first_name == "Huda"


# ── carried from store to store, saved in bulk ──────────────────────────────


async def test_what_they_said_in_one_store_reaches_the_next_once_saved() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)

    await world.flush()
    await world.turn(STORE_B, chat("b1"))

    record = await world.record(STORE_B, chat("b1"))
    assert record is not None
    assert (record.colours, record.styles) == (("Beige",), ("Modern",))


async def test_a_turn_writes_nothing_to_zory_until_the_flush() -> None:
    world = World()

    await world.turn(STORE_A, chat("a1"), BEIGE)

    assert world.zory.calls(SAVE_MANY_PATH) == []
    assert world.zory.sections == {}
    assert world.waiting() == 1


async def test_many_turns_wait_as_one_entry_and_one_request_saves_the_newest() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.turn(STORE_A, chat("a1"), OLIVE)
    await world.turn(STORE_A, chat("a1"), OLIVE.model_copy(update={"first_name": "Huda"}))

    await world.flush()

    (request,) = world.zory.calls(SAVE_MANY_PATH)
    (person,) = json.loads(request.content)["people"]
    assert sorted(person["sections"]) == ["first_name", "taste"]
    assert world.zory.sections["taste"]["value"]["colours"] == ["Olive"]
    assert world.waiting() == 0


async def test_a_change_back_to_what_zory_holds_is_never_sent() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.flush()
    await world.turn(STORE_B, chat("b1"))
    world.zory.requests.clear()

    await world.turn(STORE_B, chat("b1"), OLIVE)
    await world.turn(STORE_B, chat("b1"), BEIGE)
    flushed = await world.flush()

    assert flushed == 0
    assert world.zory.calls(SAVE_MANY_PATH) == []
    assert world.waiting() == 0


async def test_a_turn_that_changes_nothing_waits_for_nothing() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.flush()
    world.zory.requests.clear()

    await world.turn(STORE_A, chat("a1"))
    await world.turn(STORE_A, chat("a1"), BEIGE)

    assert world.waiting() == 0
    assert await world.flush() == 0


async def test_zory_is_read_only_when_a_chat_starts() -> None:
    world = World()

    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.turn(STORE_A, chat("a1"), OLIVE)
    await world.turn(STORE_A, chat("a1"))

    assert len([r for r in world.zory.requests if r.method == "GET"]) == 1


async def test_the_newer_word_wins_between_stores() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.turn(STORE_B, chat("b1"), OLIVE)
    await world.flush()

    await world.turn(STORE_A, chat("a2"))

    record = await world.record(STORE_A, chat("a2"))
    assert record is not None
    assert record.colours == ("Olive",)


async def test_when_zory_cannot_be_reached_everything_waits_for_the_next_round() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    world.zory.status = 503

    assert await world.flush() == 0
    assert world.waiting() == 1

    world.zory.status = 200
    await world.flush()
    assert world.zory.sections["taste"]["value"]["colours"] == ["Beige"]
    assert world.waiting() == 0


async def test_a_change_made_while_saving_waits_for_the_next_round() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    pending = world.pending()
    ((ref, sent),) = await pending.waiting(10)

    await world.turn(STORE_A, chat("a1"), OLIVE)
    await pending.settle(ref, sent)

    assert world.waiting() == 1


async def test_one_process_flushes_at_a_time() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    world.redis.values[PREFERENCES_FLUSH_LOCK_KEY] = "another process"

    assert await world.flush() == 0
    assert world.zory.calls(SAVE_MANY_PATH) == []
    assert world.waiting() == 1


async def test_a_flush_is_due_after_the_interval_or_once_enough_wait() -> None:
    world = World()
    assert not await world.flusher().due()

    await world.turn(STORE_A, chat("a1"), BEIGE)
    assert not await world.flusher().due()

    world.preference_settings = world.preference_settings.model_copy(update={"flush_at_pending": 1})
    assert await world.flusher().due()


@pytest.mark.parametrize(
    ("zory", "shopper"),
    [
        (FakeZory(eligible=False), CREDENTIALS),
        (FakeZory(status=503), CREDENTIALS),
        (FakeZory(), None),
    ],
    ids=["not_a_verified_visitor", "zory_down", "no_forwarded_token"],
)
async def test_without_a_verified_shopper_this_store_keeps_its_own_memory(
    zory: FakeZory, shopper: ShopperCredentials | None
) -> None:
    world = World(zory)

    await world.turn(STORE_A, chat("a1"), BEIGE, shopper=shopper)

    assert world.waiting() == 0
    assert await world.record(STORE_A, chat("a1")) == BEIGE


async def test_the_token_is_only_used_to_read_and_never_kept() -> None:
    world = World()

    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.flush()

    read = world.zory.calls(PREFERENCES_PATH)[0]
    assert read.headers["Authorization"] == f"Bearer {TOKEN}"
    assert read.headers["X-Zory-Widget-Key"] == "zory-widget"
    assert read.headers["X-Zory-Widget-Store-Id"] == "store-50"
    assert read.headers["Origin"] == "https://shop.example.com"
    (save,) = world.zory.calls(SAVE_MANY_PATH)
    assert "Authorization" not in save.headers
    assert TOKEN not in json.dumps(world.redis.values, default=list)


# ── forgetting ──────────────────────────────────────────────────────────────


async def test_forgetting_clears_zory_at_once_and_what_was_waiting() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.flush()
    await world.turn(STORE_A, chat("a1"), OLIVE)

    await world.turn(STORE_A, chat("a1"), forgotten())

    assert world.zory.sections == {}
    assert world.waiting() == 0
    record = await world.record(STORE_A, chat("a1"))
    assert record is not None
    assert record.forget_to_share is None


async def test_forgetting_in_one_store_clears_the_other_stores_copy_on_its_next_chat() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.flush()
    await world.turn(STORE_B, chat("b1"))
    assert await world.record(STORE_B, chat("b1")) is not None

    await world.turn(STORE_A, chat("a1"), forgotten())
    await world.turn(STORE_B, chat("b2"))

    record = await world.record(STORE_B, chat("b2"))
    assert record is not None
    assert record.remembers_nothing
    assert record.forgets == 1


async def test_what_is_said_after_forgetting_is_kept_and_saved() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.flush()
    await world.turn(STORE_A, chat("a1"), forgotten())

    await world.turn(STORE_A, chat("a1"), ShopperMemory(colours=("Olive",), forgets=1))
    await world.flush()
    await world.turn(STORE_B, chat("b1"))

    assert world.zory.sections["taste"]["value"]["colours"] == ["Olive"]
    record = await world.record(STORE_B, chat("b1"))
    assert record is not None
    assert record.colours == ("Olive",)


async def test_a_change_waiting_from_before_a_forget_elsewhere_is_never_saved() -> None:
    """Store A's change waits; Huda asks store B to forget everything; the
    flush then sends A's change - Zory refuses it, and it is not kept."""
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.turn(STORE_B, chat("b1"), forgotten())
    await world.turn(STORE_A, chat("a1"), OLIVE)

    await world.flush()

    assert world.zory.sections == {}
    assert world.waiting() == 0


# ── switched on only when configured, and in a chat turn ────────────────────


def test_the_client_is_on_by_default_wherever_a_zory_host_is_known() -> None:
    finder = FurnitureFinderSettings(
        zory_base_url="https://zory.test", stored_image_base_url="https://images.test"
    )
    default = Settings.model_construct(
        shopper_preferences=ShopperPreferencesSettings(), furniture_finder=finder
    )
    off = default.model_copy(
        update={"shopper_preferences": ShopperPreferencesSettings(enabled=False)}
    )
    hostless = default.model_copy(update={"furniture_finder": None})
    own_host = hostless.model_copy(
        update={"shopper_preferences": ShopperPreferencesSettings(zory_base_url="https://z.test")}
    )

    assert isinstance(_shopper_preferences_client(default), ZoryPreferencesClient)
    assert _shopper_preferences_client(off) is None
    assert _shopper_preferences_client(hostless) is None
    assert isinstance(_shopper_preferences_client(own_host), ZoryPreferencesClient)


def _runtime(world: World, preferences: CrossStorePreferences | None) -> ChatRuntime:
    return ChatRuntime(
        cast(Any, None),
        cast(Any, SimpleNamespace(store_cart_mirror=None)),
        world.sessions,
        world.settings,
        shopper=CREDENTIALS,
        preferences=preferences,
    )


async def test_a_new_chat_in_another_store_starts_from_what_they_said() -> None:
    world = World()
    await world.turn(STORE_A, chat("a1"), BEIGE)
    await world.flush()

    loaded = await _runtime(world, world.preferences()).load_session(
        ChatRequest(session_id=chat("b1"), store_id=STORE_B, message="hi")
    )

    state = loaded.envelope.state
    assert state.from_before is not None
    assert state.from_before.colours == ("Beige",)


async def test_switched_off_a_chat_never_asks_zory() -> None:
    world = World()

    await _runtime(world, None).load_session(
        ChatRequest(session_id=chat("b1"), store_id=STORE_B, message="hi")
    )

    assert world.zory.requests == []
