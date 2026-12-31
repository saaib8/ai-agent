"""The room form: what is on it, how its answers are read back, and that the
budget, size, seats and purpose are saved before Nora runs
(docs/room-form-plan.md, docs/room-one-form-plan.md)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any

from app.agents.screen_actions import tap_of
from app.agents.work import TurnWork
from app.core.config import RoomFormSettings
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1, ProductInteractionState
from app.schemas.catalog_overview import CatalogOverview, SubcategoryShelf
from app.schemas.chat import ChatRequest
from app.schemas.geometry import RoomMeasurementRole
from app.schemas.language import ReplyLanguage
from app.schemas.room_form import YOU_DECIDE, RoomFormAction
from app.services.card_labels import card_labels
from app.services.product_display import ProductDisplayWords
from app.services.room_form import FormKnown, build_room_form, read_room_form
from app.taxonomy.rooms import load_room_pieces
from app.taxonomy.seating import load_seating_semantics

from tests.unit.agents.fakes import (
    ATTRIBUTES,
    CONTEXT,
    TAXONOMY,
    agent_services,
    real_loop,
    tool_context,
)

LOOP = real_loop()
WORDS = ProductDisplayWords(TAXONOMY, ATTRIBUTES)
SETTINGS = RoomFormSettings()


def _shelf(kind: str, count: int, **extra: Any) -> SubcategoryShelf:
    return SubcategoryShelf(
        commerce_category="seating",
        commerce_subcategory=kind,
        active_count=count,
        price_minimum=Decimal(900),
        price_maximum=Decimal(9000),
        **extra,
    )


OVERVIEW = CatalogOverview(
    store_id=CONTEXT.store_id,
    currency="SAR",
    shelves=(
        _shelf("sofa", 40, colours=("Beige", "Grey"), styles=("Modern", "Japandi")),
        _shelf("chair", 8, colours=("Olive",), styles=("Bohemian",)),
    ),
)


NOTHING_KNOWN = FormKnown()


def _form(known: FormKnown = NOTHING_KNOWN, language: ReplyLanguage = ReplyLanguage.EN) -> Any:
    built = build_room_form(
        number=1,
        settings=SETTINGS,
        labels=card_labels(language),
        words=WORDS,
        language=language,
        overview=OVERVIEW,
        main_kinds=("sofa", "sectional-sofa", "sofa-set"),
        known=known,
    )
    assert built is not None
    return built


def test_the_form_asks_budget_size_colours_and_style() -> None:
    form, record = _form()

    assert [q.kind for q in form.questions] == ["budget", "size", "colours", "style"]
    budget = form.questions[0]
    assert budget.required
    assert [c.key for c in budget.choices] == ["5000", "10000", "15000", "20000"]
    assert budget.choices[1].label == "10,000 SAR"
    # The size is one question, the room's dimensions: two boxes, no chips.
    assert form.questions[1].label == "Room dimensions"
    assert form.questions[1].choices == ()
    assert record.sizes == {}
    sides = form.questions[1].dimensions
    assert sides is not None and (sides.length_label, sides.unit) == ("Length", "m")
    assert form.questions[1].placeholder is None
    # Only what the room's main piece is stocked in - not the chair's.
    assert [c.key for c in form.questions[2].choices] == ["Beige", "Grey"]
    assert form.questions[2].placeholder is None
    assert [c.key for c in form.questions[3].choices] == ["Modern", "Japandi", YOU_DECIDE]
    assert form.submit_label == "Create room plan"
    assert form.note_label.startswith("Anything else")
    assert record.budgets["10000"] == Decimal(10000)


def test_what_is_known_is_left_off_and_nothing_left_means_no_form() -> None:
    form, _ = _form(FormKnown(budget=True, colours=True, styles=True))

    assert [q.kind for q in form.questions] == ["size"]
    assert (
        build_room_form(
            number=2,
            settings=SETTINGS,
            labels=card_labels(ReplyLanguage.EN),
            words=WORDS,
            language=ReplyLanguage.EN,
            overview=OVERVIEW,
            main_kinds=("sofa",),
            known=FormKnown(budget=True, size=True, colours=True, styles=True),
        )
        is None
    )


def test_colours_said_leave_the_style_still_to_ask() -> None:
    form, record = _form(FormKnown(budget=True, colours=True))

    assert [q.kind for q in form.questions] == ["size", "style"]
    assert record.colours == () and not record.looks_answered


def test_a_style_said_leaves_the_colours_still_to_ask() -> None:
    form, record = _form(FormKnown(styles=True))

    assert [q.kind for q in form.questions] == ["budget", "size", "colours"]
    assert record.styles == ()


def test_the_form_reads_in_arabic() -> None:
    form, _ = _form(language=ReplyLanguage.AR)

    assert form.submit_label == "أنشئ خطة الغرفة"
    assert form.questions[1].label == "أبعاد الغرفة"
    sides = form.questions[1].dimensions
    assert sides is not None and (sides.length_label, sides.width_label) == ("الطول", "العرض")


def test_chips_are_read_back_and_unoffered_keys_ignored() -> None:
    _, record = _form()

    answers = read_room_form(
        record,
        RoomFormAction(
            form=1,
            budget="10000",
            length_m=Decimal(4),
            width_m=Decimal(5),
            colours=("Beige", "Purple"),
            styles=("Japandi", YOU_DECIDE),
        ),
    )

    assert answers is not None
    assert answers.budget is not None and answers.budget.max_amount == Decimal(10000)
    assert answers.budget.currency == "SAR"
    assert answers.geometry is not None
    assert answers.geometry.of(RoomMeasurementRole.ROOM_LENGTH)[0].centimetres == Decimal(400)
    assert answers.colours == ("Beige",)  # Purple was never offered
    assert answers.styles == ("Japandi",) and answers.look_left_to_nora
    # A size chip this form never offered says nothing of the room.
    chip = read_room_form(record, RoomFormAction(form=1, budget="10000", size="medium"))
    assert chip is not None and chip.geometry is None


def test_typed_answers_are_read_only_when_they_read_exactly() -> None:
    _, record = _form()

    exact = read_room_form(
        record,
        RoomFormAction(
            form=1, budget_text="8,500 SAR", length_m=Decimal("4.2"), width_m=Decimal(5)
        ),
    )
    vague = read_room_form(
        record, RoomFormAction(form=1, budget_text="around ten thousand", length_m=Decimal(4))
    )

    assert exact is not None and exact.budget is not None
    assert exact.budget.max_amount == Decimal(8500)
    assert exact.geometry is not None
    assert exact.geometry.of(RoomMeasurementRole.ROOM_LENGTH)[0].centimetres == Decimal(420)
    assert vague is not None and vague.budget is None and vague.budget_missing is False
    assert vague.budget_words == "around ten thousand"
    assert vague.geometry is None  # one side alone is not a size


def test_an_old_form_is_not_read() -> None:
    _, record = _form()

    assert read_room_form(record, RoomFormAction(form=7, budget="10000")) is None


def test_the_answers_go_to_nora_as_one_tap() -> None:
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Here are my answers",
        room_form_action=RoomFormAction(
            form=1, length_m=Decimal(4), width_m=Decimal(5), styles=("Modern",)
        ),
    )

    tap = tap_of(request)

    assert tap is not None and tap.runs == "ask_room_form"
    assert tap.event.button == "room_form_answers"
    assert tap.event.answers == {"size": "4 x 5 m", "styles": ["Modern"], "budget": "not given"}


class _Shelves:
    async def overview(self, context: Any) -> CatalogOverview:
        return OVERVIEW


async def _ask(state: AgentStateV1, tapped: str | None = None) -> Any:
    seating = load_seating_semantics(taxonomy=TAXONOMY)
    services = agent_services(
        capabilities=_Shelves(),  # type: ignore[arg-type]
        seating=seating,
        room_pieces=load_room_pieces(taxonomy=TAXONOMY, seating=seating),
    )
    tool = LOOP._registry.get("ask_room_form")
    assert tool is not None and tool.handler is not None
    assert tool.owners == frozenset({AgentPersona.NORA})
    work = TurnWork.starting(state)
    work.working = AgentPersona.NORA
    context = replace(tool_context(services), tapped=tapped)
    args = tool.args.model_validate({"room_type": "living room", "room_kind": "living_room"})
    return await tool.handler(args, context, work)


async def _note(state: AgentStateV1, args: dict[str, Any]) -> Any:
    tool = LOOP._registry.get("note_room")
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state)
    work.working = AgentPersona.NORA
    return await tool.handler(tool.args.model_validate(args), tool_context(agent_services()), work)


async def test_colours_said_for_the_room_are_left_off_its_form() -> None:
    noted = await _note(
        AgentStateV1(),
        {"room_type": "living room", "room_kind": "living_room", "colours": ["Beige"]},
    )

    shown = await _ask(noted.state)

    assert noted.facts["colours"] == ["Beige"]
    assert shown.facts["form_shows"] == ["budget", "size", "seats", "purpose", "style"]


async def test_colours_said_again_replace_the_colours_and_keep_the_style() -> None:
    first = await _note(
        AgentStateV1(),
        {
            "room_type": "living room",
            "room_kind": "living_room",
            "colours": ["Beige"],
            "styles": ["Modern"],
        },
    )

    second = await _note(first.state, {"room_kind": "living_room", "colours": ["Grey"]})

    assert second.facts["colours"] == ["Grey"]
    assert second.facts["styles"] == ["Modern"]


async def test_another_room_does_not_take_the_last_rooms_colours() -> None:
    blue_bedroom = await _note(
        AgentStateV1(), {"room_type": "bedroom", "room_kind": "bedroom", "colours": ["Grey"]}
    )

    living = await _note(
        blue_bedroom.state, {"room_type": "living room", "room_kind": "living_room"}
    )
    shown = await _ask(living.state)

    assert "colours" not in living.facts
    assert shown.facts["form_shows"] == ["budget", "size", "seats", "purpose", "colours", "style"]


async def test_nora_shows_the_form_and_the_session_remembers_it() -> None:
    outcome = await _ask(AgentStateV1())

    assert outcome.status == "ok"
    assert outcome.payload.form.number == 1
    assert outcome.facts["form_shows"] == [
        "budget",
        "size",
        "seats",
        "purpose",
        "colours",
        "style",
    ]
    assert outcome.state.room_form.number == 1
    assert outcome.state.room_project.room_kind == "living_room"


async def test_a_form_answered_without_a_budget_comes_back_marked() -> None:
    first = await _ask(AgentStateV1())
    answered = first.state.model_copy(
        update={"room_form": first.state.room_form.model_copy(update={"looks_answered": True})}
    )

    again = await _ask(answered, tapped="room_form_answers")

    assert again.payload.form.number == 2
    assert again.payload.form.budget_missing
    assert [q.kind for q in again.payload.form.questions] == ["budget", "size", "seats", "purpose"]


async def test_the_budget_and_size_are_saved_before_nora_reads_them() -> None:
    from app.schemas.session import new_session
    from app.services.chat_runtime import _with_room_form
    from app.services.session_turns import LoadedSession

    shown = await _ask(AgentStateV1())
    envelope = new_session()
    loaded = LoadedSession(
        envelope=envelope.model_copy(update={"state": shown.state}),
        loaded_revision=0,
        existed=True,
    )
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Here are my answers",
        room_form_action=RoomFormAction(
            form=1, budget="15000", length_m=Decimal(4), width_m=Decimal(5), colours=("Grey",)
        ),
    )

    state = _with_room_form(request, loaded).envelope.state

    room = state.room_project
    assert room is not None and room.budget is not None
    assert room.budget.max_amount == Decimal(15000)
    assert room.geometry is not None
    assert room.geometry.of(RoomMeasurementRole.ROOM_WIDTH)[0].centimetres == Decimal(500)
    assert state.room_form is not None and state.room_form.looks_answered


async def test_a_look_left_blank_is_left_to_nora_never_asked_again() -> None:
    from app.schemas.session import new_session
    from app.services.chat_runtime import _with_room_form
    from app.services.session_turns import LoadedSession

    shown = await _ask(AgentStateV1())
    loaded = LoadedSession(
        envelope=new_session().model_copy(update={"state": shown.state}),
        loaded_revision=0,
        existed=True,
    )
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Here are my answers",
        room_form_action=RoomFormAction(
            form=1,
            budget="10000",
            length_m=Decimal("4.2"),
            width_m=Decimal("5.1"),
            seats="3-4",
            purpose="hosting",
        ),
    )

    state = _with_room_form(request, loaded).envelope.state
    again = await _ask(state, tapped="room_form_answers")

    assert state.room_form is not None and state.room_form.looks_answered
    assert again.code == "nothing_to_ask"


ROOMS = load_room_pieces(taxonomy=TAXONOMY, seating=load_seating_semantics(taxonomy=TAXONOMY))


def _form_for(room: str, known: FormKnown = NOTHING_KNOWN) -> Any:
    built = build_room_form(
        number=1,
        settings=SETTINGS,
        labels=card_labels(ReplyLanguage.EN),
        words=WORDS,
        language=ReplyLanguage.EN,
        overview=OVERVIEW,
        main_kinds=ROOMS.main_kinds(room),
        known=known,
        asks=ROOMS.form_asks(room),
    )
    assert built is not None
    return built


def test_a_living_room_asks_its_seats_and_purpose_on_the_form() -> None:
    form, record = _form_for("living room")

    kinds = [q.kind for q in form.questions]
    assert kinds == ["budget", "size", "seats", "purpose", "colours", "style"]
    seats = form.questions[2]
    assert [c.key for c in seats.choices] == ["1-2", "3-4", "5-6", "7+"]
    assert seats.choices[0].label == "1\u20132"
    assert seats.max_choices == 1
    assert [c.label for c in form.questions[3].choices] == [
        "Family time and TV",
        "Hosting guests",
        "Reading and quiet",
        "Children playing",
    ]
    assert record.seats == {"1-2": 2, "3-4": 4, "5-6": 6, "7+": 7}
    assert record.purposes["hosting"] == "Hosting guests"


def test_a_dining_room_asks_its_seats_and_a_bedroom_neither() -> None:
    dining, _ = _form_for("dining room")
    bedroom, _ = _form_for("bedroom")

    assert [q.kind for q in dining.questions if q.kind in {"seats", "purpose"}] == ["seats"]
    seats = next(q for q in dining.questions if q.kind == "seats")
    assert [c.key for c in seats.choices] == ["2", "4", "6", "8", "10+"]
    assert not {q.kind for q in bedroom.questions} & {"seats", "purpose"}


def test_seats_and_purpose_on_record_are_left_off() -> None:
    form, _ = _form_for("living room", FormKnown(seats=True, purpose=True))

    assert not {q.kind for q in form.questions} & {"seats", "purpose"}


def test_seats_purpose_and_note_are_read_back_and_unoffered_keys_ignored() -> None:
    _, record = _form_for("living room")

    read = read_room_form(
        record, RoomFormAction(form=1, seats="7+", purpose="reading", note="  a reading corner ")
    )
    unoffered = read_room_form(record, RoomFormAction(form=1, seats="9-10", purpose="dancing"))
    blank = RoomFormAction(form=1, note="   ")

    assert read is not None
    assert (read.head_count, read.purpose) == (7, "Reading and quiet")
    assert read.note == "  a reading corner "
    assert unoffered is not None and (unoffered.head_count, unoffered.purpose) == (None, None)
    assert blank.note is None


def test_the_purpose_reads_in_arabic_and_is_kept_in_english() -> None:
    built = build_room_form(
        number=1,
        settings=SETTINGS,
        labels=card_labels(ReplyLanguage.AR),
        words=WORDS,
        language=ReplyLanguage.AR,
        overview=OVERVIEW,
        main_kinds=ROOMS.main_kinds("living room"),
        known=NOTHING_KNOWN,
        asks=ROOMS.form_asks("living room"),
    )
    assert built is not None
    form, record = built

    purpose = next(q for q in form.questions if q.kind == "purpose")
    assert purpose.choices[1].label == "استقبال الضيوف"
    assert record.purposes["hosting"] == "Hosting guests"
    assert form.submit_label == card_labels(ReplyLanguage.AR).room_form_submit


async def test_seats_and_purpose_are_saved_before_nora_reads_them() -> None:
    from app.schemas.session import new_session
    from app.services.chat_runtime import _with_room_form
    from app.services.session_turns import LoadedSession

    shown = await _ask(AgentStateV1())
    loaded = LoadedSession(
        envelope=new_session().model_copy(update={"state": shown.state}),
        loaded_revision=0,
        existed=True,
    )
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Here are my answers",
        room_form_action=RoomFormAction(
            form=1, budget="10000", seats="5-6", purpose="family", note="two cats"
        ),
    )

    state = _with_room_form(request, loaded).envelope.state
    tap = tap_of(request)

    room = state.room_project
    assert room is not None
    assert (room.regular_seating_count, room.purpose) == (6, "Family time and TV")
    assert room.seats_carried is False
    assert tap is not None and tap.event.answers is not None
    assert tap.event.answers["anything_else"] == "two cats"


async def test_the_look_is_left_off_around_a_sofa_in_their_cart() -> None:
    in_cart = AgentStateV1().model_copy(
        update={
            "product_interaction": AgentStateV1().product_interaction.model_copy(
                update={"selected_product_ids": (10,)}
            )
        }
    )

    around = await _ask(in_cart)
    bedroom = await _ask_room(in_cart, "bedroom", "bedroom")

    assert around.facts["form_shows"] == ["budget", "size", "seats", "purpose"]
    # A sofa sets no bedroom's look.
    assert "style" in bedroom.facts["form_shows"]


async def _ask_room(state: AgentStateV1, room_type: str, room_kind: str) -> Any:
    seating = load_seating_semantics(taxonomy=TAXONOMY)
    services = agent_services(
        capabilities=_Shelves(),  # type: ignore[arg-type]
        seating=seating,
        room_pieces=load_room_pieces(taxonomy=TAXONOMY, seating=seating),
    )
    tool = LOOP._registry.get("ask_room_form")
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state)
    work.working = AgentPersona.NORA
    args = tool.args.model_validate({"room_type": room_type, "room_kind": room_kind})
    return await tool.handler(args, tool_context(services), work)


async def _ask_args(state: AgentStateV1, args: dict[str, Any]) -> Any:
    seating = load_seating_semantics(taxonomy=TAXONOMY)
    services = agent_services(
        capabilities=_Shelves(),  # type: ignore[arg-type]
        seating=seating,
        room_pieces=load_room_pieces(taxonomy=TAXONOMY, seating=seating),
    )
    tool = LOOP._registry.get("ask_room_form")
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state)
    work.working = AgentPersona.NORA
    return await tool.handler(tool.args.model_validate(args), tool_context(services), work)


async def test_a_look_answered_for_one_room_is_asked_again_for_the_next() -> None:
    living = await _ask(AgentStateV1())
    answered = living.state.model_copy(
        update={"room_form": living.state.room_form.model_copy(update={"looks_answered": True})}
    )

    again = await _ask(answered)
    bedroom = await _ask_args(answered, {"room_type": "bedroom", "room_kind": "bedroom"})

    assert living.state.room_form.room == "living room"
    assert "colours" not in again.facts["form_shows"], "the same room keeps its answered look"
    assert "style" in bedroom.facts["form_shows"], "never the last room's look"


async def test_a_look_set_by_a_sofa_in_the_cart_is_never_counted_as_answered() -> None:
    in_cart = AgentStateV1(product_interaction=ProductInteractionState(selected_product_ids=(10,)))

    around = await _ask(in_cart)

    assert around.facts["look_set_by_their_pick"] is True
    assert around.state.room_form.looks_answered is False


async def test_a_room_in_their_own_words_asks_what_the_room_we_know_asks() -> None:
    arabic = await _ask_args(AgentStateV1(), {"room_type": "غرفة الطعام", "room": "dining room"})
    unnamed = await _ask_args(AgentStateV1(), {"room_type": "غرفة الطعام"})

    assert "seats" in arabic.facts["form_shows"]
    assert "seats" not in unnamed.facts["form_shows"]


async def test_a_head_count_for_one_room_is_asked_again_for_another() -> None:
    from app.schemas.agent_updates import AgentStateUpdate, RoomProjectUpdate
    from app.services.agent_state import apply_update

    living = apply_update(
        AgentStateV1(),
        AgentStateUpdate(
            room_project=RoomProjectUpdate(
                room_type="living room", room_kind="living_room", regular_seating_count=4
            )
        ),
    )

    dining = await _ask_args(living, {"room_type": "dining room", "room": "dining room"})
    same = await _ask_args(living, {"room_type": "living room", "room_kind": "living_room"})

    assert "seats" in dining.facts["form_shows"]
    assert dining.state.room_project.regular_seating_count is None
    assert "seats" not in same.facts["form_shows"]


def test_nora_is_told_the_purpose_in_words_and_never_an_unoffered_chip() -> None:
    _, record = _form_for("living room")
    state = AgentStateV1(room_form=record)
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Create room plan",
        room_form_action=RoomFormAction(form=1, budget="10000", seats="9-10", purpose="hosting"),
    )

    tap = tap_of(request, state)

    assert tap is not None and tap.event.answers is not None
    assert tap.event.answers["purpose"] == "Hosting guests"
    assert "seats" not in tap.event.answers


async def test_finishing_a_room_leaves_the_next_rooms_look_to_ask() -> None:
    from app.schemas.acquisition import BundleAcquisition
    from app.schemas.agent_state import BundleItemState, BundleItemStatus, RoomProjectState

    _, record = _form_for("living room")
    state = AgentStateV1(
        product_interaction=ProductInteractionState(selected_product_ids=(10,)),
        room_form=record.model_copy(update={"room": "living room", "looks_answered": True}),
        room_project=RoomProjectState(
            room_type="living room",
            room_kind="living_room",
            bundle_items=(
                BundleItemState(
                    line_id=1,
                    product_id=10,
                    quantity=1,
                    acquisition=BundleAcquisition.TO_BUY,
                    status=BundleItemStatus.SUGGESTED,
                ),
            ),
            next_bundle_line_id=2,
            in_cart=True,
        ),
    )
    tool = LOOP._registry.get("finish_room")
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state)
    work.working = AgentPersona.SALMAN

    done = await tool.handler(tool.args.model_validate({}), tool_context(agent_services()), work)
    assert done.state is not None
    second = await _ask(done.state)

    assert done.state.room_form is not None and not done.state.room_form.looks_answered
    assert "style" in second.facts["form_shows"]
