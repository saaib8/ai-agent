"""What the agents read of a chat after "forget everything".

Found in the live test of the sign-in fix (2026-12-10): a chat that was open
when the shopper asked another chat to forget everything forgot its own state,
but its agents still read the messages from before - and learnt the forgotten
taste and name again from them, saving them back here and in Zory's copy.

Each saved message now carries when it was saved; a forget takes everything
said before it out of what the agents read - in the chat that asked, in a chat
open elsewhere, and in a chat brought into the account at sign-in. The
shopper's own screen keeps its copy (no route returns the stored history).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import cast

from app.agents.views import agent_messages
from app.agents.work import TurnWork
from app.core.config import SessionSettings
from app.repositories.sessions import SessionStore, session_key
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1, ShopperMemory
from app.schemas.agent_turn import CustomerResponse
from app.schemas.chat import ChatRequest
from app.schemas.conversation import ConversationContext, ConversationMessage, ConversationRole
from app.schemas.language import ReplyLanguage
from app.schemas.retailer import RetailerContext
from app.schemas.session import new_session
from app.schemas.session_adoption import ConversationAdoptionRequest
from app.services.agent_state import forget_shopper, remember_taste
from app.services.chat_runtime import AgentTurn
from app.services.history_summary import Fold, next_history, said_since
from app.services.session_turns import commit_exchange, load_for_turn
from redis.asyncio import Redis

from tests.unit.test_chat_api import FakeSessionStore
from tests.unit.test_conversation_adoption import (
    ACCOUNT,
    GUEST,
    GUEST_SHOPPER,
    MemoryRedis,
)
from tests.unit.test_conversation_adoption import _service as adoption_service
from tests.unit.test_cross_store_preferences import World, _runtime

STORE = 50
SHOPPER = "0123456789abcdef"
T0 = datetime(2026, 12, 1, 9, tzinfo=UTC)
USER, ASSISTANT = ConversationRole.USER, ConversationRole.ASSISTANT


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def said(customer: str, reply: str, when: int | None) -> tuple[ConversationMessage, ...]:
    """One exchange, saved at `when` (None: before times were kept)."""
    stamp = at(when) if when is not None else None
    return (
        ConversationMessage(role=USER, content=customer, at=stamp),
        ConversationMessage(role=ASSISTANT, content=reply, agent=AgentPersona.SARA, at=stamp),
    )


def words(conversation: ConversationContext) -> list[str]:
    return [m.content for m in conversation.messages]


def liked(state: AgentStateV1) -> list[str]:
    return [
        p.canonical_value or p.raw_value for p in state.customer_preferences.semantic_preferences
    ]


def _typed(sessions: FakeSessionStore) -> SessionStore:
    return cast(SessionStore, sessions)


# ── saving a turn ───────────────────────────────────────────────────────────


def test_both_sides_of_a_saved_exchange_carry_its_time() -> None:
    exchange = said("hi", "hello", None)

    saved = next_history(ConversationContext(), exchange, SessionSettings(), None, now=at(5))

    assert [m.at for m in saved.messages] == [at(5), at(5)]
    again = next_history(saved, said("and", "yes", 7), SessionSettings(), None, now=at(9))
    assert [m.at for m in again.messages] == [at(5), at(5), at(7), at(7)]


def test_forgetting_in_this_chat_keeps_only_the_exchange_that_asked() -> None:
    earlier = ConversationContext(
        messages=(*said("I love grey", "Noted", 1), *said("My name is Sam", "Hi Sam", 2)),
        earlier_summary="The customer likes grey and is called Sam.",
        summary_from=at(0),
    )
    fold = Fold(summary="The customer likes grey.", folded=2)

    saved = next_history(
        earlier,
        said("Forget everything about me", "Done", None),
        SessionSettings(),
        fold,
        forgotten=True,
        now=at(9),
    )

    assert words(saved) == ["Forget everything about me", "Done"]
    assert (saved.earlier_summary, saved.summary_from) == (None, None)


def test_a_first_summary_keeps_when_its_oldest_message_was_said() -> None:
    four = ConversationContext(messages=(*said("a", "b", 1), *said("c", "d", 2)))

    first = next_history(four, said("e", "f", 3), SessionSettings(), Fold("s1", 2), now=at(3))
    second = next_history(first, said("g", "h", 4), SessionSettings(), Fold("s2", 2), now=at(4))
    untimed = ConversationContext(messages=said("a", "b", 2), earlier_summary="old")
    legacy = next_history(untimed, said("c", "d", 3), SessionSettings(), Fold("s3", 2), now=at(3))

    assert (first.earlier_summary, first.summary_from) == ("s1", at(1))
    assert (second.earlier_summary, second.summary_from) == ("s2", at(1))
    assert (legacy.earlier_summary, legacy.summary_from) == ("s3", None)


# ── a forget reaching a chat's history ──────────────────────────────────────


def test_a_forget_takes_what_was_said_before_it_and_keeps_what_came_after() -> None:
    conversation = ConversationContext(
        messages=(
            *said("old", "kept before times", None),
            *said("grey", "ok", 1),
            *said("olive", "ok", 5),
        ),
        earlier_summary="The customer likes grey.",
        summary_from=at(0),
    )

    cut = said_since(conversation, at(3))

    assert words(cut) == ["olive", "ok"]
    assert (cut.earlier_summary, cut.summary_from) == (None, None)


def test_a_summary_of_what_came_after_the_forget_is_kept() -> None:
    conversation = ConversationContext(
        messages=said("olive", "ok", 6), earlier_summary="Likes olive.", summary_from=at(4)
    )

    assert said_since(conversation, at(3)) is conversation
    assert said_since(conversation, at(5)).earlier_summary is None


def test_a_summary_made_before_times_were_kept_counts_as_before_the_forget() -> None:
    conversation = ConversationContext(messages=said("olive", "ok", 6), earlier_summary="Old.")

    cut = said_since(conversation, at(3))

    assert (words(cut), cut.earlier_summary) == (["olive", "ok"], None)


def test_a_forget_with_no_time_takes_everything() -> None:
    conversation = ConversationContext(messages=said("grey", "ok", 1), earlier_summary="Grey.")

    assert said_since(conversation, None) == ConversationContext()
    assert said_since(ConversationContext(), None) == ConversationContext()


# ── the chats it reaches ────────────────────────────────────────────────────


async def test_a_chat_open_when_they_forgot_elsewhere_stops_reading_what_came_before() -> None:
    """The live-test failure: chat A said grey, chat B forgot everything, and
    chat A's agents learnt grey again from A's own messages."""
    sessions = FakeSessionStore()
    settings = SessionSettings()
    chat_a, chat_b = f"{SHOPPER}.web-a", f"{SHOPPER}.web-b"
    a = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=chat_a, expected_revision=None
    )
    await commit_exchange(
        _typed(sessions),
        settings,
        store_id=STORE,
        session_id=chat_a,
        loaded=a,
        state=remember_taste(a.envelope.state, colours=("Grey",)),
        customer_said="I love grey sofas",
        response=CustomerResponse(message="Noted - grey it is."),
    )
    b = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=chat_b, expected_revision=None
    )
    await commit_exchange(
        _typed(sessions),
        settings,
        store_id=STORE,
        session_id=chat_b,
        loaded=b,
        state=forget_shopper(b.envelope.state),
        customer_said="Forget everything about me",
        response=CustomerResponse(message="Done."),
    )

    again = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=chat_a, expected_revision=1
    )

    assert again.envelope.conversation == ConversationContext()
    assert liked(again.envelope.state) == []
    forgetting = await sessions.load(STORE, chat_b)
    assert forgetting is not None
    assert words(forgetting.conversation) == ["Forget everything about me", "Done."]


async def test_a_chat_that_saw_the_forget_keeps_what_it_says_afterwards() -> None:
    sessions = FakeSessionStore()
    settings = SessionSettings()
    chat = f"{SHOPPER}.web-a"
    first = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=chat, expected_revision=None
    )
    await commit_exchange(
        _typed(sessions),
        settings,
        store_id=STORE,
        session_id=chat,
        loaded=first,
        state=forget_shopper(first.envelope.state),
        customer_said="Forget everything",
        response=CustomerResponse(message="Done."),
    )
    second = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=chat, expected_revision=1
    )
    await commit_exchange(
        _typed(sessions),
        settings,
        store_id=STORE,
        session_id=chat,
        loaded=second,
        state=remember_taste(second.envelope.state, colours=("Olive",)),
        customer_said="I like olive",
        response=CustomerResponse(message="Olive, noted."),
    )

    third = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id=chat, expected_revision=2
    )

    assert words(third.envelope.conversation) == [
        "Forget everything",
        "Done.",
        "I like olive",
        "Olive, noted.",
    ]
    assert liked(third.envelope.state) == ["Olive"]


async def test_the_chat_reply_that_forgets_drops_the_chats_earlier_messages() -> None:
    world = World()
    session = f"{SHOPPER}.web-1"
    history = ConversationContext(messages=said("I love grey and my name is Sam", "Hi Sam", 1))
    world.redis.values[session_key(STORE, session)] = (
        new_session()
        .model_copy(update={"session_revision": 1, "conversation": history})
        .model_dump_json()
    )
    runtime = _runtime(world, None)
    request = ChatRequest(
        session_id=session, store_id=STORE, message="Forget everything", expected_session_revision=1
    )
    loaded = await runtime.load_session(request)

    conversation = runtime.next_conversation(
        loaded, request, _turn(forget_shopper(loaded.envelope.state), "Done - all forgotten.")
    )

    assert words(conversation) == ["Forget everything", "Done - all forgotten."]


def _turn(state: AgentStateV1, reply: str) -> AgentTurn:
    return AgentTurn(
        state=state,
        response=CustomerResponse(message=reply),
        presentation=None,
        owner=AgentPersona.SARA,
        handoffs=(AgentPersona.SARA,),
        language=ReplyLanguage.EN,
        picks=None,
        liked=None,
        cart=None,
    )


async def test_at_sign_in_the_chat_drops_what_it_said_before_the_accounts_forget() -> None:
    """Decision 2 in the chat's history too: the guest's words from before the
    account's forget elsewhere are not read again; their later words are."""
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    history = ConversationContext(
        messages=(*said("I like olive", "Olive, noted.", 1), *said("And Japandi", "Lovely.", 9))
    )
    guest_state = remember_taste(
        AgentStateV1(forgets_seen_by=GUEST_SHOPPER), colours=("Olive",), styles=("Japandi",)
    )
    redis.values[session_key(STORE, GUEST)] = (
        new_session()
        .model_copy(update={"session_revision": 3, "state": guest_state, "conversation": history})
        .model_dump_json()
    )
    await store.change_shopper_memory(
        STORE,
        GUEST,
        lambda _: ShopperMemory(
            colours=("Olive",),
            styles=("Japandi",),
            said_at={"color:Olive": at(1), "style:Japandi": at(9)},
        ),
    )
    await store.change_shopper_memory(
        STORE, ACCOUNT, lambda _: ShopperMemory(forgets=1, forgotten_at=at(5))
    )
    await adoption_service(redis).adopt(
        RetailerContext(store_id=STORE),
        ConversationAdoptionRequest(store_id=STORE, from_session_id=GUEST, to_session_id=ACCOUNT),
    )

    loaded = await load_for_turn(store, store_id=STORE, session_id=ACCOUNT, expected_revision=3)

    assert words(loaded.envelope.conversation) == ["And Japandi", "Lovely."]
    assert liked(loaded.envelope.state) == ["Japandi"]


async def test_at_sign_in_a_chat_said_entirely_after_the_accounts_forget_keeps_all_of_it() -> None:
    redis = MemoryRedis()
    store = SessionStore(cast(Redis, redis), SessionSettings())
    history = ConversationContext(messages=said("I like olive", "Olive, noted.", 9))
    redis.values[session_key(STORE, GUEST)] = (
        new_session()
        .model_copy(
            update={
                "session_revision": 3,
                "state": AgentStateV1(forgets_seen_by=GUEST_SHOPPER),
                "conversation": history,
            }
        )
        .model_dump_json()
    )
    await store.change_shopper_memory(
        STORE, ACCOUNT, lambda _: ShopperMemory(colours=("Grey",), forgets=1, forgotten_at=at(5))
    )
    await adoption_service(redis).adopt(
        RetailerContext(store_id=STORE),
        ConversationAdoptionRequest(store_id=STORE, from_session_id=GUEST, to_session_id=ACCOUNT),
    )

    loaded = await load_for_turn(store, store_id=STORE, session_id=ACCOUNT, expected_revision=3)

    assert words(loaded.envelope.conversation) == ["I like olive", "Olive, noted."]


async def test_a_chat_naming_no_shopper_keeps_its_history() -> None:
    sessions = FakeSessionStore()
    history = ConversationContext(messages=said("I like olive", "ok", None))
    sessions.saved[(STORE, "console-chat")] = new_session().model_copy(
        update={"session_revision": 1, "conversation": history}
    )

    loaded = await load_for_turn(
        _typed(sessions), store_id=STORE, session_id="console-chat", expected_revision=1
    )

    assert loaded.envelope.conversation == history


def test_the_agents_never_read_when_a_message_was_saved() -> None:
    conversation = ConversationContext(messages=said("I like olive", "Olive, noted.", 1))

    messages = agent_messages(
        "instructions", conversation, "hi", {}, TurnWork(AgentStateV1(), AgentStateV1()), history=40
    )

    shown = " ".join(str(m.content) for m in messages)
    assert "I like olive" in shown
    assert "2026" not in shown


async def test_a_forget_asked_in_another_store_reaches_an_open_chats_history_here() -> None:
    """Their account forgot everything in another store: Zory says so to the
    next chat started here, which forgets this store's record - and a chat
    already open here stops reading what was said before it."""
    world = World()
    open_chat = f"{SHOPPER}.web-open"
    earlier = datetime.now(UTC) - timedelta(hours=1)
    history = ConversationContext(
        messages=(
            ConversationMessage(role=USER, content="I love beige", at=earlier),
            ConversationMessage(role=ASSISTANT, content="Beige, noted.", at=earlier),
        )
    )
    state = remember_taste(AgentStateV1(forgets_seen_by=SHOPPER), colours=("Beige",))
    world.redis.values[session_key(STORE, open_chat)] = (
        new_session()
        .model_copy(update={"session_revision": 1, "state": state, "conversation": history})
        .model_dump_json()
    )
    await world.sessions.change_shopper_memory(
        STORE,
        open_chat,
        lambda _: ShopperMemory(colours=("Beige",), said_at={"color:Beige": earlier}),
    )
    world.zory.forgotten_at = world.zory.tick()
    await world.turn(STORE, f"{SHOPPER}.web-new")

    loaded = await _runtime(world, None).load_session(
        ChatRequest(session_id=open_chat, store_id=STORE, message="hi", expected_session_revision=1)
    )

    assert loaded.envelope.conversation == ConversationContext()
    assert liked(loaded.envelope.state) == []
