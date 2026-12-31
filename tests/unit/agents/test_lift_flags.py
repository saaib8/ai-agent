"""A tool's own flags written inside `search` are moved back beside it."""

from __future__ import annotations

from typing import Any

import pytest
from app.agents.tools.base import ToolArgs
from app.agents.tools.catalog import build_registry
from app.agents.tools.lift_flags import lift_misplaced_flags
from app.agents.tools.schemas import ToolSchemas
from app.schemas.query import build_constrained_interpretation
from app.taxonomy.rooms import load_room_pieces
from app.taxonomy.seating import load_seating_semantics
from pydantic import Field, ValidationError

from tests.unit.agents.fakes import ATTRIBUTES, TAXONOMY

REGISTRY = build_registry(
    ToolSchemas(
        interpretation=build_constrained_interpretation(TAXONOMY, ATTRIBUTES),
        attributes=ATTRIBUTES,
        room_pieces=load_room_pieces(
            taxonomy=TAXONOMY, seating=load_seating_semantics(taxonomy=TAXONOMY)
        ),
    )
)
BED = {"commerce_category": "bedroom", "commerce_subcategory": "bed"}


def _args(tool: str) -> type[Any]:
    found = REGISTRY.get(tool)
    assert found is not None
    return found.args


@pytest.mark.parametrize("tool", ["search_products", "ask_product_form", "ask_about"])
def test_a_flag_written_inside_search_is_refused_without_the_lift(tool: str) -> None:
    raw: dict[str, Any] = {"search": {**BED, "earlier_budget": False}}
    if tool == "ask_product_form":
        raw["questions"] = ["colours", "styles"]

    with pytest.raises(ValidationError):
        _args(tool).model_validate(raw)

    args = _args(tool).model_validate(lift_misplaced_flags(tool, _args(tool), raw))

    assert args.earlier_budget is False
    assert args.search.commerce_subcategory == "bed"


def test_every_misplaced_flag_of_a_search_is_moved_with_its_value() -> None:
    raw = {
        "search": {
            **BED,
            "earlier_budget": False,
            "earlier_sizes": False,
            "with_related_types": False,
        }
    }

    args = _args("search_products").model_validate(
        lift_misplaced_flags("search_products", _args("search_products"), raw)
    )

    assert (args.earlier_budget, args.earlier_sizes, args.with_related_types) == (
        False,
        False,
        False,
    )


def test_a_value_already_beside_search_wins_and_the_copy_inside_goes() -> None:
    raw = {"search": {**BED, "earlier_budget": True}, "earlier_budget": False}

    lifted = lift_misplaced_flags("search_products", _args("search_products"), raw)

    assert lifted == {"search": BED, "earlier_budget": False}


def test_arguments_in_the_right_place_are_returned_as_they_are() -> None:
    raw = {"search": BED, "earlier_budget": False}

    assert lift_misplaced_flags("search_products", _args("search_products"), raw) is raw


def test_a_key_that_is_not_one_of_the_tools_fields_stays_and_is_still_refused() -> None:
    raw = {"search": {**BED, "budget_please": 3000}}

    lifted = lift_misplaced_flags("search_products", _args("search_products"), raw)

    assert lifted is raw
    with pytest.raises(ValidationError):
        _args("search_products").model_validate(lifted)


class NoSearch(ToolArgs):
    times: int = Field(ge=1)


def test_a_tool_without_a_search_object_is_left_alone() -> None:
    raw = {"times": 2}

    assert lift_misplaced_flags("count", NoSearch, raw) is raw
    assert lift_misplaced_flags("count", NoSearch, "not a dict") == "not a dict"
