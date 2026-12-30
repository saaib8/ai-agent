"""The team graph: the supervisor delegates, agents act, hand back and reply."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from app.agents.context import ToolContext
from app.agents.loop import AgentLoop
from app.agents.screen_actions import Tap, TapEvent
from app.agents.services import AgentServices
from app.agents.team import AgentTeam, TeamTurn
from app.agents.tools.base import ToolArgs, ToolOutcome, ZoryTool
from app.agents.tools.common import HAND_BACK, RESPOND
from app.agents.tools.registry import ToolRegistry
from app.agents.trace import TurnTrace
from app.agents.work import TurnWork
from app.agents.writer import ReplyWriter
from app.core.config import AgentsSettings
from app.core.exceptions import AgentTurnIncompleteError
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.agent_turn import CustomerResponse
from app.schemas.conversation import ConversationContext, ConversationMessage, ConversationRole
from app.schemas.language import ReplyLanguage
from app.schemas.retailer import RetailerContext

from tests.unit.agents.fake_chat_model import ScriptedChatModel, call, step

SARA, NORA, SALMAN, FAYSAL = (
    AgentPersona.SARA,
    AgentPersona.NORA,
    AgentPersona.SALMAN,
    AgentPersona.FAYSAL,
)


class _Hydration:
    async def hydrate_ids(self, ids: Any, context: Any) -> tuple[()]:
        return ()


class _Capabilities:
    async def overview(self, context: Any) -> Any:
        return SimpleNamespace(currency="SAR", shelves=())


SERVICES = cast(
    AgentServices,
    SimpleNamespace(hydration=_Hydration(), rooms=None, capabilities=_Capabilities()),
)


class NoteArgs(ToolArgs):
    pass


async def _noted(args: NoteArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
    return ToolOutcome(facts={"noted": True})


NOTE = ZoryTool(
    name="note", description="note", args=NoteArgs, owners=frozenset(AgentPersona), handler=_noted
)

ADVICE = ZoryTool(
    name="cross_sell_advice",
    description="typed design advice",
    args=NoteArgs,
    owners=frozenset({NORA}),
    handler=_noted,
)

GOES_WITH = ZoryTool(
    name="what_goes_with",
    description="grounded cross-sell cards",
    args=NoteArgs,
    owners=frozenset({SALMAN}),
    handler=_noted,
)


async def _added(args: NoteArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
    """A real add puts the product in the cart: product 7, new to it."""
    interaction = work.staged.product_interaction
    picks = tuple(dict.fromkeys((*interaction.selected_product_ids, 7)))
    added = interaction.model_copy(
        update={"selected_product_ids": picks, "last_added_product_id": 7}
    )
    return ToolOutcome(state=work.staged.model_copy(update={"product_interaction": added}))


ADD_TO_CART = ZoryTool(
    name="add_to_cart",
    description="add a selected product",
    args=NoteArgs,
    owners=frozenset({SARA}),
    handler=_added,
)


def _team(
    supervisor: ScriptedChatModel,
    agents: dict[AgentPersona, ScriptedChatModel],
    **settings: Any,
) -> tuple[AgentTeam, AgentLoop]:
    models = {a: agents.get(a, ScriptedChatModel(script=[])) for a in AgentPersona}
    loop = AgentLoop(
        ToolRegistry([NOTE, ADD_TO_CART, GOES_WITH, ADVICE, RESPOND, HAND_BACK]),
        max_tool_calls=3,
    )
    team = AgentTeam(supervisor, models, AgentsSettings(**settings), loop)
    return team, loop


def _turn(
    message: str = "hi",
    tap: Tap | None = None,
    conversation: ConversationContext | None = None,
) -> TeamTurn:
    return TeamTurn(
        message=message,
        conversation=conversation or ConversationContext(),
        state=AgentStateV1(),
        context=ToolContext(retailer=RetailerContext(store_id=50), services=SERVICES),
        tap=tap,
    )


async def _run(team: AgentTeam, loop: AgentLoop, turn: TeamTurn | None = None) -> Any:
    return await team.run(turn or _turn(), TurnTrace(store_id=50, path="typed"))


def transfer(agent: AgentPersona, call_id: str = "s1") -> Any:
    return step(call(f"transfer_to_{agent.value}", call_id, need="shopping"))


def reply(text: str, call_id: str = "r1") -> Any:
    return step(call("respond", call_id, message=text))


async def test_the_supervisor_delegates_and_the_agent_replies() -> None:
    supervisor = ScriptedChatModel(script=[transfer(NORA)])
    nora = ScriptedChatModel(script=[step(call("note", "n1")), reply("A rug would ground it.")])
    team, loop = _team(supervisor, {NORA: nora})

    result = await _run(team, loop)

    assert result.owner is NORA
    assert result.reply.message == "A rug would ground it."
    assert result.handoffs == (NORA,)
    assert [r.tool for r in result.work.records] == ["note"]


async def test_a_hand_back_reaches_the_next_agent_with_what_was_done() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA), transfer(SALMAN, "s2")])
    sara = ScriptedChatModel(
        script=[step(call("note", "a1")), step(call("hand_back", "a2", reason="needs_sales"))]
    )
    salman = ScriptedChatModel(script=[reply("This side table suits it.")])
    team, loop = _team(supervisor, {SARA: sara, SALMAN: salman})

    result = await _run(team, loop)

    assert result.owner is SALMAN
    assert result.handoffs == (SARA, SALMAN)
    told = str(salman.seen[0][-1].content)
    assert '"done_this_turn"' in told and '"tool": "note"' in told


async def test_an_agent_who_names_the_colleague_passes_the_turn_straight_on() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(
        script=[
            step(call("note", "a1")),
            step(call("hand_back", "a2", reason="needs_design", to="nora")),
        ]
    )
    nora = ScriptedChatModel(script=[reply("It sits well on the TV wall.")])
    team, loop = _team(supervisor, {SARA: sara, NORA: nora})

    result = await _run(team, loop)

    assert result.owner is NORA and result.handoffs == (SARA, NORA)
    # No routing call between them: the supervisor chose once.
    assert len(supervisor.seen) == 1
    told = str(nora.seen[0][-1].content)
    assert '"asked_for": "design"' in told and '"tool": "note"' in told


async def test_add_routes_sara_to_nora_to_salman_within_the_hop_limit() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(
        script=[
            step(call("add_to_cart", "a1")),
            step(call("hand_back", "a2", reason="needs_design", to="nora")),
        ]
    )
    salman = ScriptedChatModel(
        script=[
            step(call("what_goes_with", "s1")),
            reply("This lamp works with your sofa because it repeats its warm palette."),
        ]
    )
    nora = ScriptedChatModel(
        script=[
            step(call("cross_sell_advice", "n1")),
            step(call("hand_back", "n2", reason="needs_sales", to="salman")),
        ]
    )
    team, loop = _team(supervisor, {SARA: sara, SALMAN: salman, NORA: nora})

    result = await _run(team, loop)

    assert result.owner is SALMAN
    assert result.handoffs == (SARA, NORA, SALMAN)
    assert len(supervisor.seen) == 1, "both named handoffs go directly"
    assert [record.tool for record in result.work.records] == [
        "add_to_cart",
        "cross_sell_advice",
        "what_goes_with",
    ]
    assert set(nora.offered[0]) == {"cross_sell_advice", "hand_back"}
    assert any(
        '"tool": "cross_sell_advice"' in str(message.content)
        for exchange in salman.seen
        for message in exchange
    )


async def test_an_add_goes_to_noras_plan_then_salman_with_no_routing_call() -> None:
    supervisor = ScriptedChatModel(script=[])
    sara = ScriptedChatModel(script=[])
    nora = ScriptedChatModel(
        script=[
            step(call("cross_sell_advice", "n1")),
            step(call("hand_back", "n2", reason="needs_sales", to="salman")),
        ]
    )
    salman = ScriptedChatModel(
        script=[step(call("what_goes_with", "s1")), reply("Here are matching pieces.")]
    )
    team, loop = _team(supervisor, {SARA: sara, NORA: nora, SALMAN: salman})

    result = await _run(
        team,
        loop,
        _turn(message="I've added the Oak Center Table to my cart"),
    )

    assert result.owner is SALMAN
    assert result.handoffs == (NORA, SALMAN)
    assert supervisor.seen == [] and sara.seen == [], "no model guesses who follows an add"
    assert [record.tool for record in result.work.records] == [
        "cross_sell_advice",
        "what_goes_with",
    ]


async def test_nora_cannot_bounce_straight_back_without_typed_advice() -> None:
    supervisor = ScriptedChatModel(
        script=[transfer(SALMAN), step(call("finish", "s2", reply_by="nora"))]
    )
    salman = ScriptedChatModel(
        script=[step(call("hand_back", "a1", reason="needs_design", to="nora"))]
    )
    nora = ScriptedChatModel(
        script=[
            step(call("hand_back", "n1", reason="needs_sales", to="salman")),
            reply("I couldn't verify a match."),
        ]
    )
    team, loop = _team(supervisor, {SALMAN: salman, NORA: nora})

    result = await _run(team, loop)

    assert result.owner is NORA
    assert len(supervisor.seen) == 2, "ordinary bounce protection remains in force"


async def test_a_named_colleague_still_counts_against_the_handoff_limit() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(
        script=[
            step(call("hand_back", "a1", reason="needs_design", to="nora")),
            reply("Here is what I found."),
        ]
    )
    team, loop = _team(supervisor, {SARA: sara}, max_hops=1)

    result = await _run(team, loop)

    assert result.owner is SARA and result.handoffs == (SARA, SARA)


async def test_a_tap_is_routed_by_the_supervisor_with_who_offered_it() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SALMAN)])
    salman = ScriptedChatModel(script=[reply("Added the room to your cart.")])
    team, loop = _team(supervisor, {SALMAN: salman})
    conversation = ConversationContext(
        messages=(
            ConversationMessage(role=ConversationRole.USER, content="design my room"),
            ConversationMessage(role=ConversationRole.ASSISTANT, content="Here it is.", agent=NORA),
        )
    )
    tap = Tap(TapEvent(button="add_room_to_cart"))

    result = await _run(team, loop, _turn("Add all to cart", tap=tap, conversation=conversation))

    assert result.owner is SALMAN
    routed = str(supervisor.seen[0][-1].content)
    assert '"button_offered_by": "nora"' in routed and "add_room_to_cart" in routed
    told = str(salman.seen[0][-1].content)
    assert "[tapped a button]" in told and 'The button read: "Add all to cart"' in told


async def test_a_kind_chip_starts_with_the_one_owner_of_its_tool() -> None:
    supervisor = ScriptedChatModel(script=[])
    salman = ScriptedChatModel(script=[reply("Here are rugs for your sofa.")])
    team, loop = _team(supervisor, {SALMAN: salman})
    tap = Tap(TapEvent(button="show_what_goes_with_it", kind="carpet"), runs="what_goes_with")

    result = await _run(team, loop, _turn("Show me rugs for the sofa", tap=tap))

    assert result.owner is SALMAN and result.handoffs == (SALMAN,)
    assert supervisor.seen == [], "no model guesses who handles a one-owner button"
    told = str(salman.seen[0][-1].content)
    assert "show_what_goes_with_it" in told, "the owner still reads what was tapped"


async def test_a_button_whose_tool_has_several_owners_is_still_routed() -> None:
    supervisor = ScriptedChatModel(script=[transfer(NORA)])
    nora = ScriptedChatModel(script=[reply("Noted.")])
    team, loop = _team(supervisor, {NORA: nora})
    tap = Tap(TapEvent(button="note_it"), runs="note")

    result = await _run(team, loop, _turn("Note it", tap=tap))

    assert result.owner is NORA and len(supervisor.seen) == 1


def test_a_kind_chip_tap_names_the_tool_it_runs() -> None:
    from app.agents.screen_actions import tap_of
    from app.schemas.chat import ChatRequest

    from tests.unit.agents.fakes import real_loop

    request = ChatRequest.model_validate(
        {
            "session_id": "web-0123456789ab",
            "store_id": 50,
            "message": "Show me rugs",
            "product_action": {"kind": "companion", "category": "decor", "subcategory": "carpet"},
        }
    )
    tap = tap_of(request)

    assert tap is not None and tap.runs == "what_goes_with"
    owners = {
        agent
        for agent in AgentPersona
        if tap.runs in {t.name for t in real_loop().tools_for(agent)}
    }
    assert owners == {SALMAN}, "the chip's tool has exactly one owner"


async def test_a_supervisor_that_chooses_nothing_is_asked_once_more() -> None:
    supervisor = ScriptedChatModel(script=[step(text="hmm"), transfer(NORA, "s2")])
    nora = ScriptedChatModel(script=[reply("Tell me about the room.")])
    team, loop = _team(supervisor, {NORA: nora})

    result = await _run(team, loop)

    assert result.owner is NORA
    assert len(supervisor.seen) == 2


async def test_finishing_names_who_replies() -> None:
    supervisor = ScriptedChatModel(
        script=[transfer(SARA), step(call("finish", "s2", reply_by="sara"))]
    )
    sara = ScriptedChatModel(
        script=[step(call("hand_back", "a1", reason="done")), reply("Here they are.")]
    )
    team, loop = _team(supervisor, {SARA: sara})

    result = await _run(team, loop)

    assert result.owner is SARA
    assert sara.offered[-1] == ["respond"]
    assert '"reason": "done"' in str(supervisor.seen[1][-1].content)


async def test_the_supervisor_knows_each_agents_tools() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(script=[reply("Hello, I'm Sara.")])
    team, loop = _team(supervisor, {SARA: sara})

    await _run(team, loop)

    assert '"agents_tools"' in str(supervisor.seen[0][-1].content)


async def test_the_handoff_limit_makes_the_last_agent_reply() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(
        script=[
            step(call("hand_back", "a1", reason="needs_design")),
            reply("Here is what I found."),
        ]
    )
    team, loop = _team(supervisor, {SARA: sara}, max_hops=1)

    result = await _run(team, loop)

    assert result.owner is SARA
    assert sara.offered[-1] == ["respond"]


async def test_the_model_call_budget_is_shared_by_the_whole_team() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(script=[step(call("note", f"n{i}")) for i in range(5)])
    team, loop = _team(supervisor, {SARA: sara}, max_model_calls=3)

    with pytest.raises(AgentTurnIncompleteError):
        await _run(team, loop)


async def test_a_rewrite_offers_respond_alone() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(script=[reply("It costs 999."), reply("Here are three sofas.")])
    team, loop = _team(supervisor, {SARA: sara})
    turn = _turn()
    first = await _run(team, loop, turn)

    corrected = await team.rewrite(
        turn, first, "the figure 999 came from no tool", TurnTrace(store_id=50, path="typed")
    )

    assert corrected.message == "Here are three sofas."
    assert sara.offered[-1] == ["respond"]


async def _add_room(args: NoteArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
    return ToolOutcome(facts={"added": True})


ADD_ROOM = ZoryTool(
    name="add_room_to_cart",
    description="add the room",
    args=NoteArgs,
    owners=frozenset({SALMAN}),
    handler=_add_room,
)


def test_a_tap_with_no_words_is_recorded_without_figures() -> None:
    tap = Tap(TapEvent(button="swap_room_piece", room_piece=2, option=3))

    assert tap.recorded == "[tapped: swap room piece]"


async def _word(team: AgentTeam, facts: dict[str, Any]) -> Any:
    return await team.word(
        SARA,
        "[The customer picked the sofa in their photo]",
        facts,
        AgentStateV1(),
        ConversationContext(),
        ToolContext(retailer=RetailerContext(store_id=50), services=SERVICES),
        TurnTrace(store_id=50, path="tap"),
    )


async def test_an_agent_words_what_happened_from_its_facts() -> None:
    sara = ScriptedChatModel(script=[reply("Here are 3 sofas like the one in your photo.")])
    team, _ = _team(ScriptedChatModel(script=[]), {SARA: sara})

    worded = await _word(team, {"matches": 3})

    assert worded is not None and worded.message.startswith("Here are 3 sofas")
    assert sara.offered[-1] == ["respond"]


async def test_a_worded_reply_with_figures_from_nowhere_twice_is_none() -> None:
    sara = ScriptedChatModel(script=[reply("It costs 999."), reply("Still 999.")])
    team, _ = _team(ScriptedChatModel(script=[]), {SARA: sara})

    assert await _word(team, {"matches": 3}) is None


async def test_the_writer_falls_back_to_its_fixed_words() -> None:
    sara = ScriptedChatModel(script=[reply("It costs 999."), reply("Still 999.")])
    team, _ = _team(ScriptedChatModel(script=[]), {SARA: sara})
    writer = ReplyWriter(team, SERVICES, deadline_s=5)
    fixed = CustomerResponse(message="Here are the closest matches.")

    written = await writer.write(
        happened="[photo]",
        facts={},
        state=AgentStateV1(),
        conversation=ConversationContext(),
        retailer=RetailerContext(store_id=50),
        language=ReplyLanguage.EN,
        fixed=fixed,
    )

    assert written is fixed


async def test_a_stopped_turn_may_correct_its_one_broken_reply() -> None:
    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    chips = [{"label": "Yes", "value": "yes"}]
    sara = ScriptedChatModel(
        script=[
            step(call("note", "n1")),
            step(),
            step(call("respond", "r1", message="I noted it.", choices=chips)),
            reply("I noted it, but could not finish the rest."),
        ]
    )
    team, loop = _team(supervisor, {SARA: sara})

    result = await _run(team, loop)

    assert result.reply.message.startswith("I noted it, but")
    assert result.work.records[0].tool == "note"
    told = str(sara.seen[2][-1].content)
    assert "ran out of steps" in told and "empty step" not in told


async def test_work_stopped_by_the_deadline_resets_the_catalog_and_still_answers() -> None:
    import asyncio

    resets: list[bool] = []

    async def slow(args: NoteArgs, context: ToolContext, work: TurnWork) -> ToolOutcome:
        await asyncio.sleep(5)  # cancelled mid-query by the deadline
        return ToolOutcome()

    async def reset() -> None:
        resets.append(True)

    slow_tool = ZoryTool(
        name="note", description="note", args=NoteArgs, owners=frozenset(AgentPersona), handler=slow
    )
    supervisor = ScriptedChatModel(script=[transfer(NORA)])
    nora = ScriptedChatModel(script=[step(call("note", "n1")), reply("I'm still working on it.")])
    loop = AgentLoop(ToolRegistry([slow_tool, RESPOND, HAND_BACK]), max_tool_calls=3)
    models = {a: ScriptedChatModel(script=[]) for a in AgentPersona} | {NORA: nora}
    team = AgentTeam(
        supervisor, models, AgentsSettings(work_deadline_s=0.2, room_work_deadline_s=0.3), loop
    )
    services = cast(
        AgentServices,
        SimpleNamespace(
            hydration=_Hydration(), rooms=None, capabilities=_Capabilities(), catalog_reset=reset
        ),
    )
    turn = TeamTurn(
        message="design my room",
        conversation=ConversationContext(),
        state=AgentStateV1(),
        context=ToolContext(retailer=RetailerContext(store_id=50), services=services),
    )

    result = await _run(team, loop, turn)

    assert resets == [True]
    assert result.reply.message == "I'm still working on it."


async def test_nora_planning_a_room_gets_the_rooms_time_limit() -> None:
    from app.agents.trace import TurnTrace

    supervisor = ScriptedChatModel(script=[transfer(NORA)])
    nora = ScriptedChatModel(script=[reply("Let me design it.")])
    team, _ = _team(supervisor, {NORA: nora})
    trace = TurnTrace(store_id=50, path="typed")

    await team.run(_turn("design my living room"), trace)

    assert trace.room_design is True


async def test_other_agents_keep_the_short_limit() -> None:
    from app.agents.trace import TurnTrace

    supervisor = ScriptedChatModel(script=[transfer(SARA)])
    sara = ScriptedChatModel(script=[reply("Here are sofas.")])
    team, _ = _team(supervisor, {SARA: sara})
    trace = TurnTrace(store_id=50, path="typed")

    await team.run(_turn("show me sofas"), trace)

    assert trace.room_design is False


def test_a_room_picture_button_runs_sara_s_tool() -> None:
    """The room package's picture buttons go through the chat as a fixed
    command: straight to the one agent who draws, with the camera and photo
    the button named (docs/visualization-in-chat-plan.md D3)."""
    from app.agents.screen_actions import tap_of
    from app.schemas.chat import ChatRequest

    from tests.unit.agents.fakes import real_loop

    request = ChatRequest.model_validate(
        {
            "session_id": "web-0123456789ab",
            "store_id": 50,
            "message": "Show my room from above",
            "bundle_action": {"kind": "visualize", "view": "top_down", "in_their_photo": True},
        }
    )
    tap = tap_of(request)

    assert tap is not None and tap.runs == "visualize_room"
    assert tap.event.view == "top_down" and tap.event.in_their_photo is True
    owners = {
        agent
        for agent in AgentPersona
        if tap.runs in {t.name for t in real_loop().tools_for(agent)}
    }
    assert owners == {AgentPersona.SARA}, "only Sara draws"
