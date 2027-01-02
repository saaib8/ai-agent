"""Ticking and unticking products: the customer's picks, changed silently.

A tick is not a conversation turn. Nothing is said and nothing is answered, so
the conversation is left exactly as it was - but the session changes, because
the agent has to know what the customer picked: "compare the two I picked" and
"what goes with it?" read the picks next turn (CLAUDE.md 19).

The first pick of its kind is the one exception, and even then the tick itself
stays silent: the response says which pick has companions worth showing, and
the client asks for them as a turn of its own. A second sofa picked to compare
with the first is simply saved.

The update is the one a typed "I'll take the second one" makes, from the same
shared function, so typing and tapping cannot record different things
(CLAUDE.md 17.1). A card is named by its position in the results on screen and
a pick by its position in the picks; both resolve against verified state, and
no product id ever arrives from the client (CLAUDE.md 20.2).
"""

from __future__ import annotations

from collections.abc import Sequence

from app.agents.operations.rooms import open_room_options
from app.core.config import CustomerAgentSettings
from app.core.exceptions import (
    CartQuantityError,
    IntegrationUnavailableError,
    PickLimitError,
    PickUnavailableError,
    SessionConflictError,
)
from app.core.logging import get_logger
from app.repositories.sessions import SessionStore
from app.schemas.agent_decision import ProductInteractionOp
from app.schemas.agent_state import AgentStateV1
from app.schemas.agent_updates import (
    AddItems,
    AgentStateUpdate,
    ProductInteractionUpdate,
    RemoveItems,
    ReplaceItems,
    SetCartQuantity,
)
from app.schemas.cart import (
    CartQuery,
    CartRefusalReason,
    CartResponse,
    CartSyncRequest,
    CartView,
)
from app.schemas.language import ReplyLanguage
from app.schemas.picks import (
    AddedFollowUp,
    DeselectPickAction,
    LikeCardAction,
    PicksRequest,
    PicksResponse,
    PickView,
    SelectLikedAction,
    SelectPickAction,
    SetQuantityAction,
    UnlikeAction,
)
from app.schemas.product import ProductCandidate
from app.schemas.product_action import AddedToCartAction
from app.schemas.resolution import (
    ReferenceFailureReason,
    ReferenceUnresolved,
    ResolvedProductReference,
)
from app.schemas.retailer import RetailerContext
from app.schemas.session import new_session
from app.services.agent_state import apply_update
from app.services.card_labels import card_labels
from app.services.cart import CartService
from app.services.hydration import ProductHydrationService
from app.services.picks_words import say
from app.services.product_display import ProductDisplayWords
from app.services.product_interaction import build_liked, build_picks, interaction_update
from app.services.reference_resolver import ProductReferenceResolver
from app.services.session_turns import commit_state, load_for_turn, with_the_shoppers_cart
from app.services.store_cart_check import StoreCartCheck
from app.services.store_cart_mirror import StoreCartMirror

logger = get_logger(__name__)

_SYNC_ATTEMPTS = 3
"""How many times a cart sync is tried when a chat turn saved the conversation
first: each try mirrors the store's cart onto what that turn saved."""


def _liked_card(
    outcome: ResolvedProductReference | ReferenceUnresolved, language: ReplyLanguage
) -> int:
    """The product a ♡ names, or the reason it names none, in our words."""
    if isinstance(outcome, ReferenceUnresolved):
        raise PickUnavailableError(
            public_message=say(
                language,
                "gone_like"
                if outcome.reason is ReferenceFailureReason.PRODUCT_UNAVAILABLE
                else "off_screen_like",
            ),
            reason=str(outcome.reason),
        )
    return outcome.product_id


class PicksRuntime:
    """One tick or untick, applied and persisted, with the picks as they stand."""

    def __init__(
        self,
        references: ProductReferenceResolver,
        hydration: ProductHydrationService,
        sessions: SessionStore,
        settings: CustomerAgentSettings,
        display: ProductDisplayWords | None = None,
        cart: CartService | None = None,
        store_check: StoreCartCheck | None = None,
        store_cart_mirror: StoreCartMirror | None = None,
    ) -> None:
        self._store_cart_mirror = store_cart_mirror
        """Makes our cart match the store's own for `sync_cart`; None where
        that is switched off (`salla.mirror_store_cart`)."""
        self._store_check = store_check
        """Asks the store's own cart before a tap puts more in ours; None
        where it is not asked (CLAUDE.md 36)."""
        self._cart = cart
        """The picks with how many of each, priced (CLAUDE.md 36); None
        reports no cart."""
        self._display = display
        """The tray's text, ready to show in the conversation's language."""
        self._arabic_replies = settings.arabic_replies
        self._references = references
        self._hydration = hydration
        self._sessions = sessions
        self._max_picks = settings.max_picks
        self._max_quantity = settings.cart_max_quantity
        self._max_likes = settings.max_likes
        self._buttons = settings.designer_led_buttons

    def _language(self, state: AgentStateV1) -> ReplyLanguage:
        """The conversation's language, as the session holds it - English while
        Arabic replies are off or nothing has settled it."""
        if not self._arabic_replies:
            return ReplyLanguage.EN
        return state.reply_language or ReplyLanguage.EN

    async def apply(self, request: PicksRequest, context: RetailerContext) -> PicksResponse:
        """Load, change, commit, report.

        The revision is checked before anything changes, exactly as for a
        message: a tick on a list that has since been replaced would pick a
        product the customer never saw. A tick on a card already picked, or an
        untick that changes nothing, commits nothing.
        """
        loaded = await load_for_turn(
            self._sessions,
            store_id=request.store_id,
            session_id=request.session_id,
            expected_revision=request.expected_session_revision,
        )
        state = loaded.envelope.state
        updated = await self._changed(request, state, context)

        revision = loaded.envelope.session_revision
        if updated is not None:
            revision = await commit_state(
                self._sessions,
                store_id=request.store_id,
                session_id=request.session_id,
                loaded=loaded,
                state=updated,
            )
        final = updated or state
        picked = final.product_interaction.selected_product_ids
        liked = final.product_interaction.liked_product_ids if self._buttons else ()
        wanted = tuple(dict.fromkeys((*picked, *liked)))
        products = await self._hydration.hydrate_ids(wanted, context) if wanted else []
        goes_with = (
            self._goes_with(picked, products)
            if updated is not None
            and isinstance(request.action, SelectPickAction | SelectLikedAction)
            else None
        )
        logger.info(
            "picks_changed",
            store_id=context.store_id,
            action=request.action.kind,
            changed=updated is not None,
            pick_count=len(picked),
            goes_with=goes_with is not None,
        )
        language = self._language(final)
        picks = build_picks(final, products, self._display, language, links=context.restricted)
        return PicksResponse(
            session_id=request.session_id,
            session_revision=revision,
            picks=picks,
            liked=(
                build_liked(final, products, self._display, language, links=context.restricted)
                if self._buttons
                else None
            ),
            goes_with=goes_with,
            follow_up=_follow_up(goes_with, picks, language),
            cart=(
                await self._cart.view(final, picks, context, language, before=state)
                if self._cart is not None
                else None
            ),
        )

    async def read_cart(self, query: CartQuery, context: RetailerContext) -> CartResponse:
        """The cart as it stands, read fresh, changing nothing.

        A conversation that has not started - or whose session expired - has
        an empty cart at revision 0, never an error: a client may ask before
        the first message.
        """
        stored = await self._sessions.load(query.store_id, query.session_id)
        envelope = await with_the_shoppers_cart(
            self._sessions,
            query.store_id,
            query.session_id,
            stored if stored is not None else new_session(),
        )
        state = envelope.state
        picked = state.product_interaction.selected_product_ids
        products = await self._hydration.hydrate_ids(picked, context) if picked else []
        language = self._language(state)
        picks = build_picks(state, products, self._display, language, links=context.restricted)
        cart = (
            await self._cart.view(state, picks, context, language)
            if self._cart is not None
            else CartView()
        )
        logger.info(
            "cart_read",
            store_id=context.store_id,
            lines=len(cart.lines),
            unavailable=cart.unavailable,
        )
        return CartResponse(
            session_id=query.session_id,
            session_revision=envelope.session_revision,
            cart=cart,
        )

    async def sync_cart(self, request: CartSyncRequest, context: RetailerContext) -> CartResponse:
        """Our cart made to match the store's own cart, with no turn of the
        conversation (CLAUDE.md 36).

        The widget sends it whenever the shopper's cart changes on the store's
        own page - a product removed, a quantity changed, one added there. No
        agent runs and nothing is said: only the cart changes, so the next reply
        answers from what is really in it.

        Steps:
        1. load the conversation (a new one when there is none yet);
        2. rebuild its cart from the store's (`StoreCartMirror`);
        3. save it - only when something changed - as a change of state, leaving
           the conversation's words as they were;
        4. answer the cart as it now stands, with no `changes`: they came from
           the store, so there is nothing for the widget to copy back.

        A chat turn that saves the conversation while this runs wins the race;
        this is then tried again on top of what it saved, so neither is lost.
        """
        for attempt in range(1, _SYNC_ATTEMPTS + 1):
            loaded = await load_for_turn(
                self._sessions,
                store_id=request.store_id,
                session_id=request.session_id,
                expected_revision=None,
            )
            state = loaded.envelope.state
            revision = loaded.envelope.session_revision
            mirrored = (
                await self._store_cart_mirror.mirrored(state, request.store_cart, context)
                if self._store_cart_mirror is not None
                else state
            )
            if mirrored is not state:
                try:
                    revision = await commit_state(
                        self._sessions,
                        store_id=request.store_id,
                        session_id=request.session_id,
                        loaded=loaded,
                        state=mirrored,
                    )
                except SessionConflictError:
                    if attempt == _SYNC_ATTEMPTS:
                        raise
                    logger.info("cart_sync_retried", store_id=context.store_id, attempt=attempt)
                    continue
            logger.info(
                "cart_synced",
                store_id=context.store_id,
                changed=mirrored is not state,
                lines=len(mirrored.product_interaction.selected_product_ids),
            )
            return await self._cart_of(request.session_id, revision, mirrored, context)
        raise AssertionError("unreachable: the last attempt returns or raises")

    async def _cart_of(
        self, session_id: str, revision: int, state: AgentStateV1, context: RetailerContext
    ) -> CartResponse:
        """The cart `state` holds, priced fresh, with nothing reported as changed."""
        picked = state.product_interaction.selected_product_ids
        products = await self._hydration.hydrate_ids(picked, context) if picked else []
        language = self._language(state)
        picks = build_picks(state, products, self._display, language, links=context.restricted)
        cart = (
            await self._cart.view(state, picks, context, language)
            if self._cart is not None
            else CartView()
        )
        return CartResponse(session_id=session_id, session_revision=revision, cart=cart)

    @staticmethod
    def _goes_with(picked: tuple[int, ...], products: Sequence[ProductCandidate]) -> int | None:
        """The new pick's number, for the client to open it as a turn: every
        pick - a second sofa as much as the first, and a kind nothing is paired
        with - comes into the conversation (CLAUDE.md 10.4). Which companions,
        if any, are offered is that turn's business.

        None when the new pick cannot be read back - it left the catalog
        between the tick and now - so the client is never sent to a pick that
        cannot be shown.
        """
        if not picked or picked[-1] not in {product.product_id for product in products}:
            return None
        return len(picked)

    async def _changed(
        self, request: PicksRequest, state: AgentStateV1, context: RetailerContext
    ) -> AgentStateV1 | None:
        """The state after the action, or None when it changes nothing - and
        when it cannot be done, why, in the conversation's language."""
        picked = state.product_interaction.selected_product_ids
        language = self._language(state)
        if isinstance(request.action, LikeCardAction | UnlikeAction | SelectLikedAction):
            if not self._buttons:
                raise PickUnavailableError(
                    public_message=say(language, "likes_off"), reason="likes_switched_off"
                )
            return await self._liked_changed(request.action, state, context, language)
        match request.action:
            case SelectPickAction(ordinal=ordinal, list_revision=list_revision):
                if open_room_options(state) is not None:
                    # A room piece's options go into the room, not the cart.
                    raise PickUnavailableError(
                        public_message=say(language, "room_option"), reason="room_option"
                    )
                outcome = await self._references.resolve_on_list(
                    ordinal, list_revision, state, context
                )
                if isinstance(outcome, ReferenceUnresolved):
                    raise PickUnavailableError(
                        public_message=(
                            say(language, "gone")
                            if outcome.reason is ReferenceFailureReason.PRODUCT_UNAVAILABLE
                            else None
                        ),
                        reason=str(outcome.reason),
                    )
                if outcome.product_id in picked:
                    return None
                if len(picked) >= self._max_picks:
                    raise PickLimitError(
                        public_message=say(language, "cart_full", max=self._max_picks)
                    )
                product_id = outcome.product_id
                await self._the_store_takes(product_id, 1, context, language)
                op = ProductInteractionOp.SELECT
            case SetQuantityAction(pick=pick, quantity=quantity):
                return await self._with_quantity(state, pick, quantity, context, language)
            case DeselectPickAction(pick=pick):
                if pick > len(picked):
                    raise PickUnavailableError(
                        public_message=say(language, "not_in_cart"), reason="pick_out_of_range"
                    )
                # Removing needs no catalog read: a pick that has left the
                # catalog is exactly the kind a customer wants to clear.
                product_id = picked[pick - 1]
                op = ProductInteractionOp.DESELECT
        return apply_update(
            state,
            AgentStateUpdate(product_interaction=interaction_update(op, product_id, state)),
        )

    async def _the_store_takes(
        self, product_id: int, quantity: int, context: RetailerContext, language: ReplyLanguage
    ) -> None:
        """Refuse a tap the store's own cart would refuse, in words to show."""
        if self._store_check is None:
            return
        refused = (await self._store_check.refusals({product_id: quantity}, context)).get(
            product_id
        )
        if refused is None:
            return
        match refused.reason:
            case CartRefusalReason.OUT_OF_STOCK:
                message = say(language, "out_of_stock")
            case CartRefusalReason.OVER_LIMIT:
                message = say(language, "over_limit", max=refused.max_quantity)
            case CartRefusalReason.NOT_IN_STORE:
                message = say(language, "not_in_store")
            case CartRefusalReason.UNCONFIRMED:
                message = say(language, "unconfirmed")
        raise PickUnavailableError(public_message=message, reason=str(refused.reason))

    async def _with_quantity(
        self,
        state: AgentStateV1,
        pick: int,
        quantity: int,
        context: RetailerContext,
        language: ReplyLanguage,
    ) -> AgentStateV1 | None:
        """How many of a cart product, from now on - or None when that is
        already how many. More of it is never more than the store has, where
        it says (known issue 37), and then the store's own cart is asked."""
        picked = state.product_interaction.selected_product_ids
        if pick > len(picked):
            raise PickUnavailableError(
                public_message=say(language, "not_in_cart"), reason="pick_out_of_range"
            )
        if quantity > self._max_quantity:
            raise CartQuantityError(
                public_message=say(language, "max_quantity", max=self._max_quantity)
            )
        product_id = picked[pick - 1]
        if state.product_interaction.quantity_of(product_id) == quantity:
            return None
        if quantity > state.product_interaction.quantity_of(product_id):
            try:
                found = await self._hydration.hydrate_ids((product_id,), context)
            except IntegrationUnavailableError:
                # Stock unread is no limit: the store's own cart is still asked.
                found = ()
            stock = found[0].listing.stock_quantity if found else None
            if stock is not None and quantity > stock:
                raise PickUnavailableError(
                    public_message=say(language, "only_left", count=stock), reason="only_left"
                )
            await self._the_store_takes(product_id, quantity, context, language)
        return apply_update(
            state,
            AgentStateUpdate(
                product_interaction=ProductInteractionUpdate(
                    cart_quantities=(SetCartQuantity(product_id=product_id, quantity=quantity),)
                )
            ),
        )

    async def _liked_changed(
        self,
        action: LikeCardAction | UnlikeAction | SelectLikedAction,
        state: AgentStateV1,
        context: RetailerContext,
        language: ReplyLanguage,
    ) -> AgentStateV1 | None:
        """A like, an unlike, or a pick from the liked list.

        A like is silent and never refused for being one too many: past the
        limit the oldest like is let go, since a like is a taste signal, not a
        shortlist. Selecting from the liked list is a pick like any other.
        """
        liked = state.product_interaction.liked_product_ids
        match action:
            case LikeCardAction(ordinal=ordinal, list_revision=list_revision):
                outcome = await self._references.resolve_on_list(
                    ordinal, list_revision, state, context
                )
                product_id = _liked_card(outcome, language)
                if product_id in liked:
                    return None
                change: AddItems[int] | RemoveItems[int] | ReplaceItems[int] = (
                    AddItems(items=(product_id,))
                    if len(liked) < self._max_likes
                    else ReplaceItems(
                        items=(*liked[len(liked) - self._max_likes + 1 :], product_id)
                    )
                )
            case UnlikeAction(liked=int(position)):
                if position > len(liked):
                    raise PickUnavailableError(
                        public_message=say(language, "not_in_liked"), reason="liked_out_of_range"
                    )
                change = RemoveItems(items=(liked[position - 1],))
            case UnlikeAction(ordinal=int(ordinal), list_revision=list_revision):
                product_id = _liked_card(
                    await self._references.resolve_on_list(ordinal, list_revision, state, context),
                    language,
                )
                if product_id not in liked:
                    return None
                change = RemoveItems(items=(product_id,))
            case SelectLikedAction(liked=position):
                picked = state.product_interaction.selected_product_ids
                if position > len(liked):
                    raise PickUnavailableError(
                        public_message=say(language, "not_in_liked"), reason="liked_out_of_range"
                    )
                product_id = liked[position - 1]
                if product_id in picked:
                    return None
                if len(picked) >= self._max_picks:
                    raise PickLimitError(
                        public_message=say(language, "cart_full", max=self._max_picks)
                    )
                if not await self._hydration.hydrate_ids((product_id,), context):
                    raise PickUnavailableError(
                        public_message=say(language, "gone"), reason="product_unavailable"
                    )
                await self._the_store_takes(product_id, 1, context, language)
                return apply_update(
                    state,
                    AgentStateUpdate(
                        product_interaction=interaction_update(
                            ProductInteractionOp.SELECT, product_id, state
                        )
                    ),
                )
        return apply_update(
            state,
            AgentStateUpdate(
                product_interaction=ProductInteractionUpdate(liked_product_ids=change)
            ),
        )


def _follow_up(
    pick: int | None, picks: Sequence[PickView], language: ReplyLanguage
) -> AddedFollowUp | None:
    """The turn a new pick opens: the customer's words in the conversation's
    language and the typed event, so a client sends it unchanged."""
    view = next((p for p in picks if p.pick == pick), None) if pick is not None else None
    if view is None:
        return None
    name = view.display.name if view.display is not None else view.name_english
    return AddedFollowUp(
        message=card_labels(language).say_added_to_cart.replace("{name}", name),
        product_action=AddedToCartAction(pick=view.pick),
    )
