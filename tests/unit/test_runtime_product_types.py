"""Product types read at runtime beyond the tables (CLAUDE.md 6.2, 14.1).

A store can sell kinds the tables were never filled for - a pen, a drill. The
pipeline then files such a product under a family and type it proposed itself,
and the vocabulary reads that pair from the products: live, searched and
checked like any other type, in English until it has a row of its own."""

from __future__ import annotations

from typing import Any

import pytest
from app.core.exceptions import UnknownCommerceCategoryError
from app.schemas.query import build_constrained_interpretation
from app.taxonomy.tables import ObservedRow, VocabularyTables, build_vocabulary
from pydantic import ValidationError

from tests.conftest import build_settings
from tests.fixtures.vocabulary import snapshot

PEN = ObservedRow(family="stationery", kind="pen")
DRILL = ObservedRow(family="tools", kind="cordless-drill")


def _with(*observed: ObservedRow) -> VocabularyTables:
    return snapshot().model_copy(update={"observed": observed})


def _interpretation(**fields: Any) -> dict[str, Any]:
    return {"commerce_category": None, "commerce_subcategory": None, "attributes": [], **fields}


def test_a_type_the_products_carry_is_live_in_a_new_family() -> None:
    built = build_vocabulary(_with(PEN, DRILL))

    assert built.taxonomy.is_pair("stationery", "pen")
    assert built.taxonomy.category_of("cordless-drill") == "tools"
    assert built.taxonomy.arabic("pen") is None, "read in English until it has a row"
    assert "pen" in built.in_english["type"]
    assert "stationery" in built.in_english["family"]
    # the tables' own vocabulary is untouched
    base = build_vocabulary(snapshot()).taxonomy
    for category in base.categories:
        assert built.taxonomy.subcategories(category) == base.subcategories(category)


def test_a_new_type_under_a_family_the_tables_hold() -> None:
    family = sorted(build_vocabulary(snapshot()).taxonomy.categories)[0]

    built = build_vocabulary(_with(ObservedRow(family=family, kind="brand-new-kind")))

    assert built.taxonomy.is_pair(family, "brand-new-kind")


def test_what_names_no_kind_of_product_is_left_out() -> None:
    taxonomy = build_vocabulary(snapshot()).taxonomy
    family = sorted(taxonomy.categories)[0]
    listed = sorted(taxonomy.subcategories(family))[0]
    other_family = sorted(taxonomy.categories)[1]
    rows = (
        ObservedRow(family="other", kind="pen"),  # placeholder family
        ObservedRow(family="stationery", kind="misc"),  # placeholder type
        ObservedRow(family="Stationery Items", kind="pen"),  # not a slug
        ObservedRow(family="stationery", kind="pen/pencil"),
        ObservedRow(family="a-b-c-d-e-f", kind="pen"),  # too long
        ObservedRow(family=other_family, kind=listed),  # filed by the tables elsewhere
    )

    built = build_vocabulary(_with(*rows))

    assert not built.taxonomy.is_category("other")
    assert not built.taxonomy.is_subcategory("misc")
    assert not built.taxonomy.is_subcategory("pen/pencil")
    assert built.taxonomy.category_of(listed) == family, "a listed type keeps its own family"
    assert len(built.skipped) == len(rows)


def test_one_type_one_family_the_first_pair_wins() -> None:
    built = build_vocabulary(_with(PEN, ObservedRow(family="writing", kind="pen")))

    assert built.taxonomy.category_of("pen") == "stationery"
    assert not built.taxonomy.is_category("writing")


def test_the_agents_schema_takes_the_new_type_and_still_refuses_an_invented_one() -> None:
    built = build_vocabulary(_with(PEN))
    model = build_constrained_interpretation(built.taxonomy, built.attributes)

    model.model_validate(
        _interpretation(commerce_category="stationery", commerce_subcategory="pen")
    )
    with pytest.raises(ValidationError):
        model.model_validate(
            _interpretation(commerce_category="stationery", commerce_subcategory="pencil")
        )
    with pytest.raises(UnknownCommerceCategoryError):
        build_vocabulary(snapshot()).taxonomy.validate_pair("stationery", "pen")


def test_the_version_follows_the_types_read_from_the_products() -> None:
    assert _with(PEN).version != snapshot().version
    assert _with(PEN).version == _with(PEN).version
    assert _with(PEN, DRILL).version != _with(PEN).version


def test_a_copy_saved_before_types_were_read_still_loads() -> None:
    old = snapshot().model_dump(mode="json")
    old.pop("observed", None)

    loaded = VocabularyTables.model_validate(old)

    assert loaded.observed == ()
    assert loaded.version == snapshot().version


def test_reading_types_from_the_products_is_on_and_can_be_switched_off() -> None:
    assert build_settings().vocabulary.observed_types_max > 0
    assert build_settings(vocabulary={"observed_types_max": 0}).vocabulary.observed_types_max == 0
