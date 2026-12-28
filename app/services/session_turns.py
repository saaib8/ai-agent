"""Loading a conversation for a turn, and committing what the turn did.

Shared by every kind of turn - a chat message, a pick tapped in the tray, a
photo search, a room render - so a stale screen is refused by one rule and every
write is a compare-and-set against the revision the turn loaded.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.core.config import SessionSettings
from app.core.exceptions import SessionConflictError
from app.core.logging import get_logger
from app.repositories.sessions import SessionStore, shopper_of
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.agent_turn import CustomerResponse
from app.schemas.conversation import ConversationMessage, ConversationRole
from app.schemas.session import SessionEnvelope, new_session
from app.services.chat_signals import counted
from app.services.history_summary import next_history, said_since
from app.services.shopper_cart import with_shopper_cart
from app.services.shopper_record import (
    applied,
    joined_chat,
    starting_chat,
    turn_changes,
    with_forgets_applied,
)

logger = get_logger(__name__)

BeforeMemory = Callable[[bool, bool], Awaitable[None]]
"""A step run once the stored chat is read and before what its shopper told us
is joined into it, told whether the chat is new and whether a guest brought it
into their account at sign-in - the chat turn's read of their cross-store
preferences, which must reach this store's record first."""


@dataclass(frozen=True, slots=True)
class LoadedSession:
    """The session this turn runs against, and the revision it started from.

    `loaded_revision` is kept beside the envelope because it is what the write
    must compare against later. Reading it back off the envelope at save time
    would compare against whatever the envelope had become.
    """

    envelope: SessionEnvelope
    loaded_revision: int
    existed: bool
    stored_state: AgentStateV1 | None = None
    """The state as it came from the store - with the shopper's cart and what
    they told us before - before anything this request carried (the room
    form's answers, the store's cart, a photo) was applied. What the shopper's
    record compares a turn against, so a budget tapped on the form counts as
    said this turn. None reads as `envelope.state`."""

    @property
    def before_the_turn(self) -> AgentStateV1:
        return self.stored_state if self.stored_state is not None else self.envelope.state


async def with_the_shoppers_cart(
    sessions: SessionStore, store_id: int, session_id: str, envelope: SessionEnvelope
) -> SessionEnvelope:
    """`envelope` holding its shopper's cart: the cart is the shopper's, not
    this chat's, so a new chat starts with it and a resumed one sees what
    another chat changed (CLAUDE.md 36). Unchanged where the id names no
    shopper or none is kept."""
    cart = await sessions.shopper_cart(store_id, session_id)
    state = with_shopper_cart(envelope.state, cart, new_conversation=envelope.session_revision == 0)
    return envelope if state is envelope.state else envelope.model_copy(update={"state": state})


async def with_what_they_told_us(
    sessions: SessionStore, store_id: int, session_id: str, envelope: SessionEnvelope
) -> SessionEnvelope:
    """A new chat holding what its shopper told us before in this store: their
    taste, sizes, notes and name in its state, the whole record as
    `from_before` (docs/same-store-memory-plan.md). A chat a guest brought into
    their account at sign-in joins what the account knows, the newest word
    winning (`joined_chat`). Any other chat keeps its own - unless they asked
    another chat to forget everything since, when it forgets its own copy too.
    Unchanged when there is nothing to do."""
    record = await sessions.shopper_memory(store_id, session_id)
    shopper = shopper_of(session_id)
    guest = signed_in_guest(envelope.state, shopper) if envelope.session_revision else None
    conversation = envelope.conversation
    if envelope.session_revision == 0:
        state = starting_chat(envelope.state, record)
        if shopper is not None:
            state = state.model_copy(update={"forgets_seen_by": shopper})
    elif guest is not None and shopper is not None:
        chat = session_id.partition(".")[2]
        told = await sessions.shopper_memory(store_id, f"{guest}.{chat}")
        state = joined_chat(envelope.state, record, told, shopper=shopper, guest_shopper=guest)
        if record is not None and record.forgotten_at is not None:
            conversation = said_since(conversation, record.forgotten_at)
    else:
        state = with_forgets_applied(envelope.state, record, shopper)
        if _forgot_elsewhere(envelope.state, state, shopper):
            conversation = said_since(conversation, record.forgotten_at if record else None)
    if state is envelope.state and conversation is envelope.conversation:
        return envelope
    forgotten = len(envelope.conversation.messages) - len(conversation.messages)
    if envelope.session_revision == 0:
        rooms = len(record.rooms) if record is not None else 0
        logger.info("shopper_memory_applied", store_id=store_id, rooms=rooms)
    elif guest is not None:
        logger.info(
            "shopper_signed_in_joined",
            store_id=store_id,
            welcome_back=state.welcome_back,
            rooms=len(state.from_before.rooms) if state.from_before is not None else 0,
            messages_forgotten=forgotten,
        )
    elif state.forgets_seen != envelope.state.forgets_seen:
        logger.info("shopper_forget_applied", store_id=store_id, messages_forgotten=forgotten)
    return envelope.model_copy(update={"state": state, "conversation": conversation})


def _forgot_elsewhere(before: AgentStateV1, after: AgentStateV1, shopper: str | None) -> bool:
    """Whether loading this chat forgot its own copy because they asked
    another chat to forget everything: a forget it had not seen, counted
    against its own shopper (a chat brought in at sign-in is joined instead)."""
    return after.forgets_seen > before.forgets_seen and before.forgets_seen_by in (None, shopper)


def signed_in_guest(state: AgentStateV1, shopper: str | None) -> str | None:
    """The guest a saved chat came from at sign-in, while it is still to be
    joined with what the account knows: it was last saved under another
    shopper, or it was joined and no chat reply has been saved since (a pick
    or a picture in between joins it again, changing nothing). None for any
    other chat, and where the id names no shopper."""
    if shopper is None:
        return None
    last = state.forgets_seen_by
    if last is not None and last != shopper and shopper_of(f"{last}.") == last:
        return last
    return state.signed_in_from


def replied(state: AgentStateV1) -> AgentStateV1:
    """`state` once a chat reply is saved: a sign-in is welcomed and joined
    only until then."""
    if state.signed_in_from is None and not state.welcome_back:
        return state
    return state.model_copy(update={"signed_in_from": None, "welcome_back": False})


async def remember_turn(
    sessions: SessionStore,
    *,
    store_id: int,
    session_id: str,
    before: AgentStateV1,
    after: AgentStateV1,
    events_kept: int = 50,
) -> None:
    """Write what a committed turn changed into the shopper's record, for
    their next chat in this store, and its signals as events for phase 2 -
    each signal and each budget given also one log line, so a chat with no
    shopper is counted too. Nothing is read or written when the turn changed
    nothing remembered; a failure never reaches the customer."""
    changes = turn_changes(before, after)
    for event in changes.events:
        logger.info(
            "chat_signal",
            store_id=store_id,
            signal=event.kind,
            source=event.source,
            product_id=event.product_id,
        )
    for given in changes.budgets_given:
        # A budget they gave for a kind, for phase 2's analytics - its kind and
        # figures only, never their words.
        logger.info(
            "shopper_budget",
            store_id=store_id,
            kind=given.kind,
            currency=given.budget.currency,
            at_least=str(given.budget.min_amount) if given.budget.min_amount is not None else None,
            at_most=str(given.budget.max_amount) if given.budget.max_amount is not None else None,
        )
    if changes.empty:
        return
    await sessions.change_shopper_memory(
        store_id, session_id, lambda record: applied(record, changes, events_kept=events_kept)
    )


async def load_for_turn(
    sessions: SessionStore,
    *,
    store_id: int,
    session_id: str,
    expected_revision: int | None,
    before_memory: BeforeMemory | None = None,
) -> LoadedSession:
    """The stored conversation, or a fresh one, with staleness settled.

    Shared by every kind of turn - a message, or a pick in a photo - so a stale
    screen is refused by one rule wherever the customer acted on it.

    An absent key is a new conversation **only when the client is not
    claiming to have seen one**. A request carrying `expected_session_
    revision=5` against a key that has expired is not starting fresh: its
    screen shows products from a session that no longer exists, and
    creating an empty one would then resolve "the second one" against
    nothing (M13 34).

    `before_memory`, when given, runs between reading the chat and joining
    what its shopper told us into it.
    """
    stored = await sessions.load(store_id, session_id)
    if before_memory is not None:
        handed_over = (
            stored is not None and signed_in_guest(stored.state, shopper_of(session_id)) is not None
        )
        await before_memory(stored is None, handed_over)
    envelope = await with_the_shoppers_cart(
        sessions, store_id, session_id, stored if stored is not None else new_session()
    )
    envelope = await with_what_they_told_us(sessions, store_id, session_id, envelope)

    if expected_revision is not None and expected_revision != envelope.session_revision:
        logger.info(
            "session_revision_stale",
            store_id=store_id,
            expected_revision=expected_revision,
            actual_revision=envelope.session_revision,
            existed=stored is not None,
        )
        raise SessionConflictError(
            expected_revision=expected_revision,
            actual_revision=envelope.session_revision,
        )

    return LoadedSession(
        envelope=envelope,
        loaded_revision=envelope.session_revision,
        existed=stored is not None,
        stored_state=envelope.state,
    )


async def commit_state(
    sessions: SessionStore,
    *,
    store_id: int,
    session_id: str,
    loaded: LoadedSession,
    state: AgentStateV1,
) -> int:
    """Persist a change of state that was not an exchange of words.

    For a tick: the customer picked a product on screen, which the agent must
    know about, but nothing was said and nothing is answered, so the
    conversation is left exactly as it was. Compare-and-set against the loaded
    revision, like every write (M13 18, 33).
    """
    state = counted(loaded.before_the_turn, state, None, datetime.now(UTC))
    envelope = loaded.envelope.advanced(state=state, conversation=loaded.envelope.conversation)
    committed = await sessions.save_if_revision(
        store_id, session_id, expected_revision=loaded.loaded_revision, envelope=envelope
    )
    if not committed:
        raise SessionConflictError(expected_revision=loaded.loaded_revision, store_id=store_id)
    await remember_turn(
        sessions,
        store_id=store_id,
        session_id=session_id,
        before=loaded.before_the_turn,
        after=state,
    )
    return envelope.session_revision


async def commit_exchange(
    sessions: SessionStore,
    settings: SessionSettings,
    *,
    store_id: int,
    session_id: str,
    loaded: LoadedSession,
    state: AgentStateV1,
    customer_said: str,
    response: CustomerResponse,
    agent: AgentPersona | None = None,
) -> int:
    """Persist one exchange that did not come from a typed message.

    For turns driven by a tap rather than words - a pick in a photo, a request
    to see the room. The history is language only, so the customer's side is
    recorded as the words `customer_said`, and the assistant's exactly as it
    was shown, prose and follow-up together.

    Compare-and-set against the revision this turn loaded: a turn that lost
    the race raises rather than returning a reply about a session that has
    moved on (M13 18, 33).
    """
    said = response.message
    if response.follow_up_question:
        said = f"{said} {response.follow_up_question}"
    exchange = (
        ConversationMessage(role=ConversationRole.USER, content=customer_said),
        ConversationMessage(
            role=ConversationRole.ASSISTANT,
            content=said,
            agent=agent,
            choices=tuple(c.label for c in response.choices)[:12],
        ),
    )
    state = counted(loaded.before_the_turn, state, settings.signals, datetime.now(UTC))
    envelope = loaded.envelope.advanced(
        state=state,
        conversation=next_history(
            loaded.envelope.conversation,
            exchange,
            settings,
            None,
            forgotten=state.memory_forgotten > loaded.envelope.state.memory_forgotten,
        ),
    )
    committed = await sessions.save_if_revision(
        store_id, session_id, expected_revision=loaded.loaded_revision, envelope=envelope
    )
    if not committed:
        raise SessionConflictError(expected_revision=loaded.loaded_revision, store_id=store_id)
    await remember_turn(
        sessions,
        store_id=store_id,
        session_id=session_id,
        before=loaded.before_the_turn,
        after=state,
        events_kept=settings.signals.events_kept,
    )
    return envelope.session_revision
