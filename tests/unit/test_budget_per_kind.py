"""A budget belongs to the kind it was given for, like a size (CLAUDE.md 13.5).

4,000 for a sofa says nothing about a rug. Each kind's budget is saved after a
search the customer asked for, comes back when they search that kind again with
no budget of their own - said in the reply. It is this chat's only: a new chat
asks it again, though their sizes travel. Their shopper record keeps it, to be
said back when they ask and for analytics, never to search with.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.agents.views import session_brief
from app.agents.work import TurnWork
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import (
    AgentStateV1,
    CustomerPreferenceState,
    RememberedKindBudget,
    SavedMeasurements,
    ShopperMemory,
)
from app.schemas.discovery import DimensionConstraint, DimensionConstraintKind, PriceConstraint
from app.schemas.query import ConstraintStrength, DimensionConstraintSemantics
from app.services.shopper_record import (
    applied,
    budget_key,
    merged_memory,
    starting_chat,
    turn_changes,
)
from app.taxonomy.dimensions import DimensionRole

from tests.unit.agents.fakes import FakePipeline, agent_services, real_loop, tool_context

SOFAS = {"commerce_category": "seating", "commerce_subcategory": "sofa"}
RUGS = {"commerce_category": "decor", "commerce_subcategory": "carpet"}
UNDER_4000 = {"price_max": "4000", "price_currency": "SAR"}


async def _search(
    search: dict[str, Any],
    state: AgentStateV1,
    pipeline: FakePipeline,
    agent: AgentPersona = AgentPersona.SARA,
    **args: Any,
) -> Any:
    tool = real_loop()._registry.get("search_products")
    assert tool is not None and tool.handler is not None
    work = TurnWork.starting(state)
    work.working = agent
    outcome = await tool.handler(
        tool.args.model_validate({"search": search, **args}),
        tool_context(agent_services(pipeline=pipeline)),
        work,
    )
    assert outcome.state is not None, outcome
    return outcome


def _saved_sofa_budget(state: AgentStateV1) -> PriceConstraint | None:
    saved = state.customer_preferences.measurements_for("sofa")
    return saved.price if saved is not None else None


async def _with_sofa_budget() -> AgentStateV1:
    outcome = await _search({**SOFAS, **UNDER_4000}, AgentStateV1(), FakePipeline(ids=(10,)))
    return outcome.state  # type: ignore[no-any-return]


async def test_a_search_saves_its_budget_against_its_kind() -> None:
    state = await _with_sofa_budget()

    budget = _saved_sofa_budget(state)
    assert budget is not None
    assert (budget.max_amount, budget.currency) == (Decimal(4000), "SAR")


async def test_returning_to_the_kind_brings_its_budget_back_and_says_so() -> None:
    rugs = await _search(RUGS, await _with_sofa_budget(), FakePipeline(ids=(11,)))
    pipeline = FakePipeline(ids=(10,))

    back = await _search(SOFAS, rugs.state, pipeline)

    assert pipeline.calls[-1].request.price.max_amount == Decimal(4000)
    assert back.facts["earlier_budget_applied"] is True


async def test_a_budget_never_follows_them_to_another_kind() -> None:
    pipeline = FakePipeline(ids=(11,))

    rugs = await _search(RUGS, await _with_sofa_budget(), pipeline)

    assert pipeline.calls[-1].request.price is None
    assert "earlier_budget_applied" not in rugs.facts


async def test_a_budget_said_now_is_used_instead_of_the_saved_one() -> None:
    pipeline = FakePipeline(ids=(10,))

    again = await _search(
        {**SOFAS, "price_max": "2500", "price_currency": "SAR"}, await _with_sofa_budget(), pipeline
    )

    assert pipeline.calls[-1].request.price.max_amount == Decimal(2500)
    assert _saved_sofa_budget(again.state).max_amount == Decimal(2500)  # type: ignore[union-attr]
    assert "earlier_budget_applied" not in again.facts


async def test_price_no_longer_mattering_forgets_the_budget() -> None:
    pipeline = FakePipeline(ids=(10,))

    dropped = await _search(SOFAS, await _with_sofa_budget(), pipeline, earlier_budget=False)

    assert pipeline.calls[-1].request.price is None
    assert _saved_sofa_budget(dropped.state) is None


async def test_the_kinds_budget_is_in_every_agents_brief() -> None:
    state = await _with_sofa_budget()

    services = agent_services()
    brief = (await session_brief(services, state, tool_context(services))).context()

    kinds = [b for b in brief["budgets"] if b["applies_to"] == "kind"]
    assert kinds == [{"applies_to": "kind", "kind": "sofa", "currency": "SAR", "at_most": "4000"}]


def test_a_budget_alone_is_a_saved_entry_and_sizes_stay_apart() -> None:
    saved = SavedMeasurements(
        commerce_subcategory="sofa",
        price=PriceConstraint(currency="SAR", max_amount=Decimal(4000)),
        price_max_strength=ConstraintStrength.LOCKED,
    )

    assert not saved.has_sizes
    assert "price_min_strength" not in saved.model_dump()


async def test_a_new_chat_asks_the_budget_again() -> None:
    state = await _with_sofa_budget()
    record = applied(None, turn_changes(AgentStateV1(), state))

    next_chat = starting_chat(AgentStateV1(), record)

    assert record.sizes == ()
    assert next_chat.customer_preferences.measurements_for("sofa") is None


def test_sizes_travel_into_the_next_chat_without_the_budget() -> None:
    saved = SavedMeasurements(
        commerce_subcategory="sofa",
        dimensions=(
            DimensionConstraint(
                role=DimensionRole.OVERALL_WIDTH,
                kind=DimensionConstraintKind.MAX,
                max_cm=Decimal(220),
                source_value="220",
                source_unit="cm",
            ),
        ),
        dimension_semantics=(
            DimensionConstraintSemantics(
                role=DimensionRole.OVERALL_WIDTH, strength=ConstraintStrength.LOCKED
            ),
        ),
        price=PriceConstraint(currency="SAR", max_amount=Decimal(4000)),
        price_max_strength=ConstraintStrength.LOCKED,
    )
    state = AgentStateV1(
        customer_preferences=CustomerPreferenceState(measurements_by_type=(saved,))
    )

    next_chat = starting_chat(AgentStateV1(), applied(None, turn_changes(AgentStateV1(), state)))

    carried = next_chat.customer_preferences.measurements_for("sofa")
    assert carried is not None and carried.dimensions == saved.dimensions
    assert carried.price is None


async def test_a_limit_nora_set_is_never_saved_as_their_budget() -> None:
    vases = {"commerce_category": "decor", "commerce_subcategory": "vase", "price_max": "800"}

    nora = await _search(
        {**vases, "price_currency": "SAR"},
        AgentStateV1(),
        FakePipeline(ids=(10,)),
        AgentPersona.NORA,
    )

    assert nora.state.customer_preferences.measurements_for("vase") is None


async def test_a_search_nora_runs_keeps_the_budget_sara_saved() -> None:
    nora = await _search(
        SOFAS, await _with_sofa_budget(), FakePipeline(ids=(10,)), AgentPersona.NORA
    )

    assert _saved_sofa_budget(nora.state).max_amount == Decimal(4000)  # type: ignore[union-attr]


async def test_dropping_the_budget_on_the_form_asks_it_again() -> None:
    from tests.unit.test_product_form import _ask

    state = await _with_sofa_budget()

    outcome = await _ask(SOFAS, ["seats", "colours"], state, earlier_budget=False)

    assert outcome.facts["form_asks"][0] == "budget"


async def test_the_form_leaves_the_budget_off_a_kind_that_has_one() -> None:
    from tests.unit.test_product_form import _ask

    state = await _with_sofa_budget()
    preferences = CustomerPreferenceState(
        measurements_by_type=state.customer_preferences.measurements_by_type
    )

    outcome = await _ask(
        SOFAS, ["seats", "colours"], AgentStateV1(customer_preferences=preferences)
    )

    assert outcome.facts["form_asks"] == ["seats", "colours"]


async def test_the_record_keeps_the_budget_to_say_back_and_the_new_chat_knows_it() -> None:
    state = await _with_sofa_budget()
    record = applied(None, turn_changes(AgentStateV1(), state))

    next_chat = starting_chat(AgentStateV1(), record)

    assert [(b.kind, b.budget.max_amount) for b in record.budgets] == [("sofa", Decimal(4000))]
    assert next_chat.from_before is not None and next_chat.from_before.budgets == record.budgets
    assert next_chat.customer_preferences.measurements_for("sofa") is None


async def test_every_agent_sees_the_earlier_budget_by_its_kind() -> None:
    record = applied(None, turn_changes(AgentStateV1(), await _with_sofa_budget()))
    services = agent_services()
    next_chat = starting_chat(AgentStateV1(), record)

    brief = (await session_brief(services, next_chat, tool_context(services))).context()

    assert brief["known_from_before"]["budgets"] == [
        {"kind": "sofa", "currency": "SAR", "at_most": "4000"}
    ]
    assert "budgets" not in brief or all(b["applies_to"] != "kind" for b in brief["budgets"])


async def test_price_no_longer_mattering_takes_the_budget_out_of_the_record() -> None:
    state = await _with_sofa_budget()
    record = applied(None, turn_changes(AgentStateV1(), state))
    dropped = await _search(SOFAS, state, FakePipeline(ids=(10,)), earlier_budget=False)

    after = applied(record, turn_changes(state, dropped.state))

    assert after.budgets == ()
    assert budget_key("sofa") in after.said_at


def test_signing_in_keeps_the_newest_budget_for_a_kind() -> None:
    from datetime import UTC, datetime

    def said(amount: int, day: int) -> ShopperMemory:
        return ShopperMemory(
            budgets=(
                RememberedKindBudget(
                    kind="sofa",
                    budget=PriceConstraint(currency="SAR", max_amount=Decimal(amount)),
                ),
            ),
            said_at={budget_key("sofa"): datetime(2026, 12, day, tzinfo=UTC)},
        )

    assert merged_memory(said(4000, 10), said(2500, 3)).budgets[0].budget.max_amount == 4000
    assert merged_memory(said(4000, 3), said(2500, 10)).budgets[0].budget.max_amount == 2500


async def test_an_earlier_budget_stays_in_this_store() -> None:
    from app.services.cross_store_preferences import carried

    record = applied(None, turn_changes(AgentStateV1(), await _with_sofa_budget()))

    assert "budget" not in str(carried(record))


def _guest_chat_with_sofa_size_and_budget() -> AgentStateV1:
    from tests.unit.test_sign_in_memory import GUEST_SHOPPER
    from tests.unit.test_sizes_per_product_type import _saved, _size

    sized = _saved("sofa", _size("220")).model_copy(
        update={
            "price": PriceConstraint(currency="SAR", max_amount=Decimal(4000)),
            "price_max_strength": ConstraintStrength.LOCKED,
        }
    )
    return AgentStateV1(
        forgets_seen_by=GUEST_SHOPPER,
        customer_preferences=CustomerPreferenceState(measurements_by_type=(sized,)),
    )


def test_signing_in_keeps_the_chats_sofa_size_and_budget() -> None:
    from tests.unit.test_sign_in_memory import _join, said

    chat = _guest_chat_with_sofa_size_and_budget()
    guest = said(None, AgentStateV1(), chat, 10)

    joined = _join(chat, merged_memory(ShopperMemory(), guest), guest)

    sofa = joined.customer_preferences.measurements_for("sofa")
    assert sofa is not None and sofa.has_sizes and sofa.price is not None


def test_a_forget_after_the_guest_chat_takes_its_size_and_budget() -> None:
    """Guest on the phone: sofas 220 cm, under 4,000. Later, signed in on the
    laptop: "forget everything". Signing in on the phone brings neither back."""
    from tests.unit.test_sign_in_memory import _join, at, said

    chat = _guest_chat_with_sofa_size_and_budget()
    guest = said(None, AgentStateV1(), chat, 10)
    account = ShopperMemory(forgets=1, forgotten_at=at(20))

    joined = _join(chat, merged_memory(account, guest), guest)

    assert joined.customer_preferences.measurements_for("sofa") is None


async def test_price_no_longer_mattering_on_the_form_sticks_for_the_next_search() -> None:
    from tests.unit.test_product_form import _ask

    form = await _ask(SOFAS, ["seats", "colours"], await _with_sofa_budget(), earlier_budget=False)
    pipeline = FakePipeline(ids=(10,))

    after = await _search(SOFAS, form.state, pipeline)

    assert _saved_sofa_budget(form.state) is None
    assert pipeline.calls[-1].request.price is None
    assert "earlier_budget_applied" not in after.facts
