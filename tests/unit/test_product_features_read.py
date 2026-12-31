"""Product features read from the database (CLAUDE.md 39): live as soon as
their rows are, and - switched off - as if they did not exist."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest
from app.core import vocabulary as runtime
from app.core.exceptions import CatalogSchemaError
from app.core.vocabulary import VocabularyRefresher, build_from, team_models
from app.db.catalog_schema import product_features_readable, verify_product_features_schema
from app.db.tables import PRODUCT_FEATURE_COLUMNS
from app.integrations.postgres import Database
from app.repositories.vocabulary_copy import VocabularyCopy
from app.taxonomy.features import FeatureRow, FeatureType, build_features
from app.taxonomy.tables import VocabularyTables, build_vocabulary
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.conftest import build_settings
from tests.fixtures.features import FEATURE_ROWS, features
from tests.fixtures.vocabulary import snapshot

ON = build_settings(products={"features_enabled": True})
OFF = build_settings(products={"features_enabled": False})
UNSET = build_settings()


def test_features_follow_the_database_unless_set() -> None:
    assert UNSET.products.features_enabled is None


def test_the_version_without_features_is_the_one_it_always_was() -> None:
    assert "features" not in json.loads(snapshot().model_dump_json())
    with_features = snapshot().model_copy(update={"features": FEATURE_ROWS})
    assert with_features.version != snapshot().version
    assert VocabularyTables.model_validate_json(with_features.model_dump_json()) == with_features


def test_each_type_has_its_own_features() -> None:
    built = build_vocabulary(snapshot().model_copy(update={"features": FEATURE_ROWS})).features

    assert [f.name for f in built.of("bed")] == ["headboard_type", "storage", "slat_count"]
    assert built.of("no-such-kind") == () == built.of(None)
    headboard = built.find("bed", "Headboard type")
    assert headboard is not None and headboard.is_filter
    assert headboard.arabic_value("tufted") == "مبطن بأزرار"
    assert built.find("sofa", "headboard_type") is None


@pytest.mark.parametrize(
    ("name", "said", "stored"),
    [
        ("headboard_type", "Tufted", ("tufted",)),
        ("headboard_type", "padded", ()),
        ("storage", "yes", (True,)),
        ("storage", "without", (False,)),
        ("storage", "maybe", ()),
        ("slat_count", "12", (12,)),
        ("slat_count", "2.5", (2.5,)),
        ("slat_count", "many", ()),
    ],
)
def test_words_find_a_stored_value_by_spelling_only(
    name: str, said: str, stored: tuple[Any, ...]
) -> None:
    feature = features().find("bed", name)
    assert feature is not None
    assert feature.stored(said) == stored


def test_two_stored_spellings_of_one_value_are_both_found() -> None:
    row = FeatureRow.model_validate(
        {
            "kind": "sofa",
            "name": "shape",
            "type": "enum",
            "options": [{"value": "l-shape"}, {"value": "l shape"}],
        }
    )
    shape = build_features((row,), []).find("sofa", "shape")
    assert shape is not None
    assert shape.stored("L-Shape") == ("l-shape", "l shape")
    assert shape.arabic_value("l-shape") is None, "read in English until its Arabic arrives"


def test_a_row_of_an_unknown_type_is_left_out_not_refused() -> None:
    skipped: list[str] = []
    built = build_features((FeatureRow(kind="sofa", name="shape", type="colour"),), skipped)
    assert not built
    assert len(skipped) == 1
    assert FeatureType("enum") is FeatureType.ENUM


def test_switched_off_builds_the_same_tools() -> None:
    tables = snapshot()
    models = team_models(OFF)
    assert build_from(tables, OFF, models).features.of("bed") == ()
    assert build_from(tables.model_copy(update={"features": FEATURE_ROWS}), ON, models).features.of(
        "bed"
    )


class _Copy:
    async def load(self) -> VocabularyTables:
        return snapshot().model_copy(update={"features": FEATURE_ROWS})

    async def save(self, tables: VocabularyTables) -> None: ...


@pytest.mark.parametrize(("settings", "kept"), [(ON, True), (UNSET, True), (OFF, False)])
async def test_a_copy_saved_with_features_is_read_without_them_when_off(
    monkeypatch: pytest.MonkeyPatch, settings: Any, kept: bool
) -> None:
    async def down(self: VocabularyRefresher, **_: Any) -> VocabularyTables:
        raise OperationalError("", {}, Exception())

    monkeypatch.setattr(runtime.VocabularyRefresher, "_read", down)
    refresher = VocabularyRefresher(
        cast(Database, None), cast(VocabularyCopy, _Copy()), settings, None
    )
    build = await refresher.at_startup()
    assert bool(build.features) is kept
    assert (refresher.version == snapshot().version) is not kept


class _Columns:
    def __init__(self, without: str | None = None) -> None:
        self._without = without

    async def execute(self, _: object, names: dict[str, Any]) -> list[tuple[str]]:
        table = names["table_name"]
        return [
            (name,) for name in PRODUCT_FEATURE_COLUMNS[table] if f"{table}.{name}" != self._without
        ]


async def test_readable_only_with_everything_they_read() -> None:
    assert await product_features_readable(cast(AsyncConnection, _Columns()))
    for table, columns in PRODUCT_FEATURE_COLUMNS.items():
        for column in columns:
            lacking = cast(AsyncConnection, _Columns(without=f"{table}.{column}"))
            assert not await product_features_readable(lacking)


async def test_switched_on_too_early_stops_startup_and_says_why() -> None:
    await verify_product_features_schema(cast(AsyncConnection, _Columns()))
    with pytest.raises(CatalogSchemaError) as raised:
        await verify_product_features_schema(
            cast(AsyncConnection, _Columns(without="core_product.attributes"))
        )
    assert raised.value.context["missing_columns"] == ["attributes"]
