"""Profiles for product types no reviewed file names (CLAUDE.md 14.1): written
by a model at a vocabulary check, kept in Redis while the type is live, and
folded in beside the reviewed data - which never changes for a type it names."""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast

import pytest
from app.core.exceptions import LLMRequestError
from app.core.vocabulary import VocabularyRefresher, build_from
from app.integrations.postgres import Database
from app.repositories import vocabulary as repository
from app.repositories.sessions import type_profile_key
from app.repositories.type_profiles import TypeProfileStore
from app.repositories.vocabulary_copy import VocabularyCopy
from app.services.type_profiles import (
    PROMPT_VERSION,
    TypeProfileAnswer,
    TypeProfileWriter,
    TypeProfiling,
)
from app.taxonomy.compare_groups import load_compare_groups
from app.taxonomy.complements import load_complements
from app.taxonomy.dimensions import load_dimension_semantics
from app.taxonomy.rooms import load_room_pieces
from app.taxonomy.seating import load_seating_semantics
from app.taxonomy.tables import (
    FamilyRow,
    KindRow,
    ObservedRow,
    VocabularyTables,
    build_vocabulary,
)
from app.taxonomy.type_profiles import (
    ProfileCompanion,
    TypeProfile,
    apply_profiles,
    reviewed_mentions,
    unreviewed_types,
)
from fastapi import FastAPI
from redis.exceptions import ConnectionError as RedisConnectionError

from tests.conftest import build_settings
from tests.fixtures.vocabulary import snapshot

PEN = ObservedRow(family="stationery", kind="pen")
PENCIL = ObservedRow(family="stationery", kind="pencil")


def _with(**rows: Any) -> VocabularyTables:
    tables = snapshot()
    return tables.model_copy(
        update={name: (*getattr(tables, name), *extra) for name, extra in rows.items()}
    )


def _profile(kind: str, family: str = "stationery", **fields: Any) -> TypeProfile:
    return TypeProfile(family=family, kind=kind, written_by=PROMPT_VERSION, **fields)


def _folded(tables: VocabularyTables, *profiles: TypeProfile) -> Any:
    taxonomy = build_vocabulary(tables).taxonomy
    seating = load_seating_semantics(taxonomy=taxonomy)
    return apply_profiles(
        profiles,
        taxonomy=taxonomy,
        compare_groups=load_compare_groups(taxonomy=taxonomy),
        complements=load_complements(taxonomy=taxonomy),
        rooms=load_room_pieces(taxonomy=taxonomy, seating=seating),
        seating=seating,
        dimensions=load_dimension_semantics(taxonomy=taxonomy, by_side=True),
    )


# ── which types are profiled ────────────────────────────────────────────────


def test_only_types_no_reviewed_file_names_are_profiled() -> None:
    taxonomy = build_vocabulary(_with(observed=(PEN,))).taxonomy

    wanted = unreviewed_types(taxonomy)

    kinds = [kind for _, kind in wanted]
    assert "pen" in kinds and "dumbbell" in kinds
    assert not {"sofa", "bed", "carpet", "chair"} & set(kinds), "reviewed types keep their files"
    assert all(kind not in reviewed_mentions() for kind in kinds)


def test_types_still_without_arabic_are_profiled_first() -> None:
    taxonomy = build_vocabulary(_with(observed=(PEN,))).taxonomy

    wanted = unreviewed_types(taxonomy, first=[("stationery", "pen")])

    assert wanted[0] == ("stationery", "pen")


# ── folded in beside the reviewed data ──────────────────────────────────────


def test_a_new_type_joins_a_reviewed_compare_family_and_moves_nothing() -> None:
    tables = _with(observed=(ObservedRow(family="seating", kind="loveseat"),))

    folded = _folded(tables, _profile("loveseat", "seating", compares_with=("sofa",)))

    groups = folded.compare_groups
    assert groups.comparable("loveseat", "sofa")
    assert groups.comparable("loveseat", "sectional-sofa"), "the whole reviewed group"
    assert not groups.comparable("sofa", "chair"), "reviewed families stay as they were"
    assert groups.family("chair") == load_compare_groups().family("chair")


def test_new_types_that_name_each_other_are_one_family() -> None:
    folded = _folded(
        _with(observed=(PEN, PENCIL)),
        _profile("pen", compares_with=("pencil",)),
        _profile("pencil"),
    )

    assert folded.compare_groups.comparable("pen", "pencil")
    assert not folded.compare_groups.comparable("pen", "sofa")


def test_a_new_type_may_join_an_ungrouped_reviewed_type_without_moving_it() -> None:
    tables = _with(observed=(ObservedRow(family="tables", kind="side-cart"),))

    folded = _folded(tables, _profile("side-cart", "tables", compares_with=("service-table",)))

    assert folded.compare_groups.comparable("side-cart", "service-table")
    assert folded.compare_groups.family("service-table") == "service-table"


def test_two_reviewed_families_are_never_joined() -> None:
    tables = _with(observed=(ObservedRow(family="seating", kind="loveseat"),))

    folded = _folded(tables, _profile("loveseat", "seating", compares_with=("sofa", "chair")))

    assert folded.compare_groups.comparable("loveseat", "sofa"), "the first wins"
    assert not folded.compare_groups.comparable("loveseat", "chair")
    assert not folded.compare_groups.comparable("sofa", "chair")


def test_a_new_type_gets_its_own_companions_worded_for_chips() -> None:
    profile = _profile(
        "pen",
        goes_with=(
            ProfileCompanion(kind="storage-box", label="Storage Boxes", label_ar="صناديق تخزين"),
            ProfileCompanion(kind="pencil", label="pencils", label_ar="أقلام رصاص"),
        ),
    )

    folded = _folded(_with(observed=(PEN, PENCIL)), profile)

    companions = folded.complements.for_type("pen")
    assert [c.commerce_subcategory for c in companions] == ["storage-box", "pencil"]
    assert companions[0].commerce_category == "storage"
    assert companions[0].label == "storage boxes"
    assert companions[1].label_ar == "أقلام رصاص"
    assert folded.complements.for_type("sofa") == load_complements().for_type("sofa")


def test_what_the_vocabulary_does_not_allow_is_left_out() -> None:
    profile = _profile(
        "pen",
        compares_with=("sofa", "notebook"),
        goes_with=(
            ProfileCompanion(kind="quill", label="quills", label_ar="ريش"),
            ProfileCompanion(kind="cup", label="x" * 31, label_ar="أكواب"),
            ProfileCompanion(kind="plate", label="plates", label_ar="plates"),
            ProfileCompanion(kind="pen", label="pens", label_ar="أقلام"),
        ),
        room="kitchen",
        seats="one",
    )

    folded = _folded(_with(observed=(PEN,)), profile)

    assert folded.applied == ("pen",)
    assert folded.complements.for_type("pen") == ()
    assert folded.compare_groups.family("pen") == "pen"
    assert folded.rooms.one_room("pen") is None
    assert not folded.seating.seats_one("pen")
    assert len(folded.dropped) == 7


def test_a_profile_of_a_reviewed_or_gone_type_is_left_out_whole() -> None:
    folded = _folded(
        snapshot(),
        _profile("sofa", "seating", room="bedroom"),
        _profile("pen"),
    )

    assert folded.applied == ()
    assert folded.rooms.one_room("sofa") is None
    assert len(folded.dropped) == 2


def test_room_bought_once_flat_and_seats_are_added_for_the_new_type() -> None:
    tables = _with(
        observed=(
            ObservedRow(family="decor", kind="poster"),
            ObservedRow(family="seating", kind="bean-bag"),
            ObservedRow(family="seating", kind="bench-sofa"),
        )
    )

    folded = _folded(
        tables,
        _profile("poster", "decor", room="Living_Room", bought_once=True, flat=True),
        _profile("bean-bag", "seating", seats="one"),
        _profile("bench-sofa", "seating", seats="several"),
    )

    assert folded.rooms.one_room("poster") == "living room"
    assert "poster" in folded.rooms.bought_once
    assert folded.dimensions.is_flat("poster")
    assert folded.seating.seats_one("bean-bag")
    assert folded.seating.seats_several("bench-sofa")
    assert not folded.seating.is_combination_extra("bean-bag"), "never part of a combination"
    assert folded.rooms.one_room("bed") == "bedroom", "reviewed rooms stay"


def test_the_build_folds_profiles_in() -> None:
    tables = _with(observed=(PEN, PENCIL)).model_copy(
        update={"profiles": (_profile("pen", compares_with=("pencil",)),)}
    )

    build = build_from(tables, build_settings(), None)

    assert build.compare_groups.comparable("pen", "pencil")


# ── Arabic names and the version ────────────────────────────────────────────


def test_a_profile_names_a_new_type_in_arabic_until_the_tables_do() -> None:
    tables = _with(observed=(PEN,)).model_copy(
        update={"profiles": (_profile("pen", name_ar="قلم", family_name_ar="قرطاسية"),)}
    )

    built = build_vocabulary(tables)

    assert built.taxonomy.arabic("pen") == "قلم"
    assert built.taxonomy.arabic("stationery") == "قرطاسية"
    assert "type" not in built.in_english
    assert "family" not in built.in_english


def test_the_tables_arabic_wins_over_a_profile() -> None:
    tables = _with(
        families=(FamilyRow(name="stationery", arabic="أدوات مكتبية"),),
        kinds=(KindRow(name="pen", family="stationery", arabic="قلم حبر"),),
    ).model_copy(
        update={
            "profiles": (
                _profile("pen", name_ar="قلم", family_name_ar="قرطاسية"),
                _profile("cup", "kitchenware", name_ar="فنجان"),
            )
        }
    )

    built = build_vocabulary(tables)

    assert built.taxonomy.arabic("pen") == "قلم حبر"
    assert built.taxonomy.arabic("stationery") == "أدوات مكتبية"
    assert built.taxonomy.arabic("cup") != "فنجان"


def test_non_arabic_names_are_not_used() -> None:
    tables = _with(observed=(PEN,)).model_copy(
        update={"profiles": (_profile("pen", name_ar="pen", family_name_ar="ق" * 41),)}
    )

    built = build_vocabulary(tables)

    assert built.taxonomy.arabic("pen") is None
    assert built.taxonomy.arabic("stationery") is None


def test_a_new_profile_is_a_new_version_and_an_old_copy_still_loads() -> None:
    plain = _with(observed=(PEN,))
    profiled = plain.model_copy(update={"profiles": (_profile("pen"),)})
    old_copy = plain.model_dump(mode="json")
    old_copy.pop("profiles")

    assert profiled.version != plain.version
    assert VocabularyTables.model_validate(old_copy).profiles == ()
    assert VocabularyTables.model_validate_json(profiled.model_dump_json()) == profiled


# ── kept in Redis, written at a check ───────────────────────────────────────


class _Pipeline:
    def __init__(self, redis: _Redis) -> None:
        self._redis = redis
        self._calls: list[tuple[str, str]] = []

    async def __aenter__(self) -> _Pipeline:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    def get(self, key: str) -> None:
        self._calls.append(("get", key))

    def expire(self, key: str, seconds: int) -> None:
        self._calls.append(("expire", key))
        self._redis.expiries[key] = seconds

    async def execute(self) -> list[Any]:
        if self._redis.down:
            raise RedisConnectionError("down")
        return [
            self._redis.data.get(key) if call == "get" else key in self._redis.data
            for call, key in self._calls
        ]


class _Redis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.expiries: dict[str, int] = {}
        self.down = False

    def pipeline(self, *, transaction: bool) -> _Pipeline:
        return _Pipeline(self)

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(
        self, key: str, value: str, *, nx: bool = False, ex: int | None = None
    ) -> bool | None:
        if self.down:
            raise RedisConnectionError("down")
        if nx and key in self.data:
            return None
        self.data[key] = value
        if ex is not None:
            self.expiries[key] = ex
        return True


class _Model:
    """Answers for the type named in the brief; refuses those in `failing`."""

    def __init__(
        self, answers: dict[str, dict[str, Any]], failing: frozenset[str] = frozenset()
    ) -> None:
        self.answers = answers
        self.failing = failing
        self.asked: list[str] = []

    @property
    def model(self) -> str:
        return "test-model"

    async def parse(self, *, instructions: str, user_input: str, schema: Any) -> Any:
        found = re.search(r"Type to describe: (\S+)", user_input)
        assert found is not None
        kind = found.group(1)
        self.asked.append(kind)
        if kind in self.failing:
            raise LLMRequestError(reason="refused")
        base: dict[str, Any] = {
            "name_ar": "",
            "family_name_ar": "",
            "compares_with": [],
            "goes_with": [],
            "room": None,
            "bought_once": False,
            "flat": False,
            "seats": "unknown",
        }
        return TypeProfileAnswer.model_validate({**base, **self.answers.get(kind, {})})


class _Database:
    def __init__(self, tables: VocabularyTables) -> None:
        self.tables = tables

    @asynccontextmanager
    async def session(self) -> Any:
        yield SimpleNamespace(tables=self.tables)


@pytest.fixture(autouse=True)
def _served_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    async def tables(self: Any) -> VocabularyTables:
        served: VocabularyTables = self._session.tables
        return served

    monkeypatch.setattr(repository.VocabularyRepository, "tables", tables)


SETTINGS = build_settings(vocabulary={"type_profiles": {"per_refresh": 2, "ttl_s": 7200}})


def _refresher(
    tables: VocabularyTables, redis: _Redis, model: _Model
) -> tuple[VocabularyRefresher, _Database]:
    profiles = SETTINGS.vocabulary.type_profiles
    store = TypeProfileStore(
        cast(Any, redis),
        written_by=PROMPT_VERSION,
        ttl_s=profiles.ttl_s,
        retry_after_s=profiles.retry_after_s,
        timeout_s=1,
    )
    profiling = TypeProfiling(store, TypeProfileWriter(cast(Any, model), profiles), profiles)
    database = _Database(tables)
    refresher = VocabularyRefresher(
        cast(Database, database),
        VocabularyCopy(cast(Any, redis), timeout_s=1),
        SETTINGS,
        None,
        profiling,
    )
    return refresher, database


def _app(build: Any) -> FastAPI:
    app = FastAPI()
    app.state.resources = build
    return app


def _key(kind: str, family: str = "stationery") -> str:
    return type_profile_key(PROMPT_VERSION, family, kind)


PEN_ANSWER = {
    "name_ar": "قلم",
    "family_name_ar": "قرطاسية",
    "compares_with": ["pencil", "sofa"],
    "goes_with": [{"kind": "storage-box", "label": "storage boxes", "label_ar": "صناديق"}],
}


async def test_startup_never_writes_and_a_check_writes_a_few() -> None:
    redis, model = _Redis(), _Model({"pen": PEN_ANSWER})
    refresher, _ = _refresher(_with(observed=(PEN, PENCIL)), redis, model)

    build = await refresher.at_startup()

    assert model.asked == [], "startup waits for no model"
    assert build.taxonomy.arabic("pen") is None
    app = _app(build)

    assert await refresher.check(app) is True

    assert model.asked == ["pen", "pencil"], "types without Arabic first, two a check"
    resources = app.state.resources
    assert resources.taxonomy.arabic("pen") == "قلم"
    assert resources.compare_groups.comparable("pen", "pencil")
    assert [c.commerce_subcategory for c in resources.complements.for_type("pen")] == [
        "storage-box"
    ]
    saved = TypeProfile.model_validate_json(redis.data[_key("pen")])
    assert saved.compares_with == ("pencil",), "checked before it is kept"
    assert redis.expiries[_key("pen")] == 7200


async def test_a_profile_is_renewed_at_every_check_that_finds_its_type() -> None:
    redis, model = _Redis(), _Model({})
    redis.data[_key("pen")] = _profile("pen", name_ar="قلم").model_dump_json()
    refresher, _ = _refresher(_with(observed=(PEN,)), redis, model)

    build = await refresher.at_startup()

    assert build.taxonomy.arabic("pen") == "قلم"
    redis.expiries.clear()
    await refresher.check(_app(build))
    assert redis.expiries[_key("pen")] == 7200, "kept another ttl from now"


async def test_a_type_that_is_gone_is_no_longer_read_or_renewed() -> None:
    redis, model = _Redis(), _Model({})
    redis.data[_key("pen")] = _profile("pen", name_ar="قلم").model_dump_json()
    refresher, database = _refresher(_with(observed=(PEN,)), redis, model)
    app = _app(await refresher.at_startup())
    database.tables = snapshot()
    redis.expiries.clear()

    await refresher.check(app)

    assert _key("pen") not in redis.expiries, "left to expire on its own"
    assert not app.state.resources.taxonomy.is_subcategory("pen")


async def test_redis_down_keeps_the_profiles_in_use_and_writes_nothing() -> None:
    redis, model = _Redis(), _Model({})
    redis.data[_key("pen")] = _profile("pen", name_ar="قلم").model_dump_json()
    refresher, _ = _refresher(_with(observed=(PEN, PENCIL)), redis, model)
    app = _app(await refresher.at_startup())
    version = refresher.version
    redis.down = True

    assert await refresher.check(app) is False

    assert refresher.version == version
    assert app.state.resources.taxonomy.arabic("pen") == "قلم"
    assert model.asked == []


async def test_a_type_another_process_is_writing_is_left_to_it() -> None:
    redis, model = _Redis(), _Model({"pen": PEN_ANSWER})
    redis.data[_key("pen") + ":claim"] = "1"
    refresher, _ = _refresher(_with(observed=(PEN,)), redis, model)
    app = _app(await refresher.at_startup())

    await refresher.check(app)

    assert "pen" not in model.asked
    assert _key("pen") not in redis.data


async def test_a_failed_profile_is_tried_again_only_after_its_claim_expires() -> None:
    redis, model = _Redis(), _Model({}, failing=frozenset({"pen"}))
    refresher, _ = _refresher(_with(observed=(PEN,)), redis, model)
    app = _app(await refresher.at_startup())

    await refresher.check(app)
    await refresher.check(app)

    assert model.asked.count("pen") == 1
    assert _key("pen") not in redis.data
    assert redis.expiries[_key("pen") + ":claim"] == SETTINGS.vocabulary.type_profiles.retry_after_s


async def test_without_profiling_the_vocabulary_is_the_tables_alone() -> None:
    database = _Database(_with(observed=(PEN,)))
    refresher = VocabularyRefresher(
        cast(Database, database), VocabularyCopy(cast(Any, _Redis()), 1), SETTINGS, None
    )

    build = await refresher.at_startup()

    assert build.taxonomy.arabic("pen") is None
    assert build.compare_groups.family("pen") == "pen"
