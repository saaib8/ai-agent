"""The fit form (behaviour simulator scenario 01, agreed 2026-12-29): what is on
it, how its answers are read back and saved before Nora measures, and where its
two buttons go (docs/fit-form-plan.md)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

import pytest
from app.agents.payloads import FitFormShown, ProductShown
from app.agents.screen import presentation
from app.agents.screen_actions import tap_of
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1, RoomProjectState
from app.schemas.catalog_overview import CatalogOverview, SubcategoryShelf
from app.schemas.chat import ChatRequest
from app.schemas.dimensions import DimensionStatus, DimensionUnit, NormalisedDimensions
from app.schemas.fit_form import FitFormAction, FitFormRecord
from app.schemas.geometry import RoomMeasurementRole
from app.schemas.language import ReplyLanguage
from app.schemas.product import CommerceClassification, ProductCandidate
from app.schemas.room_form import RoomFormAction
from app.schemas.session import new_session
from app.services.card_labels import card_labels
from app.services.chat_runtime import _with_fit_form
from app.services.fit_form import build_fit_form, read_fit_form
from app.services.room_form import rectangle
from app.services.session_turns import LoadedSession
from app.taxonomy.rooms import load_room_pieces
from app.taxonomy.seating import load_seating_semantics
from pydantic import ValidationError

from tests.unit.agents.fakes import (
    CONTEXT,
    OFF_SCREEN,
    TAXONOMY,
    _state,
    agent_services,
    real_loop,
    tool_context,
)

LOOP = real_loop()
EN, AR = ReplyLanguage.EN, ReplyLanguage.AR
ROOMS = load_room_pieces(taxonomy=TAXONOMY, seating=load_seating_semantics(taxonomy=TAXONOMY))
SIZED = NormalisedDimensions(
    length_cm=Decimal("260"),
    width_cm=Decimal("100"),
    height_cm=Decimal("78"),
    unit=DimensionUnit.CENTIMETRE,
    status=DimensionStatus.NORMALISED,
)


def _shelf(category: str, kind: str) -> SubcategoryShelf:
    return SubcategoryShelf(
        commerce_category=category,
        commerce_subcategory=kind,
        active_count=10,
        price_minimum=Decimal(500),
        price_maximum=Decimal(9000),
    )


class _Shelves:
    """A store that furnishes a living room and a bedroom, and nothing else."""

    async def overview(self, context: Any) -> CatalogOverview:
        return CatalogOverview(
            store_id=CONTEXT.store_id,
            currency="SAR",
            shelves=(
                _shelf(TAXONOMY.category_of("sofa") or "", "sofa"),
                _shelf(TAXONOMY.category_of("bed") or "", "bed"),
            ),
        )


class _Hydration:
    def __init__(self, subcategory: str = "sofa", sized: bool = True) -> None:
        self.subcategory = subcategory
        self.sized = sized

    async def hydrate_ids(self, product_ids: Any, context: Any) -> tuple[ProductCandidate, ...]:
        family = TAXONOMY.category_of(self.subcategory) or "seating"
        return tuple(
            ProductCandidate(
                product_id=p,
                name_english="4 Seater Boucle Sofa - Warm Taupe",
                name_arabic="كنبة بوكليه 4 مقاعد - توبا دافئ",
                price_amount=Decimal(3990),
                price_unit="SAR",
                image_url=f"https://example.test/{p}.jpg",
                product_url=f"https://example.test/{p}",
                commerce=CommerceClassification(category=family, subcategory=self.subcategory),
                dimensions=SIZED
                if self.sized
                else NormalisedDimensions(status=DimensionStatus.ABSENT),
                main_color="Beige",
                styles=("Modern",),
            )
            for p in product_ids
        )


ON_SCREEN = _state(presented=(10, OFF_SCREEN), selected=())
"""The second card on screen is the product asked about."""


async def _ask(
    state: AgentStateV1, *, subcategory: str = "sofa", sized: bool = True, language: Any = EN
) -> tuple[Any, TurnWork]:
    services = agent_services(
        capabilities=cast(Any, _Shelves()),
        hydration=cast(Any, _Hydration(subcategory, sized)),
        room_pieces=ROOMS,
    )
    tool = LOOP._registry.get("ask_fit_form")
    assert tool is not None and tool.handler is not None
    assert tool.owners == frozenset({AgentPersona.NORA})
    work = TurnWork.starting(state)
    work.working = AgentPersona.NORA
    args = tool.args.model_validate({"about": {"kind": "presented_ordinal", "position": 2}})
    context = tool_context(services, language=language)
    return await tool.handler(args, context, work), work


def _loaded(state: AgentStateV1) -> LoadedSession:
    return LoadedSession(
        envelope=new_session().model_copy(update={"state": state}),
        loaded_revision=0,
        existed=True,
    )


def _answer(action: FitFormAction) -> ChatRequest:
    return ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Check if it fits",
        fit_form_action=action,
    )


# ── what is on the form ─────────────────────────────────────────────────────


def test_the_form_asks_the_room_while_it_is_unknown_in_the_reply_language() -> None:
    form, record = build_fit_form(
        number=1,
        product_id=7,
        product_name="Warm Taupe",
        labels=card_labels(AR),
        language=AR,
        rooms=("living room", "bedroom"),
        room_known=None,
    )

    assert form.title == "هل يناسب Warm Taupe غرفتك؟"
    assert [c.key for c in form.room_choices] == ["living_room", "bedroom"]
    assert [c.label for c in form.room_choices] == ["غرفة المعيشة", "غرفة النوم"]
    assert form.submit_label == "تحقق من المقاس" and form.skip_label == "تخطَّ الآن"
    assert record.rooms == {"living_room": "living room", "bedroom": "bedroom"}


def test_a_known_room_is_left_off_and_kept_for_the_answers() -> None:
    form, record = build_fit_form(
        number=1,
        product_id=7,
        product_name="Warm Taupe",
        labels=card_labels(EN),
        language=EN,
        rooms=("living room", "bedroom"),
        room_known="bedroom",
    )

    assert form.title == "Check if Warm Taupe fits"
    assert form.room_label is None and form.room_choices == ()
    assert record.room == "bedroom" and record.rooms == {}


async def test_nora_shows_the_form_when_the_room_size_is_unknown() -> None:
    outcome, work = await _ask(ON_SCREEN)

    assert outcome.status is ToolStatus.OK
    assert isinstance(outcome.payload, FitFormShown)
    form = outcome.payload.form
    assert form.title == "Check if 4 Seater Boucle Sofa - Warm Taupe fits"
    # The rooms this store furnishes - every must-have stocked.
    assert [c.key for c in form.room_choices] == ["living_room", "bedroom"]
    assert outcome.facts["form_shows"] == ["room", "size", "note"]
    assert outcome.state.fit_form == FitFormRecord(
        number=1,
        product_id=OFF_SCREEN,
        rooms={"living_room": "living room", "bedroom": "bedroom"},
    )
    # "It", once the answers come, is the product the form checks.
    assert outcome.state.product_interaction.focused_product_id == OFF_SCREEN
    work.record(
        ToolRecord(
            agent=AgentPersona.NORA,
            tool="ask_fit_form",
            status=outcome.status,
            payload=outcome.payload,
        ),
        outcome.state,
    )
    shown = presentation(work, outcome.state, (), EN)
    assert shown is not None and shown.fit_form == form


async def test_a_bed_needs_no_room_question() -> None:
    outcome, _ = await _ask(ON_SCREEN, subcategory="bed")

    assert outcome.payload.form.room_choices == ()
    assert outcome.state.fit_form.room == "bedroom"


async def test_a_room_size_on_record_is_measured_at_once() -> None:
    room = RoomProjectState(room_type="living room", geometry=rectangle(Decimal(400), Decimal(500)))

    outcome, _ = await _ask(ON_SCREEN.model_copy(update={"room_project": room}))

    assert outcome.status is ToolStatus.REFUSED and outcome.code == "room_size_known"


async def test_a_product_with_no_listed_size_has_nothing_to_check() -> None:
    outcome, _ = await _ask(ON_SCREEN, sized=False)

    assert outcome.status is ToolStatus.REFUSED and outcome.code == "no_listed_size"


# ── reading the answers back ────────────────────────────────────────────────

RECORD = FitFormRecord(number=2, product_id=7, rooms={"living_room": "living room"})


def test_check_fit_reads_the_room_and_its_size_in_centimetres() -> None:
    answers = read_fit_form(
        RECORD,
        FitFormAction(
            form=2, room="living_room", length_m=Decimal("4"), width_m=Decimal("5.5"), note="door"
        ),
    )

    assert answers is not None and not answers.skipped
    assert answers.room == "living room" and answers.note == "door"
    assert answers.geometry is not None
    assert answers.geometry.of(RoomMeasurementRole.ROOM_WIDTH)[0].centimetres == Decimal(550)


def test_an_old_form_or_a_room_it_never_offered_is_not_read() -> None:
    assert read_fit_form(RECORD, FitFormAction(form=1, skip=True)) is None
    answers = read_fit_form(RECORD, FitFormAction(form=2, room="kitchen"))
    assert answers is not None and answers.room is None and answers.geometry is None


def test_a_turn_carries_the_fit_form_or_another_action_never_both() -> None:
    with pytest.raises(ValidationError):
        ChatRequest(
            session_id="s",
            store_id=CONTEXT.store_id,
            message="hi",
            fit_form_action=FitFormAction(form=1, skip=True),
            room_form_action=RoomFormAction(form=1),
        )


# ── saved before Nora runs, and sent straight to her ────────────────────────


def test_check_fit_saves_the_room_and_its_size_before_nora_runs() -> None:
    state = AgentStateV1(fit_form=RECORD)
    action = FitFormAction(form=2, room="living_room", length_m=Decimal("4"), width_m=Decimal("5"))

    saved = _with_fit_form(_answer(action), _loaded(state), ROOMS).envelope.state

    room = saved.room_project
    assert room is not None
    assert room.room_type == "living room" and room.room_kind == "living_room"
    assert room.geometry is not None
    assert room.geometry.of(RoomMeasurementRole.ROOM_LENGTH)[0].centimetres == Decimal(400)


def test_a_room_being_designed_is_never_given_up_for_a_fit_check() -> None:
    bedroom = RoomProjectState(room_type="bedroom", room_kind="bedroom", pieces=())
    designing = bedroom.model_copy(update={"in_cart": True})
    state = AgentStateV1(fit_form=RECORD, room_project=designing)
    action = FitFormAction(form=2, room="living_room", length_m=Decimal("4"), width_m=Decimal("5"))

    saved = _with_fit_form(_answer(action), _loaded(state), ROOMS).envelope.state

    assert saved.room_project == designing
    tap = tap_of(_answer(action), state)
    # Its size still reaches Nora, with the answers.
    assert tap is not None and tap.event.answers is not None
    assert tap.event.answers["size"] == "4 x 5 m"


def test_skip_for_now_saves_nothing_about_the_room() -> None:
    state = AgentStateV1(fit_form=RECORD)

    saved = _with_fit_form(
        _answer(FitFormAction(form=2, skip=True)), _loaded(state), ROOMS
    ).envelope.state

    assert saved.room_project is None


def test_both_buttons_go_straight_to_nora() -> None:
    state = AgentStateV1(fit_form=RECORD)

    checked = tap_of(
        _answer(
            FitFormAction(
                form=2,
                room="living_room",
                length_m=Decimal("4.0"),
                width_m=Decimal("5"),
                note="a door on the long wall",
            )
        ),
        state,
    )
    skipped = tap_of(_answer(FitFormAction(form=2, skip=True)), state)

    assert checked is not None and checked.runs == "ask_fit_form"
    assert checked.event.button == "fit_form_answers"
    assert checked.event.answers == {
        "product": "the product in focus",
        "room": "living room",
        "size": "4 x 5 m",
        "note": "a door on the long wall",
    }
    assert skipped is not None and skipped.runs == "ask_fit_form"
    assert skipped.event.button == "fit_check_skipped"


async def test_a_fit_check_of_one_product_is_answered_beside_its_card() -> None:
    services = agent_services(
        capabilities=cast(Any, _Shelves()),
        hydration=cast(Any, _Hydration()),
        room_pieces=ROOMS,
    )
    room = RoomProjectState(room_type="living room", geometry=rectangle(Decimal(400), Decimal(500)))
    tool = LOOP._registry.get("measure_fit")
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(ON_SCREEN.model_copy(update={"room_project": room}))
    work.working = AgentPersona.NORA
    args = tool.args.model_validate({"about": [{"kind": "presented_ordinal", "position": 2}]})

    outcome = await tool.handler(args, tool_context(services), work)

    assert outcome.status is ToolStatus.OK
    assert isinstance(outcome.payload, ProductShown)
    assert outcome.payload.product.presented_ordinal == 2
    assert outcome.state.product_interaction.focused_product_id == OFF_SCREEN
