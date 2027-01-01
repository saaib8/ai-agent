"""One chat exchange: load, let the team work, check, persist, answer.

The order is the safety property:

**The client's revision is checked before anything is spent.** A request whose
screen is already stale is refused before any model or catalog call.

**The agents work on a staged copy.** Nothing they do is stored until their
reply has passed its checks; a turn that fails leaves the stored session
exactly as it was, and the customer gets the fixed reply.

**Nothing is returned that could not be persisted.** If another request
committed first, this reply describes a session that no longer exists and is
discarded rather than handed back as though it took effect.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.agents.chip_check import features_talked_of, worded_in_their_language
from app.agents.context import ToolContext
from app.agents.deadline import within
from app.agents.reply import customer_response, fallback, repaired, unsupported_figure
from app.agents.screen import keeps_the_screen
from app.agents.screen import presentation as build_presentation
from app.agents.screen_actions import tap_of
from app.agents.services import AgentServices
from app.agents.team import AgentTeam, TeamResult, TeamTurn, last_agent
from app.agents.tools.common import RespondArgs
from app.agents.trace import TraceEvent, TurnTrace
from app.agents.work import TurnWork
from app.core.config import SessionSettings
from app.core.exceptions import (
    AgentTurnIncompleteError,
    AgentTurnOutOfTimeError,
    ConfigurationError,
    IntegrationUnavailableError,
    LLMResponseInvalidError,
    SessionConflictError,
)
from app.core.logging import get_logger
from app.repositories.sessions import SessionStore
from app.schemas.agent_persona import AgentPersona
from app.schemas.agent_state import AgentStateV1
from app.schemas.agent_turn import CustomerResponse
from app.schemas.agent_updates import AgentStateUpdate, RoomProjectUpdate
from app.schemas.cart import CartView
from app.schemas.chat import ChatPresentation, ChatRequest, ChatResponse, WorkflowView
from app.schemas.chat_photo import ChatPhotoState
from app.schemas.conversation import ConversationContext, ConversationMessage, ConversationRole
from app.schemas.floor_plan import FloorPlanState
from app.schemas.furniture_finder import ShopperCredentials
from app.schemas.language import ReplyLanguage
from app.schemas.picks import LikedView, PickView
from app.schemas.product import ProductCandidate
from app.schemas.retailer import RetailerContext
from app.schemas.text_choice import asks_a_question
from app.schemas.turn_facts import TurnFacts
from app.schemas.visualization import (
    VISUALIZATION_ALLOWED,
    VISUALIZATION_UNRECOGNISED,
    visualization_access,
)
from app.services.agent_state import (
    apply_update,
    file_order_action,
    keep_screen,
    record_room_form,
    room_key,
)
from app.services.card_labels import card_labels
from app.services.chat_signals import counted
from app.services.cross_store_preferences import CrossStorePreferences
from app.services.fit_form import read_fit_form
from app.services.history_summary import Fold, HistorySummarizer, next_history
from app.services.product_display import displayed
from app.services.product_interaction import build_liked, build_picks
from app.services.reply_language import before_the_turn
from app.services.room_form import read_room_form
from app.services.session_turns import LoadedSession, load_for_turn, remember_turn, replied
from app.services.turn_facts import turn_facts
from app.taxonomy.rooms import RoomPieces

if TYPE_CHECKING:
    from app.services.chat_photo import ChatPhotoService

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class AgentTurn:
    """What the team's turn left: the state to store and the reply to show."""

    state: AgentStateV1
    response: CustomerResponse
    presentation: ChatPresentation | None
    owner: AgentPersona
    handoffs: tuple[AgentPersona, ...]
    language: ReplyLanguage
    picks: tuple[PickView, ...] | None
    liked: tuple[LikedView, ...] | None
    cart: CartView | None
    fold: Fold | None = None
    """The oldest messages' summary, made beside the agents, for the save to
    apply - None when nothing was due or none could be made."""
    facts: TurnFacts | None = None
    """What the turn did, for analytics - returned only when the request asks
    (`ChatRequest.include_facts`). None when it could not be built."""


class ChatRuntime:
    def __init__(
        self,
        team: AgentTeam,
        services: AgentServices,
        sessions: SessionStore,
        settings: SessionSettings,
        *,
        deadline_s: float = 40.0,
        room_deadline_s: float | None = None,
        arabic_replies: bool = False,
        summarizer: HistorySummarizer | None = None,
        draws_without_gateway: bool = False,
        shopper: ShopperCredentials | None = None,
        preferences: CrossStorePreferences | None = None,
    ) -> None:
        self._shopper = shopper
        self._preferences = preferences
        """A verified shopper's preferences carried from store to store; None
        when that is switched off (`Settings.shopper_preferences`)."""
        """The shopper's widget session the gateway forwarded with this
        request - what the finder runs as; None from the console."""
        self._draws_without_gateway = draws_without_gateway
        """Whether a request with no gateway answer on drawing may draw
        (`Settings.draws_without_gateway`)."""
        self._deadline_s = deadline_s
        self._room_deadline_s = room_deadline_s if room_deadline_s is not None else deadline_s
        self._team = team
        self._services = services
        self.on_event: Callable[[TraceEvent], None] | None = None
        """Told of each step as the agents take it - set by a streaming
        caller, None for an ordinary request."""
        self._sessions = sessions
        self._settings = settings
        self._arabic = arabic_replies
        self._summarizer = summarizer

    async def load_session(
        self, request: ChatRequest, context: RetailerContext | None = None
    ) -> LoadedSession:
        preferences = self._preferences

        async def cross_store(chat_is_new: bool, handed_over: bool) -> None:
            # Into this store's record before the chat reads it, so a new chat
            # - or one a guest just brought into their account - starts from
            # what they said in any store.
            if preferences is not None:
                await preferences.before_turn(
                    self._sessions,
                    store_id=request.store_id,
                    session_id=request.session_id,
                    shopper=self._shopper,
                    chat_is_new=chat_is_new,
                    handed_over=handed_over,
                )

        loaded = await load_for_turn(
            self._sessions,
            store_id=request.store_id,
            session_id=request.session_id,
            expected_revision=request.expected_session_revision,
            before_memory=cross_store if preferences is not None else None,
        )
        loaded = await self._with_store_cart(request, context, loaded)
        loaded = _with_room_form(request, loaded)
        if request.fit_form_action is not None:
            loaded = _with_fit_form(request, loaded, self._services.room_pieces)
        loaded = _with_order_action(request, loaded)
        return await self._with_photo(request, context, loaded)

    async def _with_photo(
        self, request: ChatRequest, context: RetailerContext | None, loaded: LoadedSession
    ) -> LoadedSession:
        """The loaded session with the photo sent with this message received:
        checked, room-checked once and kept, its record replacing any earlier
        photo's (docs/photos-and-cart-pictures-plan.md D2)."""
        if request.photo is None or context is None:
            return loaded
        service = self._services.chat_photos
        if service is None:
            raise ConfigurationError(
                detail="chat photos need redis and a configured session store",
                public_message="Photos are not available right now.",
            )
        record = await service.receive(
            request.photo, session_id=request.session_id, context=context
        )
        before = loaded.envelope.state
        plan = await self._floor_plan_in(record, request.session_id, context, service)
        if plan is not None:
            # A floor plan is not a photo to find furniture in or draw into:
            # it is kept apart, and the photo sent before it stays theirs.
            update: dict[str, object] = {"floor_plan": plan}
        else:
            update = {"chat_photo": record}
            if before.floor_plan is not None and before.floor_plan.sent_last:
                update["floor_plan"] = before.floor_plan.model_copy(update={"sent_last": False})
        state = before.model_copy(update=update)
        return replace(loaded, envelope=loaded.envelope.model_copy(update={"state": state}))

    async def _floor_plan_in(
        self,
        record: ChatPhotoState,
        session_id: str,
        context: RetailerContext,
        photos: ChatPhotoService,
    ) -> FloorPlanState | None:
        """The floor plan this photo is, read - or None. Only a photo the room
        check said is not a room is read, so a room photo costs nothing more
        (app/services/floor_plan.py)."""
        reader = self._services.floor_plans
        if reader is None or record.is_room is not False:
            return None
        photo = await photos.load(record, session_id=session_id, context=context)
        if photo is None:
            return None
        return await reader.read(photo, session_id=session_id, context=context)

    async def _with_store_cart(
        self, request: ChatRequest, context: RetailerContext | None, loaded: LoadedSession
    ) -> LoadedSession:
        """The loaded session with our cart made to match the store's own cart,
        when the widget sent it (`ChatRequest.store_cart`).

        Done here, before the turn starts, so the agents read the real cart and
        the reply's `cart.changes` (measured from this state) never tells the
        widget to copy back into the store what came from the store.
        """
        mirror = self._services.store_cart_mirror  # None where switched off
        if request.store_cart is None or context is None or mirror is None:
            return loaded
        state = await mirror.mirrored(loaded.envelope.state, request.store_cart, context)
        if state is loaded.envelope.state:
            return loaded
        return replace(loaded, envelope=loaded.envelope.model_copy(update={"state": state}))

    async def run_agents(
        self, request: ChatRequest, context: RetailerContext, loaded: LoadedSession
    ) -> AgentTurn:
        """The team's turn - and, beside it, the summary of the oldest
        messages when the conversation is about to outgrow its window."""
        if self._summarizer is None:
            return await self._team_turn(request, context, loaded)
        folding = asyncio.create_task(self._summarizer.fold(loaded.envelope.conversation))
        try:
            turn = await self._team_turn(request, context, loaded)
        except BaseException:
            folding.cancel()
            if folding.done() and not folding.cancelled():
                folding.exception()  # retrieved, so a failed fold is not reported twice
            raise
        return replace(turn, fold=await self._collected(folding))

    async def _collected(self, folding: asyncio.Task[Fold | None]) -> Fold | None:
        """The summary, if it is ready soon after the team: the customer never
        waits on it for more than `summary.wait_after_turn_s`. Not ready, it is
        cancelled and the next turn folds instead - nothing is dropped meanwhile."""
        try:
            return await asyncio.wait_for(folding, self._settings.summary.wait_after_turn_s)
        except TimeoutError:
            logger.info("history_summary_skipped", reason="not ready after the turn")
            return None
        except Exception:
            # A defect in a side step must not discard a reply the agents have
            # finished: logged in full, and the turn is saved unfolded.
            logger.exception("history_summary_defect")
            return None

    async def _team_turn(
        self, request: ChatRequest, context: RetailerContext, loaded: LoadedSession
    ) -> AgentTurn:
        pre_turn = loaded.envelope.state
        language = self._language(request, pre_turn)
        tap = tap_of(request, pre_turn)
        plan_now = bool(
            request.photo is not None
            and pre_turn.floor_plan is not None
            and pre_turn.floor_plan.sent_last
        )
        turn = TeamTurn(
            message=request.message,
            conversation=loaded.envelope.conversation,
            state=pre_turn,
            context=ToolContext(
                retailer=context,
                services=self._services,
                language=language,
                tap_cards=tap.cards if tap is not None else (),
                tapped=tap.event.button if tap is not None else None,
                with_their_photo=bool(tap is not None and tap.event.in_their_photo),
                photo_sent_now=request.photo is not None and not plan_now,
                floor_plan_sent_now=plan_now,
                shopper=self._shopper,
                shopper_identity=request.shopper_identity,
                finder_access=self.finder_access(request),
                customer_said=request.message if tap is None else None,
                visualization=self.visualization(request),
                session_id=request.session_id,
            ),
            tap=tap,
        )
        # Who a fixed reply speaks as: the agent they were talking to.
        spoke_last = last_agent(loaded.envelope.conversation) or AgentPersona.SARA
        trace = TurnTrace(
            store_id=context.store_id, path="tap" if tap else "typed", listener=self.on_event
        )
        tapped = tap.event.button if tap is not None else None

        def facts(
            work: TurnWork | None,
            path: tuple[AgentPersona, ...] = (),
            ended: str | None = None,
        ) -> TurnFacts | None:
            # Built only for a request that asks: an ordinary turn pays nothing.
            if not request.include_facts:
                return None
            return turn_facts(trace, work, path=path, tapped=tapped, fallback=ended)

        try:
            # One deadline for all of it: the agents, and the reply's rewrite.
            result, reply = await within(
                self._worked(turn, trace),
                short_s=self._deadline_s,
                long_s=self._room_deadline_s,
                extended=lambda: trace.room_design or trace.rendering,
            )
        except TimeoutError:
            trace.finish(owner=None, fallback="turn deadline")
            return await self._finished(
                pre_turn,
                pre_turn,
                fallback(language.value, out_of_time=True),
                None,
                spoke_last,
                (),
                language,
                context,
                facts=facts(None, ended="turn deadline"),
            )
        except LLMResponseInvalidError as exc:
            # Our failure to understand, never the customer's: the fixed
            # reply, with nothing the turn did kept.
            reason = str(exc.context.get("reason", exc.code))
            trace.finish(owner=None, fallback=reason)
            return await self._finished(
                pre_turn,
                pre_turn,
                fallback(language.value, out_of_time=isinstance(exc, AgentTurnOutOfTimeError)),
                None,
                spoke_last,
                (),
                language,
                context,
                facts=facts(None, ended=reason),
            )
        state = result.work.staged
        if keeps_the_screen(reply.show, result.work):
            # Nothing this turn found was right to show: the screen, and what
            # "the second one" means, stay as they were - unless the turn built
            # a grid of kinds, which is always shown.
            state = keep_screen(state, pre_turn)
        # The language is the replying agent's call - the language it answered
        # in - and the cards and buttons follow it; a store's locale still wins.
        if self._arabic and request.locale is None and reply.language is not None:
            language = ReplyLanguage(reply.language)
        if self._arabic and language is not pre_turn.reply_language:
            state = state.model_copy(update={"reply_language": language})
        trace.finish(owner=result.owner.value)
        arabic = language is ReplyLanguage.AR
        features = features_talked_of(self._services, state) if arabic else ()
        reply = reply.model_copy(
            update={
                "choices": worded_in_their_language(
                    reply.choices, self._services.attributes, arabic, features=features
                ),
                "card_actions": worded_in_their_language(
                    reply.card_actions, self._services.attributes, arabic, features=features
                ),
            }
        )
        screen = build_presentation(
            result.work,
            state,
            # Answers to its question, or - under a list - its chips on the cards.
            customer_response(reply).choices or reply.card_actions,
            language,
            reply.show,
            shopper_identity=request.shopper_identity,
            asks=asks_a_question(reply.message, reply.follow_up_question),
        )
        return await self._finished(
            pre_turn,
            state,
            reply,
            screen,
            result.owner,
            result.handoffs,
            language,
            context,
            facts=facts(result.work, result.handoffs),
        )

    async def _worked(self, turn: TeamTurn, trace: TurnTrace) -> tuple[TeamResult, RespondArgs]:
        result = await self._team.run(turn, trace)
        return result, await self._checked(turn, result, trace)

    async def _checked(self, turn: TeamTurn, result: TeamResult, trace: TurnTrace) -> RespondArgs:
        """The reply, once its figures are all ones a tool or the customer gave."""
        said = (turn.tap.said,) if turn.tap is not None else ()
        broke = unsupported_figure(
            result.reply,
            result.work,
            turn.message,
            turn.conversation,
            result.views,
            also_said=said,
        )
        if broke is None:
            return result.reply
        logger.warning("agent_reply_figure_unsupported", field=broke.field)
        try:
            corrected = await self._team.rewrite(
                turn,
                result,
                f"the figure {broke.value} came from no tool and no customer message - write "
                "figures as {key} from figures, and work out any sum with calculate",
                trace,
            )
        except (AgentTurnIncompleteError, LLMResponseInvalidError):
            # The rewrite itself failed: what the agents did still stands, and
            # the first reply loses only its unsupported sentences.
            corrected = result.reply
        again = unsupported_figure(
            corrected,
            result.work,
            turn.message,
            turn.conversation,
            result.views,
            also_said=said,
        )
        if again is None:
            return corrected
        # Twice a figure nobody gave: the sentences that carry one go, and
        # the rest of the reply stands. Only a reply with nothing left ends on
        # the fixed words.
        kept = repaired(
            corrected,
            result.work,
            turn.message,
            turn.conversation,
            result.views,
            also_said=said,
        )
        if kept is None:
            raise LLMResponseInvalidError(reason="reply figures unsupported twice")
        logger.warning("agent_reply_figure_sentences_dropped", field=again.field)
        return kept

    async def _finished(
        self,
        pre_turn: AgentStateV1,
        state: AgentStateV1,
        reply: RespondArgs,
        screen: ChatPresentation | None,
        owner: AgentPersona,
        handoffs: tuple[AgentPersona, ...],
        language: ReplyLanguage,
        context: RetailerContext,
        *,
        facts: TurnFacts | None = None,
    ) -> AgentTurn:
        picks, liked, cart = await self._tray(pre_turn, state, language, context)
        return AgentTurn(
            state=state,
            response=customer_response(reply),
            presentation=screen,
            owner=owner,
            handoffs=handoffs,
            language=language,
            picks=picks,
            liked=liked,
            cart=cart,
            facts=facts,
        )

    async def _tray(
        self,
        pre_turn: AgentStateV1,
        state: AgentStateV1,
        language: ReplyLanguage,
        context: RetailerContext,
    ) -> tuple[tuple[PickView, ...] | None, tuple[LikedView, ...] | None, CartView | None]:
        """The picks, likes and cart after the turn, from one fresh read."""
        interaction = state.product_interaction
        wanted = tuple(
            dict.fromkeys((*interaction.selected_product_ids, *interaction.liked_product_ids))
        )
        products: tuple[ProductCandidate, ...] = ()
        if wanted:
            try:
                products = tuple(await self._services.hydration.hydrate_ids(wanted, context))
            except IntegrationUnavailableError:
                return None, None, None
        display = self._services.display
        picks = build_picks(state, products, display, language, links=context.restricted)
        liked = build_liked(state, products, display, language, links=context.restricted)
        cart = None
        if self._services.cart is not None:
            try:
                cart = await self._services.cart.view(
                    state, picks, context, language, before=pre_turn
                )
            except IntegrationUnavailableError:
                cart = None
        return picks, liked, cart

    async def persist(self, request: ChatRequest, loaded: LoadedSession, turn: AgentTurn) -> int:
        """Commit the turn, or refuse because another request already did."""
        state = counted(
            loaded.before_the_turn, turn.state, self._settings.signals, datetime.now(UTC)
        )
        # This reply was the one a sign-in mid-chat waited for.
        state = replied(state)
        envelope = loaded.envelope.advanced(
            state=state,
            conversation=self.next_conversation(loaded, request, turn),
        )
        committed = await self._sessions.save_if_revision(
            request.store_id,
            request.session_id,
            expected_revision=loaded.loaded_revision,
            envelope=envelope,
        )
        if not committed:
            raise SessionConflictError(
                expected_revision=loaded.loaded_revision, store_id=request.store_id
            )
        await remember_turn(
            self._sessions,
            store_id=request.store_id,
            session_id=request.session_id,
            before=loaded.before_the_turn,
            after=state,
            events_kept=self._settings.signals.events_kept,
        )
        if self._preferences is not None:
            await self._preferences.after_turn(
                self._sessions,
                store_id=request.store_id,
                session_id=request.session_id,
                shopper=self._shopper,
            )
        return envelope.session_revision

    def next_conversation(
        self, loaded: LoadedSession, request: ChatRequest, turn: AgentTurn
    ) -> ConversationContext:
        said = turn.response.message
        if turn.response.follow_up_question:
            said = f"{said} {turn.response.follow_up_question}"
        tap = tap_of(request, loaded.envelope.state)
        customer = (
            tap.recorded if tap is not None and not request.message.strip() else request.message
        )
        exchange = (
            ConversationMessage(role=ConversationRole.USER, content=customer or "…"),
            ConversationMessage(
                role=ConversationRole.ASSISTANT,
                content=said,
                agent=turn.owner,
                choices=offered(turn),
            ),
        )
        return next_history(
            loaded.envelope.conversation,
            exchange,
            self._settings,
            turn.fold,
            forgotten=turn.state.memory_forgotten > loaded.envelope.state.memory_forgotten,
        )

    def visualization(self, request: ChatRequest) -> str:
        """What this request may draw: the gateway's answer, else this
        deployment's default (docs/visualization-in-chat-plan.md D1)."""
        access = visualization_access(
            request.visualization, without_gateway=self._draws_without_gateway
        )
        if access == VISUALIZATION_UNRECOGNISED:
            logger.warning("visualization_answer_unrecognised", store_id=request.store_id)
        return access

    def finder_access(self, request: ChatRequest) -> str:
        """Whether this request may use the finder: the gateway's answer, else
        this deployment's default, as for pictures (plan D7)."""
        access = visualization_access(
            request.furniture_finder, without_gateway=self._draws_without_gateway
        )
        if access == VISUALIZATION_UNRECOGNISED:
            logger.warning("finder_answer_unrecognised", store_id=request.store_id)
        return access

    def public_response(self, request: ChatRequest, revision: int, turn: AgentTurn) -> ChatResponse:
        return ChatResponse(
            session_id=request.session_id,
            session_revision=revision,
            response=turn.response,
            presentation=displayed(turn.presentation, self._services.display, turn.language),
            picks=turn.picks,
            liked=turn.liked,
            cart=turn.cart,
            reply_language=turn.language if self._arabic else None,
            agent=turn.owner,
            workflow=WorkflowView(owner=turn.owner, handoffs=turn.handoffs),
            labels=card_labels(turn.language if self._arabic else None),
            can_visualize=self._services.visualizer is not None
            and self.visualization(request) == VISUALIZATION_ALLOWED,
            # Only for the backend's saved-chat analytics, which asks for them
            # and takes them off before the reply reaches the widget.
            facts=turn.facts if request.include_facts else None,
        )

    async def run(self, request: ChatRequest, context: RetailerContext) -> ChatResponse:
        """Every phase, in order - the sequence the graph walks."""
        started = time.perf_counter()
        loaded = await self.load_session(request, context)
        turn = await self.run_agents(request, context, loaded)
        revision = await self.persist(request, loaded, turn)
        logger.info(
            "chat_turn_completed",
            store_id=request.store_id,
            revision_before=loaded.loaded_revision,
            revision_after=revision,
            owner=turn.owner.value,
            handoffs=[a.value for a in turn.handoffs],
            elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return self.public_response(request, revision, turn)

    def _language(self, request: ChatRequest, state: AgentStateV1) -> ReplyLanguage:
        """The language this turn's tools word what they build in (a form, the
        cards) before any agent has replied: the store's locale, else Arabic
        letters in the message, else the session's own (docs/arabic-replies-plan.md)."""
        if not self._arabic:
            return ReplyLanguage.EN
        if request.locale is not None:
            return request.locale
        return before_the_turn(state.reply_language, request.message, None).reply


def offered(turn: AgentTurn) -> tuple[str, ...]:
    """Every answer the customer could tap beside the reply, by its label: the
    reply's chips, those drawn under its cards, and the store's support buttons
    code drew."""
    shown = turn.presentation
    support = shown.support if shown is not None else None
    channels = support.channels if support is not None else ()
    drawn = shown.choices if shown is not None else ()
    labels = (
        *(c.label for c in turn.response.choices),
        *(c.label for c in drawn),
        *(c.label for c in channels),
    )
    return tuple(dict.fromkeys(labels))[:12]


def _with_order_action(request: ChatRequest, loaded: LoadedSession) -> LoadedSession:
    """The loaded session with what an order card sent - the code for a change,
    a new address, where the store should reply - kept where Faysal's tools read
    it, before any model runs, so none of it is ever words in the chat
    (CLAUDE.md 38)."""
    action = request.order_action
    if action is None:
        return loaded
    state = file_order_action(loaded.envelope.state, action)
    return replace(loaded, envelope=loaded.envelope.model_copy(update={"state": state}))


def _with_fit_form(
    request: ChatRequest, loaded: LoadedSession, rooms: RoomPieces | None
) -> LoadedSession:
    """The loaded session with the fit form's answers saved where Nora reads
    them, before she runs (docs/fit-form-plan.md): the room and its length and
    width noted as note_room would - a room being designed or in the cart is
    never given up for another by a fit check, whose size then goes to her
    with the answers alone. The product it checks is in focus since the form
    was shown."""
    action = request.fit_form_action
    state = loaded.envelope.state
    record = state.fit_form
    if action is None or record is None:
        return loaded
    answers = read_fit_form(record, action)
    if answers is None:
        return loaded
    named = answers.room
    if not answers.skipped and (answers.geometry is not None or named is not None):
        room = state.room_project
        on_record = {room_key(w) for w in (room.room_kind, room.room_type) if w} if room else set()
        another = named is not None and bool(on_record) and room_key(named) not in on_record
        in_progress = room is not None and bool(room.in_cart or room.bundle_items or room.pieces)
        if not (another and in_progress):
            new_room = named is not None and (another or not on_record)
            kind = named.replace(" ", "_") if named is not None else None
            state = apply_update(
                state,
                AgentStateUpdate(
                    room_project=RoomProjectUpdate(
                        room_type=named if new_room else None,
                        room_kind=(
                            kind if new_room and rooms is not None and kind in rooms.kinds else None
                        ),
                        geometry=answers.geometry,
                        clear_geometry=another and answers.geometry is None,
                        size_declined=False if answers.geometry is not None else None,
                    )
                ),
            )
    return replace(loaded, envelope=loaded.envelope.model_copy(update={"state": state}))


def _with_room_form(request: ChatRequest, loaded: LoadedSession) -> LoadedSession:
    """The loaded session with the room form's answers saved where they can be
    read without guessing - a budget chip or a plain amount, a size chip or
    "4 x 5", a seats chip, a purpose chip - before Nora reads them
    (docs/room-one-form-plan.md). The colours, style and anything else in their
    words are hers to read. Only for a room being started: a room already built
    or in the cart is never changed by a form for another."""
    action = request.room_form_action
    state = loaded.envelope.state
    record = state.room_form
    if action is None or record is None:
        return loaded
    answers = read_room_form(record, action)
    if answers is None:
        return loaded
    room = state.room_project
    started = room is None or not (room.in_cart or room.bundle_items)
    read = (answers.budget, answers.geometry, answers.head_count, answers.purpose)
    if started and any(value is not None for value in read):
        state = apply_update(
            state,
            AgentStateUpdate(
                room_project=RoomProjectUpdate(
                    budget=answers.budget,
                    geometry=answers.geometry,
                    size_declined=False if answers.geometry is not None else None,
                    regular_seating_count=answers.head_count,
                    seats_carried=False if answers.head_count is not None else None,
                    purpose=answers.purpose,
                )
            ),
        )
    if record.colours or record.styles:
        # The look was on the form: answered or left blank, it is not asked
        # again - blank leaves it to Nora, as "You decide" does.
        state = record_room_form(state, record.model_copy(update={"looks_answered": True}))
    return replace(loaded, envelope=loaded.envelope.model_copy(update={"state": state}))
