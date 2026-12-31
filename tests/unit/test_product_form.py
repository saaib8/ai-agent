"""Sara's product form: what is on it, how its answers are read back, and that
its tap goes straight to Sara (docs/product-form-plan.md)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, cast

from app.agents.screen_actions import tap_of
from app.agents.work import ToolStatus, TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import (
    ActiveSearchState,
    AgentStateV1,
    CustomerPreferenceState,
    SavedMeasurements,
)
from app.schemas.catalog_overview import (
    CatalogOverview,
    SeatingSpread,
    SideSpread,
    SizeSpread,
    SubcategoryShelf,
)
from app.schemas.chat import ChatRequest, ChatResponse
from app.schemas.discovery import PriceConstraint, ProductSearchRequest
from app.schemas.language import ReplyLanguage
from app.schemas.product import EligibleProduct
from app.schemas.product_form import (
    ProductFormAction,
    ProductFormAnswer,
    ProductFormQuestionKind,
    ProductFormRecord,
)
from app.schemas.query import ConstraintStrength
from app.services.card_labels import card_labels
from app.services.product_display import ProductDisplayWords
from app.services.product_form import (
    FormBuilt,
    FormNotBuilt,
    FormStock,
    build_product_form,
    read_product_form,
)
from app.taxonomy.compare_groups import load_compare_groups
from app.taxonomy.seating import load_seating_semantics

from tests.unit.agents.fakes import (
    ATTRIBUTES,
    CONTEXT,
    TAXONOMY,
    agent_services,
    real_loop,
    tool_context,
)

WORDS = ProductDisplayWords(TAXONOMY, ATTRIBUTES)


def _side(low: int, high: int, measured: int = 20) -> SideSpread:
    return SideSpread(measured=measured, low_cm=Decimal(low), high_cm=Decimal(high))


SOFA_SHELF = SubcategoryShelf(
    commerce_category="seating",
    commerce_subcategory="sofa",
    active_count=40,
    price_minimum=Decimal(400),
    price_maximum=Decimal(4725),
    seating=SeatingSpread(known_count=30, minimum=2, maximum=4, counts=(2, 3, 4)),
    colours=("Beige", "Grey"),
    styles=("Modern", "Classic"),
    long_and_shallow=True,
    floor_sizes=SizeSpread(longer=_side(152, 278), shorter=_side(75, 90)),
)

BED_SHELF = SubcategoryShelf(
    commerce_category="beds",
    commerce_subcategory="bed",
    active_count=50,
    price_minimum=Decimal(920),
    price_maximum=Decimal(4320),
    floor_sizes=SizeSpread(longer=_side(180, 200), shorter=_side(90, 200)),
)

SOFA = FormStock(
    category="seating",
    subcategory="sofa",
    colours=("Beige", "Grey", "Olive"),
    styles=("Modern", "Classic"),
    seat_counts=(2, 3, 4),
    kinds=("sofa", "sectional-sofa"),
    shelf=SOFA_SHELF,
    currency="SAR",
)


def _build(
    chosen: tuple[ProductFormQuestionKind, ...],
    *,
    stock: FormStock = SOFA,
    budget_known: bool = False,
    language: ReplyLanguage = ReplyLanguage.EN,
) -> FormBuilt | FormNotBuilt:
    return build_product_form(
        number=1,
        chosen=chosen,
        budget_known=budget_known,
        stock=stock,
        labels=card_labels(language),
        words=WORDS,
        language=language,
        max_options=10,
    )


def _built(*chosen: ProductFormQuestionKind, **extra: Any) -> FormBuilt:
    built = _build(chosen, **extra)
    assert isinstance(built, FormBuilt)
    return built


def test_the_budget_comes_first_and_every_chosen_question_follows() -> None:
    built = _built("seats", "colours", "styles", "size")

    assert [q.kind for q in built.form.questions] == [
        "budget",
        "seats",
        "colours",
        "styles",
        "size",
    ]
    assert built.record.asked == ("budget", "seats", "colours", "styles", "size")


def test_the_budget_is_one_up_to_box_within_the_kinds_real_prices() -> None:
    budget = _built("seats").form.questions[0]

    assert budget.range is not None
    assert budget.range.from_label is None
    assert budget.range.to_label == "Up to"
    assert budget.range.minimum == Decimal(400)
    assert budget.range.maximum == Decimal(4800)
    assert budget.hint == "In this store: 400 to 4,725 SAR"


def test_a_known_budget_leaves_three_of_saras_questions() -> None:
    built = _built("seats", "colours", "styles", budget_known=True)

    assert [q.kind for q in built.form.questions] == ["seats", "colours", "styles"]


def test_options_come_from_stock_and_several_may_be_picked() -> None:
    colours = _built("colours").form.questions[1]
    seats = _built("seats").form.questions[1]

    assert [c.key for c in colours.choices] == ["Beige", "Grey", "Olive"]
    assert colours.max_choices == 3
    assert colours.placeholder == "Or describe the colour you want"
    assert [c.key for c in seats.choices] == ["2", "3", "4"]
    assert seats.placeholder == "Or tell me the seats you want"


def test_the_material_box_asks_how_they_will_use_it() -> None:
    stock = replace(SOFA, materials=("Velvet", "Linen"))

    materials = _built("materials", stock=stock).form.questions[1]

    assert materials.placeholder == "Or tell me how you'll use it, and I'll help you choose"


def test_a_question_the_store_cannot_fill_is_left_off() -> None:
    built = _built("materials", "seats")

    assert [q.kind for q in built.form.questions] == ["budget", "seats"]


def test_fewer_than_two_questions_is_no_form() -> None:
    built = _build(("materials",), budget_known=True)

    assert isinstance(built, FormNotBuilt)
    assert built.left == ()
    assert built.dropped == ("materials",)


def test_a_sofas_size_is_its_longer_side_called_wide() -> None:
    size = _built("size").form.questions[1]

    assert size.range is not None
    assert (size.range.minimum, size.range.maximum) == (Decimal(150), Decimal(280))
    assert size.range.from_label == "From"
    assert size.hint == "In this store: 150 to 280 cm wide"


def test_a_beds_size_is_its_shorter_side_the_one_that_varies() -> None:
    stock = FormStock(category="beds", subcategory="bed", shelf=BED_SHELF, currency="SAR")

    built = _built("size", stock=stock)
    size = built.form.questions[1]

    assert size.hint == "In this store: 90 to 200 cm wide"
    assert built.record.size_side == "shorter"


def test_a_flat_things_size_is_its_face() -> None:
    rug = SubcategoryShelf(
        commerce_category="decor",
        commerce_subcategory="carpet",
        active_count=30,
        price_minimum=Decimal(90),
        price_maximum=Decimal(900),
        floor_sizes=SizeSpread(longer=_side(1, 2), shorter=_side(1, 1)),
        face_sizes=SizeSpread(longer=_side(90, 400), shorter=_side(60, 300)),
    )
    stock = FormStock(category="decor", subcategory="carpet", shelf=rug, flat=True, currency="SAR")

    built = _built("size", stock=stock)

    assert built.form.questions[1].hint == "In this store: 90 to 400 cm long"
    assert built.record.size_flat


def test_the_form_reads_in_arabic() -> None:
    built = _built("seats", language=ReplyLanguage.AR)

    assert built.form.questions[0].label == "الميزانية"
    assert built.form.submit_label.startswith("اعرض خيارات")


def _record() -> ProductFormRecord:
    return _built("seats", "size").record


def test_answers_are_read_for_sara_and_unoffered_keys_dropped() -> None:
    action = ProductFormAction(
        form=1,
        answers=(
            ProductFormAnswer(question="budget", amount_to=Decimal(3000)),
            ProductFormAnswer(question="seats", picked=("4", "2", "9"), text="for my family"),
            ProductFormAnswer(question="size", amount_from=Decimal(180), amount_to=Decimal(240)),
        ),
    )

    said = read_product_form(_record(), action)

    assert said == {
        "form_for_kind": "sofa",
        "budget_up_to": "3,000 SAR",
        "seats": "2 to 4",
        "seats_in_their_words": "for my family",
        "size": "180 to 240 cm wide (the piece's longer floor side)",
    }


def test_a_budget_above_the_box_is_passed_on_as_typed() -> None:
    """A sectional shown beside the sofas may cost more than the box's top:
    their figure is their budget, never cut down to it."""
    action = ProductFormAction(
        form=1, answers=(ProductFormAnswer(question="budget", amount_to=Decimal(20000)),)
    )

    said = read_product_form(_record(), action)

    assert said is not None and said["budget_up_to"] == "20,000 SAR"


def test_only_the_size_boxes_they_moved_are_bounds() -> None:
    def size(low: int | None, high: int | None) -> object:
        action = ProductFormAction(
            form=1,
            answers=(
                ProductFormAnswer(
                    question="size",
                    amount_from=None if low is None else Decimal(low),
                    amount_to=None if high is None else Decimal(high),
                ),
            ),
        )
        said = read_product_form(_record(), action)
        assert said is not None
        return said.get("size")

    assert size(200, None) == "from 200 cm wide (the piece's longer floor side)"
    assert size(None, 240) == "up to 240 cm wide (the piece's longer floor side)"
    assert size(240, 200) == "200 to 240 cm wide (the piece's longer floor side)"
    assert size(None, None) is None


def test_an_untouched_form_means_show_products_now() -> None:
    untouched = ProductFormAction(
        form=1,
        answers=(ProductFormAnswer(question="size"), ProductFormAnswer(question="seats")),
    )

    said = read_product_form(_record(), untouched)

    assert said is not None and set(said) == {"form_for_kind", "nothing_chosen"}


def test_an_old_form_is_not_read() -> None:
    assert read_product_form(_record(), ProductFormAction(form=4)) is None


def test_the_answers_go_straight_to_sara_as_one_tap() -> None:
    state = AgentStateV1(product_form=_record())
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Here's what I'm looking for",
        product_form_action=ProductFormAction(
            form=1, answers=(ProductFormAnswer(question="seats", picked=("3",)),)
        ),
    )

    tap = tap_of(request, state)

    assert tap is not None and tap.runs == "ask_product_form"
    assert tap.event.button == "product_form_answers"
    assert tap.event.answers == {"form_for_kind": "sofa", "seats": "3"}


def test_a_stale_form_still_reaches_sara_without_its_answers() -> None:
    request = ChatRequest(
        session_id="s",
        store_id=CONTEXT.store_id,
        message="Here's what I'm looking for",
        product_form_action=ProductFormAction(form=9),
    )

    tap = tap_of(request, AgentStateV1(product_form=_record()))

    assert tap is not None and tap.runs == "ask_product_form"
    assert tap.event.answers is not None and "form" in tap.event.answers


def test_the_response_carries_the_form() -> None:
    form = _built("seats").form

    assert ChatResponse.model_fields["presentation"] is not None
    assert form.model_dump(mode="json")["questions"][0]["kind"] == "budget"


class _Sofas:
    """Sofas a decided budget is met by, in two colours."""

    async def eligible_pool(self, request: Any, context: Any) -> Any:
        return tuple(
            EligibleProduct(
                product_id=n,
                subcategory="sofa",
                price_amount=price,
                main_color=colour,
                seating_capacity=3,
            )
            for n, (colour, price) in enumerate((("Beige", Decimal(1800)), ("Grey", Decimal(2650))))
        )


SECTIONAL_SHELF = SubcategoryShelf(
    commerce_category="seating",
    commerce_subcategory="sectional-sofa",
    active_count=12,
    price_minimum=Decimal(2500),
    price_maximum=Decimal(14000),
    seating=SeatingSpread(known_count=12, minimum=4, maximum=6, counts=(4, 6)),
)

STOOL_SHELF = SubcategoryShelf(
    commerce_category="seating",
    commerce_subcategory="stool",
    active_count=30,
    price_minimum=Decimal(100),
    price_maximum=Decimal(600),
)


SINGLE_SEATER_SHELF = SubcategoryShelf(
    commerce_category="seating",
    commerce_subcategory="single-seater-sofa",
    active_count=8,
    price_minimum=Decimal(900),
    price_maximum=Decimal(3900),
)

CHAISE_SHELF = SubcategoryShelf(
    commerce_category="seating",
    commerce_subcategory="chaise-lounge",
    active_count=5,
    price_minimum=Decimal(1200),
    price_maximum=Decimal(4000),
)


class _Shelves:
    def __init__(self, *more: SubcategoryShelf) -> None:
        self._more = more

    async def overview(self, context: Any) -> CatalogOverview:
        return CatalogOverview(
            store_id=CONTEXT.store_id,
            currency="SAR",
            shelves=(SOFA_SHELF, SECTIONAL_SHELF, STOOL_SHELF, *self._more),
        )


SEATING = load_seating_semantics(taxonomy=TAXONOMY)


async def _ask(
    search: dict[str, Any],
    questions: list[str],
    state: AgentStateV1 | None = None,
    *,
    stocked: tuple[SubcategoryShelf, ...] = (),
    **extra: Any,
) -> Any:
    tool = real_loop()._registry.get("ask_product_form")
    assert tool is not None and tool.handler is not None
    assert tool.owners == frozenset({AgentPersona.SARA})
    services = agent_services(
        capabilities=cast(Any, _Shelves(*stocked)),
        discovery=_Sofas(),
        seating=SEATING,
        compare_groups=load_compare_groups(taxonomy=TAXONOMY),
    )
    work = TurnWork.starting(state or AgentStateV1())
    work.working = AgentPersona.SARA
    args = tool.args.model_validate({"search": search, "questions": questions, **extra})
    return await tool.handler(args, tool_context(services), work)


async def test_sara_shows_the_form_and_the_session_remembers_it() -> None:
    outcome = await _ask(
        {"commerce_category": "seating", "commerce_subcategory": "sofa"}, ["seats", "colours"]
    )

    assert outcome.status is ToolStatus.OK
    assert outcome.facts["form_asks"] == ["budget", "seats", "colours"]
    assert outcome.payload.form.number == 1
    assert outcome.state.product_form.asked == ("budget", "seats", "colours")
    assert outcome.state.kind_asked.commerce_subcategory == "sofa"


async def test_a_budget_already_said_is_left_off() -> None:
    outcome = await _ask(
        {
            "commerce_category": "seating",
            "commerce_subcategory": "sofa",
            "price_max": "3000",
            "price_currency": "SAR",
        },
        ["seats", "colours"],
    )

    assert outcome.facts["form_asks"] == ["seats", "colours"]


async def test_one_question_left_is_asked_in_chat_instead() -> None:
    outcome = await _ask(
        {
            "commerce_category": "seating",
            "commerce_subcategory": "sofa",
            "price_max": "3000",
            "price_currency": "SAR",
        },
        ["seats"],
    )

    assert outcome.status is ToolStatus.REFUSED
    assert outcome.code == "too_few_questions"
    assert outcome.facts["still_open"] == ["seats"]


async def test_a_kind_not_yet_chosen_has_no_form() -> None:
    outcome = await _ask({"commerce_category": "seating"}, ["seats", "colours"])

    assert outcome.status is ToolStatus.REFUSED
    assert outcome.code == "no_form_for_this_kind"


SOFA_SEARCH = {"commerce_category": "seating", "commerce_subcategory": "sofa"}


async def test_the_budget_box_covers_the_sectionals_shown_beside_sofas() -> None:
    outcome = await _ask(SOFA_SEARCH, ["seats", "kind"])

    budget, seats, shape = outcome.payload.form.questions
    assert budget.hint == "In this store: 400 to 14,000 SAR"
    assert budget.range.maximum == Decimal(14000)
    assert [c.key for c in seats.choices] == ["2", "3", "4", "6"]
    # A sofa's type question is its shape: only the types this store stocks.
    assert shape.kind == "shape"
    assert [c.key for c in shape.choices] == ["straight", "sectional"]


async def test_a_budget_on_the_search_on_record_is_not_asked_again() -> None:
    priced = ProductSearchRequest(
        commerce_category="seating",
        commerce_subcategory="sofa",
        price=PriceConstraint(currency="SAR", max_amount=Decimal(4000)),
    )
    theirs = CustomerPreferenceState(
        measurements_by_type=(
            SavedMeasurements(
                commerce_subcategory="sofa",
                price=priced.price,
                price_max_strength=ConstraintStrength.LOCKED,
            ),
        )
    )
    state = AgentStateV1(
        active_search=ActiveSearchState(request=priced, revision=1), customer_preferences=theirs
    )

    outcome = await _ask(SOFA_SEARCH, ["seats", "colours"], state)

    assert outcome.facts["form_asks"] == ["seats", "colours"]


async def test_a_limit_nora_searched_with_is_not_their_budget() -> None:
    """Nora's search "up to the 2,000 left in the room" leaves the sofa form
    still asking the shopper's own budget."""
    priced = ProductSearchRequest(
        commerce_category="seating",
        commerce_subcategory="sofa",
        price=PriceConstraint(currency="SAR", max_amount=Decimal(2000)),
    )
    state = AgentStateV1(active_search=ActiveSearchState(request=priced, revision=1))

    outcome = await _ask(SOFA_SEARCH, ["seats", "colours"], state)

    assert outcome.facts["form_asks"][0] == "budget"


async def test_the_budget_alone_left_is_never_asked_in_chat() -> None:
    # Stools here carry no colours: the budget is all that is left.
    outcome = await _ask(
        {"commerce_category": "seating", "commerce_subcategory": "stool"}, ["colours"]
    )

    assert outcome.code == "too_few_questions"
    assert outcome.facts["still_open"] == []
    assert outcome.facts["next"] == "nothing to ask: search and show now"


async def test_the_budget_range_is_of_what_they_decided() -> None:
    """A 3-seater asked for: the box spans the 3-seat pieces' prices, not every
    sofa, sectional and set in the store."""
    outcome = await _ask(
        {**SOFA_SEARCH, "seating_capacity_min": 3, "seating_capacity_max": 3}, ["colours", "styles"]
    )

    budget = outcome.payload.form.questions[0]
    assert budget.hint == "In this store: 1,800 to 2,650 SAR"
    assert (budget.range.minimum, budget.range.maximum) == (Decimal(1800), Decimal(2700))


def test_an_empty_text_box_is_no_answer_not_a_refused_request() -> None:
    from app.schemas.product_form import ProductFormAction

    action = ProductFormAction.model_validate(
        {"form": 1, "answers": [{"question": "colours", "picked": [], "text": "  "}]}
    )

    assert action.answers[0].text is None


def test_the_form_ends_on_an_optional_box_for_anything_else() -> None:
    english = _built("seats").form
    arabic = _built("seats", language=ReplyLanguage.AR).form

    assert english.note_label == "Anything else you'd like me to keep in mind? (Optional)"
    assert english.note_placeholder == "Tell me about your space or anything you love"
    assert arabic.note_placeholder == "أخبرني عن مساحتك أو أي شيء تحبه"
    assert len(english.questions) <= 3


def test_anything_else_they_typed_reaches_sara() -> None:
    action = ProductFormAction(form=1, note="it's for a small majlis")

    said = read_product_form(_record(), action)

    assert said == {
        "form_for_kind": "sofa",
        "anything_else_in_their_words": "it's for a small majlis",
    }


def test_an_empty_anything_else_box_is_no_answer() -> None:
    action = ProductFormAction.model_validate({"form": 1, "answers": [], "note": "  "})

    assert action.note is None
    said = read_product_form(_record(), action)
    assert said is not None and "nothing_chosen" in said


FOUR_TYPES = (
    ("straight", "sofa"),
    ("sectional", "sectional-sofa"),
    ("single", "single-seater-sofa"),
    ("chaise", "chaise-lounge"),
)
SHAPED_SOFA = replace(SOFA, shapes=FOUR_TYPES, shapes_without_seats=("single", "chaise"))


def test_a_sofas_type_question_is_one_of_four_types() -> None:
    built = _built("kind", "colours", stock=SHAPED_SOFA)

    asked = [q.kind for q in built.form.questions]
    assert asked == ["budget", "shape", "colours"]
    shape = built.form.questions[1]
    assert shape.label == "Type"
    assert [c.label for c in shape.choices] == [
        "Straight sofa",
        "Sectional sofa",
        "Single seater sofa",
        "Chaise lounge",
    ]
    assert shape.max_choices == 1
    assert built.record.shapes == dict(FOUR_TYPES)
    assert built.record.shapes_without_seats == ("single", "chaise")


def test_the_type_reads_in_arabic_as_the_vocabulary_names_them() -> None:
    built = _built("shape", "colours", stock=SHAPED_SOFA, language=ReplyLanguage.AR)

    shape = built.form.questions[1]
    assert shape.label == "النوع"
    assert [c.label for c in shape.choices] == [
        "كنبة مستقيمة",
        "كنبة زاوية",
        "كنبة فردية",
        "شيزلونج",
    ]


def test_one_shape_ticked_names_the_type_to_search_alone() -> None:
    record = _built("shape", "colours", stock=SHAPED_SOFA).record

    def said(*picked: str) -> object:
        action = ProductFormAction(
            form=1, answers=(ProductFormAnswer(question="shape", picked=picked),)
        )
        answer = read_product_form(record, action)
        assert answer is not None
        return answer.get("shape")

    assert said("sectional") == (
        "sectional: search sectional-sofa alone (with_related_types false)"
    )
    assert said("straight") == "straight: search sofa alone (with_related_types false)"
    assert said("chaise") == "chaise: search chaise-lounge alone (with_related_types false)"
    either = "either: both shapes suit them - search any sofa, no shape in its words"
    assert said("straight", "sectional") == either


def _seats_with(record: ProductFormRecord, shape: str) -> dict[str, Any]:
    action = ProductFormAction(
        form=1,
        answers=(
            ProductFormAnswer(question="seats", picked=("3",)),
            ProductFormAnswer(question="shape", picked=(shape,)),
        ),
    )
    answer = read_product_form(record, action)
    assert answer is not None
    return answer


def test_seats_do_not_apply_to_a_single_seater_or_a_chaise_lounge() -> None:
    record = _built("seats", "shape", stock=SHAPED_SOFA).record
    assert record.offered["seats"]

    for shape, kind in (("single", "single-seater-sofa"), ("chaise", "chaise-lounge")):
        said = _seats_with(record, shape)
        assert "seats" not in said
        assert said["seats_do_not_apply"] == (
            f"the seats they ticked are for multi-seat sofas, not a {kind}: search it with no seats"
        )
    straight = _seats_with(record, "straight")
    assert straight["seats"] == "3" and "seats_do_not_apply" not in straight


def test_a_sofa_with_one_stocked_type_keeps_the_kinds_question() -> None:
    """With only straight sofas stocked there is no type to choose: Sara's kind
    question stays the kinds that compare with a sofa (a set, a sofa bed)."""
    stock = replace(SOFA, shapes=(("straight", "sofa"),), kinds=("sofa", "sofa-set", "sofa-bed"))

    built = _built("kind", "colours", stock=stock)

    assert "kind" in built.record.asked and "shape" not in built.record.asked


def test_the_type_picked_is_the_kind_to_search() -> None:
    """The form was for sofas, but a chaise lounge picked is what Sara searches:
    the answer names one kind, never two that disagree."""
    record = _built("seats", "shape", stock=SHAPED_SOFA).record

    for shape, kind in FOUR_TYPES:
        assert _seats_with(record, shape)["form_for_kind"] == kind
    nothing = read_product_form(record, ProductFormAction(form=1))
    assert nothing is not None and nothing["form_for_kind"] == "sofa"


def test_only_sofas_have_shapes() -> None:
    seating = load_seating_semantics()

    assert seating.shapes("sofa") == FOUR_TYPES
    assert seating.shapes("bed") == () and seating.shapes("sectional-sofa") == ()


async def test_saras_sofa_form_asks_the_shape_when_both_are_stocked() -> None:
    outcome = await _ask(SOFA_SEARCH, ["shape", "colours"])

    assert outcome.facts["form_asks"] == ["budget", "shape", "colours"]
    assert outcome.state.product_form.shapes == {"straight": "sofa", "sectional": "sectional-sofa"}
    assert outcome.state.product_form.shapes_without_seats == ()


async def test_saras_sofa_form_offers_each_stocked_type() -> None:
    outcome = await _ask(
        SOFA_SEARCH, ["shape", "colours"], stocked=(SINGLE_SEATER_SHELF, CHAISE_SHELF)
    )

    assert outcome.state.product_form.shapes == dict(FOUR_TYPES)
    assert outcome.state.product_form.shapes_without_seats == ("single", "chaise")


async def test_seats_decided_leave_off_the_types_that_seat_one_or_none() -> None:
    """A shopper who said "a 3-seater" has not asked for a single seater or a
    chaise lounge: only the types that seat several are offered."""
    three_seats = {**SOFA_SEARCH, "seating_capacity_min": 3, "seating_capacity_max": 3}

    outcome = await _ask(
        three_seats, ["shape", "colours"], stocked=(SINGLE_SEATER_SHELF, CHAISE_SHELF)
    )

    assert outcome.state.product_form.shapes == dict(FOUR_TYPES[:2])
    assert outcome.state.product_form.shapes_without_seats == ()


def test_the_shape_is_asked_only_when_sara_chooses_it() -> None:
    unasked = _built("seats", "colours", stock=SHAPED_SOFA)
    asked = _built("seats", "shape", "colours", stock=SHAPED_SOFA)

    assert [q.kind for q in unasked.form.questions] == ["budget", "seats", "colours"]
    assert unasked.record.shapes == {}
    assert [q.kind for q in asked.form.questions] == ["budget", "seats", "shape", "colours"]


def test_no_shape_where_the_store_lacks_a_shape_or_for_another_kind() -> None:
    built = _built("shape", "seats", "colours", stock=SOFA)

    assert [q.kind for q in built.form.questions] == ["budget", "seats", "colours"]
