"""Beside a designed room code draws its next steps - Swap a product, Add
finishing pieces, Add remaining products or Add the room to my cart - and after
the room goes into the cart, Go to my cart and Design another room
(docs/room-one-form-plan.md)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from app.agents.payloads import RoomShown
from app.agents.screen import presentation
from app.agents.screen_actions import tap_of
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.core.exceptions import TaxonomyConfigurationError
from app.schemas.acquisition import BundleAcquisition
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import (
    AgentStateV1,
    BundleItemState,
    BundleItemStatus,
    ProductInteractionState,
    RoomProjectState,
)
from app.schemas.bundle import BundleStatus
from app.schemas.bundle_action import AddRoomToCartAction, RoomDoneAction
from app.schemas.bundle_presentation import (
    GroundedBundleItem,
    GroundedBundlePresentation,
    GroundedBundleTotals,
)
from app.schemas.chat import ChatRequest
from app.schemas.language import ReplyLanguage
from app.schemas.product import CommerceClassification
from app.schemas.text_choice import TextReplyChoice
from app.taxonomy.rooms import _form

from tests.unit.agents.fakes import CONTEXT

SOFA, RUG, LAMP = 1, 2, 3
WRITTEN = (TextReplyChoice(label="Change a piece", value="Change a piece"),)


def _piece(ref: int, kind: str, *, locked: bool = False) -> GroundedBundleItem:
    return GroundedBundleItem(
        grounding_ref=ref,
        name_english=f"{kind} {ref}",
        image_url=f"https://example.test/{ref}.jpg",
        product_url=f"https://example.test/{ref}",
        commerce=CommerceClassification(category="seating", subcategory=kind),
        quantity=1,
        acquisition=BundleAcquisition.TO_BUY,
        locked=locked,
        unit_price=Decimal(1000),
        price_unit="SAR",
        new_spend_line_total=Decimal(1000),
    )


def _room(*, within_budget: bool = True) -> GroundedBundlePresentation:
    return GroundedBundlePresentation(
        status=BundleStatus.COMPLETE,
        items=(_piece(1, "sofa", locked=True), _piece(2, "carpet"), _piece(3, "floor-lamp")),
        totals=GroundedBundleTotals(
            new_spend_total=Decimal(3000),
            currency="SAR",
            budget_max_amount=Decimal(9000) if within_budget else Decimal(2000),
            budget_currency="SAR",
            within_budget=within_budget,
        ),
    )


def _state(*cart: int, in_cart: bool = False) -> AgentStateV1:
    return AgentStateV1(
        product_interaction=ProductInteractionState(selected_product_ids=cart),
        room_project=RoomProjectState(
            room_type="living room",
            room_kind="living_room",
            bundle_items=tuple(
                BundleItemState(
                    line_id=n,
                    product_id=product,
                    quantity=1,
                    acquisition=BundleAcquisition.TO_BUY,
                    status=(
                        BundleItemStatus.LOCKED if product == SOFA else BundleItemStatus.SUGGESTED
                    ),
                )
                for n, product in enumerate((SOFA, RUG, LAMP), start=1)
            ),
            next_bundle_line_id=4,
            in_cart=in_cart,
        ),
    )


def _shown(
    state: AgentStateV1,
    *,
    room: GroundedBundlePresentation | None = None,
    language: ReplyLanguage = ReplyLanguage.EN,
) -> object:
    work = TurnWork.starting(state)
    work.record(
        ToolRecord(
            agent=AgentPersona.NORA,
            tool="design_room",
            status=ToolStatus.OK,
            payload=RoomShown(room=room or _room()),
        )
    )
    return presentation(work, state, WRITTEN, language, show="room")


def test_beside_a_room_around_their_sofa_code_draws_its_next_steps() -> None:
    shown = _shown(_state(SOFA))

    assert shown is not None
    assert [(c.label, c.value) for c in shown.choices] == [  # type: ignore[attr-defined]
        ("Add remaining products", "Add the rest of the room to my cart"),
        ("Swap a product", "I'd like to swap a product in the room"),
        ("Add finishing pieces", "Add finishing pieces to the room"),
    ], "never the reply's own chips"
    assert [c.highlight for c in shown.choices] == [True, False, False]  # type: ignore[attr-defined]
    add, finishing = shown.choices[0], shown.choices[2]  # type: ignore[attr-defined]
    assert finishing.bundle_action is not None
    assert finishing.bundle_action.kind == "finishing_touches"
    assert add.bundle_action is not None and add.bundle_action.kind == "add_to_cart"
    assert [item.in_cart for item in shown.room.items] == [True, False, False]  # type: ignore[attr-defined]


def test_a_room_with_nothing_in_the_cart_offers_the_whole_room() -> None:
    shown = _shown(_state())

    assert shown is not None
    labels = [c.label for c in shown.choices]  # type: ignore[attr-defined]
    assert labels == ["Add the room to my cart", "Swap a product", "Add finishing pieces"]
    assert [c.highlight for c in shown.choices] == [True, False, False]  # type: ignore[attr-defined]
    assert not any(item.in_cart for item in shown.room.items)  # type: ignore[attr-defined]


def test_the_rooms_chips_read_in_arabic() -> None:
    shown = _shown(_state(SOFA), language=ReplyLanguage.AR)

    assert shown is not None
    assert [c.label for c in shown.choices] == [  # type: ignore[attr-defined]
        "أضف باقي المنتجات",
        "استبدل منتجًا",
        "أضف لمسات نهائية",
    ]
    assert [c.highlight for c in shown.choices] == [True, False, False]  # type: ignore[attr-defined]


def test_a_room_over_its_budget_keeps_the_replys_own_question() -> None:
    shown = _shown(_state(), room=_room(within_budget=False))

    assert shown is not None
    assert [c.label for c in shown.choices] == ["Change a piece"]  # type: ignore[attr-defined]


def test_a_room_in_the_cart_draws_none_of_its_chips() -> None:
    shown = _shown(_state(SOFA, RUG, LAMP, in_cart=True))

    assert shown is not None
    assert not any(item.in_cart for item in shown.room.items)  # type: ignore[attr-defined]
    assert [c.label for c in shown.choices] == ["Change a piece"]  # type: ignore[attr-defined]


def test_after_the_room_goes_in_the_cart_its_cart_and_the_next_room() -> None:
    state = _state(SOFA, RUG, LAMP, in_cart=True)
    work = TurnWork.starting(state)
    work.record(
        ToolRecord(
            agent=AgentPersona.SALMAN,
            tool="add_room_to_cart",
            status=ToolStatus.OK,
            facts={"added": ["carpet 2", "floor-lamp 3"]},
        )
    )

    english = presentation(work, state, WRITTEN, ReplyLanguage.EN)
    arabic = presentation(work, state, WRITTEN, ReplyLanguage.AR)

    assert english is not None and arabic is not None
    assert [(c.label, c.value) for c in english.choices] == [
        ("Go to my cart", "Show me my cart"),
        ("Design another room", "I'd like to design another room"),
    ]
    assert [c.highlight for c in english.choices] == [True, False], "their cart, filled"
    another = english.choices[1]
    assert another.bundle_action is not None and another.bundle_action.kind == "room_done"
    assert [c.label for c in arabic.choices] == ["اذهب إلى سلتي", "صمّم غرفة أخرى"]
    assert [c.highlight for c in arabic.choices] == [True, False]


def _tap(action: AddRoomToCartAction | RoomDoneAction) -> object:
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Add the room to my cart",
        bundle_action=action,
    )
    return tap_of(request)


def test_adding_the_room_and_designing_another_are_fixed_commands() -> None:
    from tests.unit.agents.fakes import real_loop

    registry = real_loop()._registry
    add, another = _tap(AddRoomToCartAction()), _tap(RoomDoneAction())

    assert add is not None and add.runs == "add_room_to_cart"  # type: ignore[attr-defined]
    assert another is not None and another.runs == "finish_room"  # type: ignore[attr-defined]
    for tool in ("add_room_to_cart", "finish_room"):
        found = registry.get(tool)
        assert found is not None and found.owners == frozenset({AgentPersona.SALMAN}), (
            "one owner, so the turn starts with Salman and no model guesses"
        )


def test_a_reply_asking_its_own_question_beside_the_room_keeps_its_chips() -> None:
    state = _state(SOFA)
    work = TurnWork.starting(state)
    work.record(
        ToolRecord(
            agent=AgentPersona.NORA,
            tool="show_room",
            status=ToolStatus.OK,
            payload=RoomShown(room=_room()),
        )
    )
    asked = (
        TextReplyChoice(label="The rug", value="Swap the rug"),
        TextReplyChoice(label="The floor lamp", value="Swap the floor lamp"),
    )

    shown = presentation(work, state, asked, ReplyLanguage.EN, show="room", asks=True)

    assert shown is not None and shown.room is not None
    assert [c.label for c in shown.choices] == ["The rug", "The floor lamp"]


def test_a_room_the_store_took_only_part_of_keeps_the_replys_offer() -> None:
    state = _state(SOFA, RUG, in_cart=True)
    work = TurnWork.starting(state)
    work.record(
        ToolRecord(
            agent=AgentPersona.SALMAN,
            tool="add_room_to_cart",
            status=ToolStatus.OK,
            facts={
                "added": ["carpet 2"],
                "refused_by_store": [{"name": "floor-lamp 3", "reason": "out_of_stock"}],
            },
        )
    )
    offer = (TextReplyChoice(label="Show similar lamps", value="Show me similar floor lamps"),)

    shown = presentation(work, state, offer, ReplyLanguage.EN, asks=True)

    assert shown is not None
    assert [c.label for c in shown.choices] == ["Show similar lamps"], "a cut is never silent"


@pytest.mark.parametrize(
    "raw",
    [
        {"living room": {"seats": {"1-2": 2}, "colours": True}},
        {"living room": {"seats": {"1-2": 0}}},
        {"living room": {"seats": {"1-2": True}}},
        {"living room": {"purpose": "yes"}},
        ["living room"],
    ],
)
def test_the_room_files_form_block_is_checked_at_load(raw: object) -> None:
    with pytest.raises(TaxonomyConfigurationError):
        _form(raw, Path("room_pieces_v1.yaml"))
