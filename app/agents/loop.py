"""One agent's hop: model, tools, model ... until it replies or hands back.

The loop, not the model, decides what runs:

* **The allowlist is enforced here, before a call is read.** A tool another
  agent owns is answered "not permitted" and never runs, whatever the model
  asked for.
* **Tools run one at a time**, in the order asked, against the one staged
  state every agent shares - so the second call sees what the first changed.
* **Arguments that break a tool's contract get one correction per turn**: the
  model is told which rules it broke, in our words and never its own values.
  A second broken call ends the turn as unusable output.
* **Every turn has a budget** of model calls shared by every agent, and every
  hop a budget of tools. Past either, the hop ends; the team then has the agent
  word what was done (CLAUDE.md 17.1).
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from pydantic import JsonValue, ValidationError

from app.agents.chip_check import chips_not_in_stock
from app.agents.context import ToolContext
from app.agents.figures import (
    figure_table,
    flatten,
    render,
    render_reply,
    root_of,
    shown,
    without_references,
)
from app.agents.payloads import ComparisonShown, ProductShown, SearchShown
from app.agents.screen import shows_a_screen
from app.agents.tools.base import ToolKind, ZoryTool
from app.agents.tools.common import HandBackArgs, RespondArgs
from app.agents.tools.design import MEASURE_FIT
from app.agents.tools.lift_flags import lift_misplaced_flags
from app.agents.tools.registry import ToolRegistry
from app.agents.tools.shopping import recommended_card
from app.agents.trace import TraceEvent, TurnTrace, elapsed_ms
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.core.exceptions import (
    AgentTurnIncompleteError,
    ConfigurationError,
    InvalidRequestError,
    TaxonomyValidationError,
    ZoryError,
)
from app.core.logging import get_logger
from app.integrations.chat_models import call_chat_model
from app.integrations.llm import schema_violations
from app.observability.tracing import step
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_turn import MAX_RESPONSE_CHARS

UNKNOWN_TOOL = "<unknown>"
"""What a tool name the model made up is logged as: its text is the model's."""

ROOM_FIXES = frozenset({"revise_room_piece", "remove_room_piece", "change_room"})
"""The calls that put a built room right; after them, only its reply is left
(`agents.<agent>.wording_reasoning_effort`)."""


@dataclass(frozen=True, slots=True)
class Responded:
    agent: AgentPersona
    reply: RespondArgs


@dataclass(frozen=True, slots=True)
class HandedBack:
    agent: AgentPersona
    hand_back: HandBackArgs


HopEnd = Responded | HandedBack


@dataclass(slots=True)
class TurnBudget:
    """What one turn may spend, across the supervisor and every agent."""

    max_model_calls: int
    model_calls: int = 0
    corrected: bool = False
    """Whether the turn's one correction of broken arguments is spent."""

    @property
    def left(self) -> int:
        return self.max_model_calls - self.model_calls

    @property
    def last_call(self) -> bool:
        """Whether only one model call is left - the one the reply needs."""
        return self.max_model_calls - self.model_calls <= 1

    def spend(self) -> None:
        if self.model_calls >= self.max_model_calls:
            raise AgentTurnIncompleteError(reason="model call budget spent")
        self.model_calls += 1

    def correct(self, **context: Any) -> None:
        if self.corrected:
            raise AgentTurnIncompleteError(reason="arguments invalid twice", **context)
        self.corrected = True


def json_facts(facts: Mapping[str, Any] | None) -> dict[str, JsonValue]:
    """Facts as plain JSON, once, so the model and the record see the same
    thing - a Decimal price becomes the string it is shown as."""
    if not facts:
        return {}
    loaded: dict[str, JsonValue] = json.loads(json.dumps(facts, ensure_ascii=False, default=str))
    return loaded


logger = get_logger(__name__)


def _has_products_to_act_on(work: TurnWork) -> bool:
    """Whether this turn gave card_actions products to act on: a list a tool
    showed - a search's cards, never a grid of kinds (its chips are code's) or
    a room piece's options - one product's details, a comparison, or a product
    whose fit was just measured: each answer closes on what to do with it
    (CLAUDE.md 10.2, 10.6)."""
    return any(
        r.status is ToolStatus.OK
        and (
            (
                isinstance(r.payload, SearchShown)
                and not r.payload.kind_cards
                and bool(r.payload.grounding.products)
            )
            or isinstance(r.payload, (ProductShown, ComparisonShown))
            or r.tool == MEASURE_FIT
        )
        for r in work.records
    )


async def _show_recommended(
    agent: AgentPersona,
    reply: RespondArgs,
    work: TurnWork,
    context: ToolContext,
    trace: TurnTrace,
) -> bool:
    """Whether the card of the product a reply recommends is shown: only when
    nothing a tool did this turn is on screen - a recommendation then comes
    with the product it names and its buttons, whatever `show` said, since
    "unchanged" had nothing of this turn's to hold back. A reference that
    names nothing shows no card - the words still stand."""
    assert reply.recommends is not None
    if any(shows_a_screen(r) for r in work.records):
        return False
    card = await recommended_card(reply.recommends, work, context)
    trace.add(TraceEvent(agent.value, "tool", "recommends", 0, card.status.value))
    if card.status is not ToolStatus.OK:
        logger.info("recommended_card_not_shown", agent=agent.value, code=card.code)
        return False
    work.record(
        ToolRecord(agent=agent, tool="recommends", status=ToolStatus.OK, payload=card.payload),
        card.state,
    )
    return True


class AgentLoop:
    def __init__(self, registry: ToolRegistry, *, max_tool_calls: int) -> None:
        self._registry = registry
        self._max_tool_calls = max_tool_calls

    def tools_for(self, agent: AgentPersona) -> tuple[ZoryTool[Any], ...]:
        return self._registry.for_agent(agent)

    async def run(
        self,
        agent: AgentPersona,
        model: BaseChatModel,
        messages: Sequence[BaseMessage],
        work: TurnWork,
        context: ToolContext,
        budget: TurnBudget,
        trace: TurnTrace,
        *,
        only: frozenset[str] | None = None,
        wording_model: BaseChatModel | None = None,
        before_reply: str | None = None,
    ) -> HopEnd:
        """Run the agent until it replies or hands back.

        `before_reply` names the tool a tapped button shows (`Tap.before_reply`):
        a reply that never called it is sent back once, so a tap on a kind's
        card opens that kind's page rather than words about the grid.

        `only` narrows what is offered - a tap's owner is offered `respond`
        alone - but never widens it past the agent's allowlist. Once a room
        built this turn has had its fixes (`ROOM_FIXES`), the calls left in the
        hop - the reply, and any record kept beside it - run on `wording_model`
        when one is given; the instructions allow one round of fixes, so no
        design work is left for it.
        """
        tools = [t for t in self.tools_for(agent) if only is None or t.name in only]
        if not tools:
            raise ConfigurationError(reason="an agent hop offered no tools", agent=agent.value)
        bound = _bind(model, tools)
        offered = frozenset(t.name for t in tools)
        exchange: list[BaseMessage] = list(messages)
        tools_run = 0
        tap_sent_back = False

        while True:
            if budget.last_call and len(tools) > 1:
                # The turn's last call is the reply's: whatever was done stands.
                tools = [t for t in tools if t.kind is ToolKind.RESPOND]
                if not tools:
                    raise AgentTurnIncompleteError(reason="model call budget spent")
                bound = _bind(model, tools)
                offered = frozenset(t.name for t in tools)
            budget.spend()
            started = time.perf_counter()
            reply = await call_chat_model(bound, exchange)
            trace.add(_model_event(agent, reply, started, model))
            exchange.append(reply)

            if reply.invalid_tool_calls:
                # Arguments that were not even JSON: the same one correction as
                # arguments that broke a rule. Each is answered, or the provider
                # refuses the next call for an unanswered tool call.
                budget.correct(agent=agent.value, reason_detail="unreadable arguments")
                for bad in reply.invalid_tool_calls:
                    exchange.append(
                        _answer(_call_id(bad.get("id")), ToolStatus.INVALID, "arguments_unreadable")
                    )
            if not reply.tool_calls:
                if reply.invalid_tool_calls:
                    continue
                # Words with no call are the reply itself.
                text = reply.text.strip()
                if not text:
                    raise AgentTurnIncompleteError(reason="empty step", agent=agent.value)
                plain, unknown = render(text, figure_table(work))
                if unknown:
                    # No call to correct: a sentence whose reference names no
                    # figure goes, rather than reach the customer as braces.
                    plain = without_references(plain)
                if not plain:
                    raise AgentTurnIncompleteError(reason="empty step", agent=agent.value)
                return Responded(agent, RespondArgs(message=plain[:MAX_RESPONSE_CHARS]))

            ended: HopEnd | None = None
            # Several calls in one step run in order, each on the state the
            # last left. A reply or a hand-back is written only once the
            # step's other results are read: sent beside them, it is answered
            # after them and asked for again.
            acting = any(
                (t := self._registry.get(c["name"])) is not None
                and t.kind not in (ToolKind.RESPOND, ToolKind.HAND_BACK)
                and not t.beside_reply
                for c in reply.tool_calls
            )
            fixed = False
            # A record kept beside the reply that did not land holds the reply
            # back, so the agent sees why rather than replying as if it had.
            beside_failed = False
            done_this_step: list[JsonValue] = []
            # A record of what they said runs before everything else in the
            # step, and the reply or hand-back last, whatever order the model
            # wrote them in: a note or taste said this message reaches the
            # search sent beside it.
            for call in sorted(reply.tool_calls, key=self._step_order):
                call_id = _call_id(call.get("id"))
                name = call["name"]
                if ended is not None:
                    exchange.append(_answer(call_id, ToolStatus.REFUSED, "after_reply"))
                    continue
                tool = self._registry.get(name)
                if tool is None or name not in offered:
                    logged = name if tool is not None else UNKNOWN_TOOL
                    work.record(
                        ToolRecord(
                            agent=agent,
                            tool=logged,
                            status=ToolStatus.REFUSED,
                            code="not_permitted",
                        )
                    )
                    trace.add(
                        TraceEvent(agent.value, "tool", logged, 0, "refused", "not_permitted")
                    )
                    exchange.append(_answer(call_id, ToolStatus.REFUSED, "not_permitted"))
                    continue
                try:
                    args = tool.args.model_validate(
                        lift_misplaced_flags(name, tool.args, call["args"])
                    )
                except ValidationError as exc:
                    violations = schema_violations(exc)
                    # The rules broken, never the values (CLAUDE.md 21.1, 22).
                    logger.warning(
                        "agent_tool_arguments_invalid",
                        agent=agent.value,
                        tool=name,
                        rules=list(violations),
                    )
                    budget.correct(agent=agent.value, tool=name, violations=violations)
                    beside_failed = beside_failed or tool.beside_reply
                    trace.add(TraceEvent(agent.value, "tool", name, 0, "invalid"))
                    exchange.append(
                        _answer(
                            call_id,
                            ToolStatus.INVALID,
                            "arguments_invalid",
                            {"rules_broken": list(violations)},
                        )
                    )
                    continue

                if (acting or beside_failed) and tool.kind in (
                    ToolKind.RESPOND,
                    ToolKind.HAND_BACK,
                ):
                    exchange.append(_answer(call_id, ToolStatus.REFUSED, "read_the_results_first"))
                    continue
                if tool.kind is ToolKind.RESPOND:
                    assert isinstance(args, RespondArgs)
                    if (
                        before_reply is not None
                        and before_reply in offered
                        and not tap_sent_back
                        and not any(r.tool == before_reply for r in work.by(agent))
                    ):
                        # The tapped button is that tool's page: answered in
                        # words instead, the reply goes back once.
                        tap_sent_back = True
                        budget.correct(agent=agent.value, reason_detail="tap not run")
                        trace.add(TraceEvent(agent.value, "tool", name, 0, "invalid"))
                        exchange.append(
                            _answer(
                                call_id,
                                ToolStatus.INVALID,
                                "tapped_button_not_run",
                                {
                                    "rule": (
                                        f"The customer tapped the button that runs "
                                        f"{before_reply}: call it for what they tapped, "
                                        "then reply about what it shows - never answer "
                                        "the tap from what is already on screen."
                                    ),
                                },
                            )
                        )
                        continue
                    written, rules = render_reply(args, figure_table(work))
                    if rules:
                        # A key that names no figure, or chips the figures made
                        # alike: told which, corrected in this hop - never sent
                        # as braces or as a guess.
                        budget.correct(agent=agent.value, reason_detail="reply figures")
                        trace.add(TraceEvent(agent.value, "tool", name, 0, "invalid"))
                        exchange.append(
                            _answer(
                                call_id,
                                ToolStatus.INVALID,
                                "reply_figures",
                                {
                                    "rules_broken": list(rules),
                                    # Not to be sent again: they already ran.
                                    **({"done_already": done_this_step} if done_this_step else {}),
                                },
                            )
                        )
                        continue
                    off_the_shelf = (
                        await chips_not_in_stock(args.choices, work, context)
                        if agent is AgentPersona.SARA and args.choices
                        else []
                    )
                    if off_the_shelf:
                        # A chip promises what it names is there to be had:
                        # sent back once, like a figure no tool gave.
                        budget.correct(agent=agent.value, reason_detail="chips not in stock")
                        named = ", feature or" if context.services.features else " or"
                        trace.add(TraceEvent(agent.value, "tool", name, 0, "invalid"))
                        exchange.append(
                            _answer(
                                call_id,
                                ToolStatus.INVALID,
                                "chips_not_in_stock",
                                {
                                    "not_carried": list[JsonValue](off_the_shelf),
                                    "rule": (
                                        f"A chip names only a colour, style{named} material "
                                        "the store carries for this kind - from "
                                        "ask_about's this_store_has or the cards. Offer "
                                        "those, or ask without such chips."
                                    ),
                                    **({"done_already": done_this_step} if done_this_step else {}),
                                },
                            )
                        )
                        continue
                    if args.card_actions and not _has_products_to_act_on(work):
                        # Chips on the cards need cards: with none shown or
                        # measured this turn they would act on nothing.
                        budget.correct(agent=agent.value, reason_detail="card actions, no list")
                        trace.add(TraceEvent(agent.value, "tool", name, 0, "invalid"))
                        exchange.append(
                            _answer(
                                call_id,
                                ToolStatus.INVALID,
                                "card_actions_need_products",
                                {
                                    "rule": (
                                        "card_actions only beside a list of products a tool "
                                        "showed this turn, one product's details, a "
                                        "comparison or a fit measure_fit just measured. "
                                        "Otherwise close on a question with choices that "
                                        "answer it."
                                    ),
                                    **({"done_already": done_this_step} if done_this_step else {}),
                                },
                            )
                        )
                        continue
                    if args.recommends is not None and await _show_recommended(
                        agent, args, work, context, trace
                    ):
                        written = written.model_copy(update={"show": "product"})
                    ended = Responded(agent, written)
                    exchange.append(_answer(call_id, ToolStatus.OK))
                    continue
                if tool.kind is ToolKind.HAND_BACK:
                    assert isinstance(args, HandBackArgs)
                    ended = HandedBack(agent, args)
                    exchange.append(_answer(call_id, ToolStatus.OK))
                    continue

                if tools_run >= self._max_tool_calls:
                    trace.add(TraceEvent(agent.value, "tool", name, 0, "refused", "tool_budget"))
                    exchange.append(_answer(call_id, ToolStatus.REFUSED, "tool_budget"))
                    continue
                tools_run += 1
                exchange.append(
                    await self.execute(agent, tool, args, call_id, work, context, trace)
                )
                landed = work.records[-1].status is ToolStatus.OK
                fixed = fixed or (name in ROOM_FIXES and landed)
                beside_failed = beside_failed or (tool.beside_reply and not landed)
                done_this_step.append(name)

            if ended is not None:
                return ended
            if fixed and wording_model is not None and trace.room_design:
                # The room is built and put right: what is left is saying it,
                # which needs less thought than designing it did.
                model = wording_model
                bound = _bind(model, tools)

    def _ends_the_hop(self, call: Mapping[str, Any]) -> bool:
        tool = self._registry.get(call["name"])
        return tool is not None and tool.kind in (ToolKind.RESPOND, ToolKind.HAND_BACK)

    def _step_order(self, call: Mapping[str, Any]) -> int:
        """0 for a record of what they said (`said_first`), 2 for what ends
        the hop, 1 for the rest - a stable sort keeps the model's order within
        each, so a room tag still follows the add it tags."""
        if self._ends_the_hop(call):
            return 2
        tool = self._registry.get(call["name"])
        return 0 if tool is not None and tool.said_first else 1

    async def execute(
        self,
        agent: AgentPersona,
        tool: ZoryTool[Any],
        args: Any,
        call_id: str,
        work: TurnWork,
        context: ToolContext,
        trace: TurnTrace,
    ) -> ToolMessage:
        """Run one tool and record it. Also how a screen tap runs its tool,
        so tapping and asking in words execute the same code."""
        assert tool.handler is not None
        if tool.name in ("visualize_product", "visualize_room", "find_in_photo"):
            # An image (~25s) or a photo's detection takes past the short deadline;
            # mark the turn so it takes the room's longer limits (deadline.py,
            # team.py, chat_runtime).
            trace.rendering = True
        started = time.perf_counter()
        # Its own step in the turn's trace, so the model calls a tool makes sit
        # under it - named, timed and with its outcome, never its arguments.
        async with step(tool.name, "tool", {"zory_agent": agent.value}) as traced:
            try:
                outcome = await tool.handler(args, context, work)
            except (InvalidRequestError, TaxonomyValidationError) as exc:
                # A rule said no: the model is told which, by its code, and what
                # was wrong and what would be right - so it corrects itself
                # rather than guessing again. Outages and defects are not caught
                # - they are not the model's to recover.
                traced.note(status=ToolStatus.REFUSED.value, code=exc.code)
                why = refusal_facts(exc, context)
                work.record(
                    ToolRecord(
                        agent=agent, tool=tool.name, status=ToolStatus.REFUSED, code=exc.code
                    )
                )
                trace.add(
                    TraceEvent(
                        agent.value, "tool", tool.name, elapsed_ms(started), "refused", exc.code
                    )
                )
                return _answer(call_id, ToolStatus.REFUSED, exc.code, why)
            traced.note(status=outcome.status.value, code=outcome.code)
        facts = json_facts(outcome.facts)
        record = ToolRecord(
            agent=agent,
            tool=tool.name,
            status=outcome.status,
            code=outcome.code,
            facts=facts,
            payload=outcome.payload,
            beside=outcome.beside,
            acted=outcome.payload is not None or outcome.state is not None,
        )
        work.record(record, outcome.state)
        trace.add(
            TraceEvent(
                agent.value,
                "tool",
                tool.name,
                elapsed_ms(started),
                outcome.status.value,
                outcome.code,
            )
        )
        root = root_of(work.records, record)
        figures = shown(flatten(facts, root)) if root is not None else {}
        return _answer(call_id, outcome.status, outcome.code, facts, figures)


def _bind(model: BaseChatModel, tools: Sequence[ZoryTool[Any]]) -> Any:
    """The model offered these tools - several in one step when they do not
    depend on each other, run in order - never in strict mode: the arguments
    are validated here, with one correction."""
    return model.bind_tools(
        [t.openai_schema() for t in tools],
        parallel_tool_calls=len(tools) > 1,
        strict=False,
        **({"tool_choice": tools[0].name} if len(tools) == 1 else {}),
    )


def _call_id(raw: object) -> str:
    if not isinstance(raw, str) or not raw:
        raise AgentTurnIncompleteError(reason="tool call without an id")
    return raw


def _answer(
    call_id: str,
    status: ToolStatus,
    code: str | None = None,
    facts: Mapping[str, JsonValue] | None = None,
    figures: Mapping[str, str] | None = None,
) -> ToolMessage:
    body: dict[str, Any] = {"status": status.value}
    if code is not None:
        body["code"] = code
    if facts:
        body["facts"] = dict(facts)
    if figures:
        # The keys to write these facts' figures by: {key} in a reply.
        body["figures"] = dict(figures)
    return ToolMessage(content=json.dumps(body, ensure_ascii=False), tool_call_id=call_id)


def _model_event(
    agent: AgentPersona, reply: AIMessage, started: float, model: BaseChatModel
) -> TraceEvent:
    usage = reply.usage_metadata
    answered = (reply.response_metadata or {}).get("model_name")
    return TraceEvent(
        agent.value,
        "model",
        "step",
        elapsed_ms(started),
        input_tokens=usage["input_tokens"] if usage else None,
        output_tokens=usage["output_tokens"] if usage else None,
        model=answered if isinstance(answered, str) else getattr(model, "model_name", None),
        reasoning=getattr(model, "reasoning_effort", None),
    )


_SAFE_DETAILS = frozenset(
    {"category", "subcategory", "role", "family", "attribute", "value", "field", "kind", "unit"}
)
"""What of a refusal's detail an agent may read: the values it sent and what
was wrong with them - never an id, a query or anything internal (CLAUDE.md
20.5)."""


def refusal_facts(exc: ZoryError, context: ToolContext) -> dict[str, JsonValue]:
    """Why a rule refused the call, and what would be right where the
    registry knows: a nightstand asked for under bedroom is told it belongs to
    tables."""
    facts: dict[str, JsonValue] = {
        key: value
        for key, value in exc.context.items()
        if key in _SAFE_DETAILS and isinstance(value, str | int) and not isinstance(value, bool)
    }
    subcategory = facts.get("subcategory")
    taxonomy = getattr(context.services, "taxonomy", None)
    if isinstance(subcategory, str) and taxonomy is not None:
        family = taxonomy.category_of(subcategory)
        if family is not None:
            facts["belongs_to"] = family
        else:
            facts["not_a_product_type_we_know"] = subcategory
    return facts
