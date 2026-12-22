"""The turn's facts, built from what the turn recorded: ids and internal
records taken out at any depth, the signals this turn noted without the
shopper's words, and the search only when the turn changed it."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from app.agents.trace import TraceEvent, TurnTrace
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.prompts.agents.v2 import VERSION as AGENTS_VERSION
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import ActiveSearchState, AgentStateV1, ChatSignal
from app.schemas.discovery import ProductSearchRequest
from app.services.turn_facts import _STATUS, cleaned_details, turn_facts

AT = datetime(2026, 12, 21, tzinfo=UTC)
SOFAS = ProductSearchRequest(commerce_category="seating", commerce_subcategory="sofa")


def test_ids_and_internal_records_are_taken_out_at_any_depth() -> None:
    sample = {
        "shown": 3,
        "product_id": 10,
        "rejected_product_ids": [1, 2],
        "id": 7,
        "state": {"anything": 1},
        "decision": "search",
        "grounding": {"products": []},
        "products": [{"name": "Sofa", "product_id": 10}, {"name": "Chair"}],
        "cart": {
            "lines": [{"name": "Sofa", "line_id": "a", "quantity": 2, "store_id": 50}],
            "totals": [{"currency": "SAR", "amount": "100"}],
        },
        "widened": [{"what": "price", "need_id": "n", "asked": "5000"}],
        "nested": {"deeper": {"products": ({"product_id": 1},), "bundle_ids": [3], "kept": None}},
    }

    assert cleaned_details(sample) == {
        "shown": 3,
        "products": 2,
        "cart": {
            "lines": [{"name": "Sofa", "quantity": 2}],
            "totals": [{"currency": "SAR", "amount": "100"}],
        },
        "widened": [{"what": "price", "asked": "5000"}],
        "nested": {"deeper": {"products": 1, "kept": None}},
    }


def test_a_value_that_is_not_json_is_said_as_text() -> None:
    assert cleaned_details({"when": AT}) == {"when": str(AT)}


def test_every_tool_status_is_reported() -> None:
    assert set(_STATUS) == set(ToolStatus)
    assert {s.value for s in ToolStatus} == set(_STATUS.values())


def test_a_turn_reports_its_tools_steps_signals_and_search() -> None:
    noted_before = ChatSignal(kind="hesitating", at=AT)
    pre_turn = AgentStateV1(signals=(noted_before,))
    noted_now = ChatSignal(
        kind="product_objection",
        product_id=10,
        what="fabric",
        about="the velvet feels cheap",
        at=AT,
    )
    staged = AgentStateV1(
        signals=(noted_before, noted_now),
        active_search=ActiveSearchState(request=SOFAS, revision=1),
    )
    work = TurnWork.starting(pre_turn)
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA,
            tool="search_products",
            status=ToolStatus.OK,
            facts={"shown": 1, "products": [{"name": "Sofa"}], "product_id": 10},
            acted=True,
        ),
        staged,
    )
    work.record(
        ToolRecord(
            agent=AgentPersona.SARA, tool="add_to_cart", status=ToolStatus.REFUSED, code="cart_full"
        )
    )
    trace = TurnTrace(store_id=50, path="tap")
    step = TraceEvent("sara", "model", "step", 120, input_tokens=900, output_tokens=40)
    trace.add(replace(step, model="a-model", reasoning="high"))
    trace.add(TraceEvent("sara", "tool", "search_products", 30, "ok"))

    facts = turn_facts(trace, work, path=(AgentPersona.SARA,), tapped="more_options")

    assert facts is not None
    assert facts.release == AGENTS_VERSION
    assert facts.path == (AgentPersona.SARA,)
    assert facts.tapped == "more_options"
    assert (facts.outcome, facts.fallback) == ("answered", None)
    assert [(t.tool, t.status, t.code, t.acted) for t in facts.tools] == [
        ("search_products", "ok", None, True),
        ("add_to_cart", "refused", "cart_full", False),
    ]
    assert facts.tools[0].details == {"shown": 1, "products": 1}
    assert [(s.kind, s.ms, s.input_tokens, s.output_tokens) for s in facts.steps] == [
        ("model", 120, 900, 40),
        ("tool", 30, None, None),
    ]
    [signal] = facts.signals
    assert (signal.kind, signal.source, signal.what) == ("product_objection", "said", "fabric")
    assert facts.searched is not None
    assert facts.searched["kind"]
    dumped = facts.model_dump_json()
    assert "velvet" not in dumped, "the shopper's own words never leave"
    assert "a-model" not in dumped, "which model answered is never told"
    assert "reasoning" not in dumped
    assert "high" not in dumped


def test_a_search_the_turn_did_not_change_is_not_reported() -> None:
    state = AgentStateV1(active_search=ActiveSearchState(request=SOFAS, revision=1))
    work = TurnWork.starting(state)

    facts = turn_facts(TurnTrace(store_id=50, path="typed"), work)

    assert facts is not None
    assert facts.searched is None
    assert facts.signals == ()


def test_a_fallback_turn_reports_no_work_and_why() -> None:
    trace = TurnTrace(store_id=50, path="typed")
    trace.add(TraceEvent("supervisor", "model", "route", 40))

    facts = turn_facts(trace, None, path=(AgentPersona.SARA,), fallback="turn deadline")

    assert facts is not None
    assert (facts.outcome, facts.fallback) == ("fallback", "turn deadline")
    assert (facts.tools, facts.path, facts.signals, facts.searched) == ((), (), (), None)
    assert [s.name for s in facts.steps] == ["route"]


def test_long_turns_are_capped() -> None:
    work = TurnWork.starting(AgentStateV1())
    for _ in range(40):
        work.record(ToolRecord(agent=AgentPersona.SARA, tool="calculate", status=ToolStatus.OK))
    trace = TurnTrace(store_id=50, path="typed")
    for _ in range(80):
        trace.add(TraceEvent("sara", "tool", "calculate", 1))

    facts = turn_facts(trace, work)

    assert facts is not None
    assert (len(facts.tools), len(facts.steps)) == (32, 60)
