"""The reducer: the only thing that writes state.

Pure and deterministic. No model, no database, no network, no clock. It takes
the state as it is and a typed proposal, and returns a new state built through
the real constructors so every invariant is re-checked on the way out. Nothing
is copied past a validator.

That last point is the whole safety argument. An agent proposes; this function
decides whether the result is a state that may exist. A proposal that would
lock a product outside its bundle, or focus one nobody has seen, is rejected
here rather than discovered later.

Two authorities, two entry points. :func:`apply_update` takes what an agent
proposed about the conversation. :func:`commit_search_results` records what
discovery actually executed, and is callable only by application code - which
is why it is a separate function rather than a field on the update schema.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.core.exceptions import InvalidRequestError
from app.schemas.agent_state import (
    MAX_CHAT_SIGNALS,
    MAX_EARLIER_LISTS,
    MAX_GOAL_MEMBERS,
    MAX_GOALS,
    MAX_NOTES,
    MAX_SEEN,
    MAX_TURNED_DOWN,
    ActiveSearchState,
    AgentStateV1,
    BundleItemState,
    BundleItemStatus,
    CartQuantity,
    ChatSignal,
    CrossSellPlan,
    CustomerPreferenceState,
    GoalKind,
    GoalState,
    GoalStatus,
    KindAsked,
    PickRoom,
    PresentedList,
    ProductInteractionState,
    RenderRecord,
    RoomDesignNeedState,
    RoomProjectState,
    SavedMeasurements,
    ShopperNote,
    Streaks,
)
from app.schemas.agent_updates import (
    ActiveSearchUpdate,
    AddBundleLine,
    AddItems,
    AgentStateUpdate,
    BundleLineSpec,
    BundleOperation,
    ClearSemanticIntent,
    CustomerPreferenceUpdate,
    DesignNeedRefinement,
    ProductInteractionUpdate,
    RefineBundle,
    RemoveBundleLine,
    ReplaceBundle,
    ReplaceDesignPlan,
    RoomProjectUpdate,
    SetBundleLineAcquisition,
    SetBundleLineQuantity,
    SetBundleLineStatus,
    SetCartQuantity,
    SetSemanticIntent,
    apply_items,
)
from app.schemas.design import MAX_NEXT_SIZES, MAX_PLACEMENTS, NextSize, Placement
from app.schemas.discovery import ProductSearchRequest
from app.schemas.fit_form import FitFormRecord
from app.schemas.geometry import MAX_WALL_NOTES, REPEATABLE_ROLES, RoomGeometry, WallNote
from app.schemas.orders import (
    AddressSent,
    OrderAction,
    OrderChange,
    OrderSummary,
    OrderSupportState,
    PendingOrderChange,
)
from app.schemas.product_form import ProductFormRecord
from app.schemas.query import ConstraintSemantics, ConstraintStrength, SemanticPreference
from app.schemas.room_form import RoomFormRecord
from app.services.order_words import address_line
from app.taxonomy.attributes import AttributeFamily

NO_RESULTS_REVISION = 0
"""A search exists but nothing has been presented for it yet."""


def apply_update(state: AgentStateV1, update: AgentStateUpdate) -> AgentStateV1:
    """A new state. The one passed in is never touched."""
    customer = _customer(state.customer_preferences, update.customer_preferences)
    search = _search(state.active_search, update.active_search)
    interaction = _interaction(state.product_interaction, update.product_interaction)
    room = _room(state.room_project, update.room_project)

    return AgentStateV1(
        customer_preferences=customer,
        active_search=search,
        product_interaction=interaction,
        room_project=room,
        seating_offer=state.seating_offer,
        swap_budget_offer=state.swap_budget_offer,
        finished_rooms=state.finished_rooms,
        goals=state.goals,
        room_swap=state.room_swap,
        kind_asked=state.kind_asked,
        cross_sell_plan=state.cross_sell_plan,
        last_render=state.last_render,
        chat_photo=state.chat_photo,
        floor_plan=state.floor_plan,
        room_form=state.room_form,
        order_support=state.order_support,
        product_form=state.product_form,
        fit_form=state.fit_form,
        reply_language=state.reply_language,
        signals=state.signals,
        streaks=state.streaks,
        going_in_circles=state.going_in_circles,
        forgets_seen=state.forgets_seen,
        forgets_seen_by=state.forgets_seen_by,
        memory_forgotten=state.memory_forgotten,
        from_before=state.from_before,
        signed_in_from=state.signed_in_from,
        welcome_back=state.welcome_back,
    )


# ── the application-owned result commit ─────────────────────────────────────


def commit_search_results(state: AgentStateV1, product_ids: tuple[int, ...]) -> AgentStateV1:
    """Record the result set discovery actually returned, in its order.

    **Application-owned.** Which products were presented is a fact about an
    executed search, not a proposal about the conversation, so this is
    deliberately not reachable through :class:`AgentStateUpdate`: an agent
    cannot claim a search ran, nor choose what it returned.

    Atomic by construction. The new revision, the presented list and the
    revision that list belongs to are all produced here from one value, so the
    state can never hold a revision its presented results do not match.
    """
    search = state.active_search
    if search is None:
        raise InvalidRequestError(reason="cannot commit search results without an active search")
    revision = search.revision + 1
    interaction = state.product_interaction
    return AgentStateV1(
        customer_preferences=state.customer_preferences,
        active_search=ActiveSearchState(
            request=search.request,
            semantics=search.semantics,
            semantic_preferences=search.semantic_preferences,
            semantic_intent=search.semantic_intent,
            ordered_by_pick=search.ordered_by_pick,
            from_product=search.from_product,
            seat_preference=search.seat_preference,
            lean=search.lean,
            revision=revision,
        ),
        product_interaction=ProductInteractionState(
            presented_product_ids=product_ids,
            presented_search_revision=revision,
            earlier_lists=_earlier_lists(interaction, revision),
            # A focus on the *previous results* no longer refers to anything
            # the customer can see, so it goes. A focus on something they
            # **chose** does not: a choice outlives the search that surfaced
            # it, which is exactly why the resolver treats focus as needing no
            # presentation lineage.
            #
            # The difference showed as a customer picking a sofa, being
            # offered tables, picking one, and then having no answer to "show
            # me the one I picked" - both choices were recorded and neither
            # was in focus, because the cross-sell search cleared it each time
            # (M20 1).
            focused_product_id=(
                interaction.focused_product_id
                if interaction.focused_product_id in interaction.selected_product_ids
                else None
            ),
            selected_product_ids=interaction.selected_product_ids,
            cart_quantities=interaction.cart_quantities,
            pick_rooms=interaction.pick_rooms,
            liked_product_ids=interaction.liked_product_ids,
            explored_product_ids=interaction.explored_product_ids,
            turned_down_product_ids=interaction.turned_down_product_ids,
            seen_product_ids=_newest((*interaction.seen_product_ids, *product_ids), MAX_SEEN),
            last_added_product_id=interaction.last_added_product_id,
            # Carried across the new results deliberately. A comparison stays
            # on screen while fresh results arrive behind it, and "the one from
            # the comparison" has to keep meaning the same product - which is
            # exactly what failed when a cross-sell search replaced the sofas a
            # customer was still counting (M15 1).
            compared_product_ids=interaction.compared_product_ids,
            compared_search_revision=interaction.compared_search_revision,
        ),
        room_project=state.room_project,
        seating_offer=state.seating_offer,
        swap_budget_offer=state.swap_budget_offer,
        finished_rooms=state.finished_rooms,
        goals=state.goals,
        room_swap=state.room_swap,
        kind_asked=state.kind_asked,
        cross_sell_plan=state.cross_sell_plan,
        last_render=state.last_render,
        chat_photo=state.chat_photo,
        floor_plan=state.floor_plan,
        room_form=state.room_form,
        order_support=state.order_support,
        product_form=state.product_form,
        fit_form=state.fit_form,
        reply_language=state.reply_language,
        signals=state.signals,
        streaks=state.streaks,
        going_in_circles=state.going_in_circles,
        forgets_seen=state.forgets_seen,
        forgets_seen_by=state.forgets_seen_by,
        memory_forgotten=state.memory_forgotten,
        from_before=state.from_before,
        signed_in_from=state.signed_in_from,
        welcome_back=state.welcome_back,
    )


def _earlier_lists(
    interaction: ProductInteractionState, revision: int
) -> tuple[PresentedList, ...]:
    """The lists that stay tickable once a new one is committed at `revision`.

    The list being replaced joins them, and the oldest fall away. A list at
    or past the new revision can only belong to a search lineage that has
    since started again, so its numbers no longer mean anything and it goes.
    """
    kept = [entry for entry in interaction.earlier_lists if entry.revision < revision]
    previous = interaction.presented_search_revision
    if previous is not None and previous < revision and interaction.presented_product_ids:
        kept.append(PresentedList(revision=previous, product_ids=interaction.presented_product_ids))
    return tuple(kept[-MAX_EARLIER_LISTS:])


def without_kind_budget(state: AgentStateV1, kind: str) -> AgentStateV1:
    """`state` with the budget saved for `kind` dropped - "price doesn't matter"
    - and its sizes kept (CLAUDE.md 13.5). Unchanged when it has none."""
    preferences = state.customer_preferences
    saved = preferences.measurements_for(kind)
    if saved is None or saved.price is None:
        return state
    others = tuple(m for m in preferences.measurements_by_type if m.commerce_subcategory != kind)
    kept = (
        (
            saved.model_copy(
                update={"price": None, "price_min_strength": None, "price_max_strength": None}
            ),
        )
        if saved.has_sizes
        else ()
    )
    return state.model_copy(
        update={
            "customer_preferences": preferences.model_copy(
                update={"measurements_by_type": (*others, *kept)}
            )
        }
    )


def remember_measurements(state: AgentStateV1, *, save_budget: bool = True) -> AgentStateV1:
    """Save the executed search's sizes and budget against its product type.

    **Application-owned**, and called only after a search the customer asked
    for has run - never for a room plan's or a similar-product search, whose
    sizes nobody stated. A search with no size forgets that type's sizes, and
    one with no budget its budget, which is how "any size" and "any price"
    stick. A search with no product type saves nothing. `save_budget` false
    (a search Nora or Salman ran, whose limit may be the room's, not the
    shopper's) keeps the kind's budget as it was.
    """
    search = state.active_search
    if search is None or search.request.commerce_subcategory is None:
        return state
    subcategory = search.request.commerce_subcategory
    preferences = state.customer_preferences
    others = tuple(
        saved
        for saved in preferences.measurements_by_type
        if saved.commerce_subcategory != subcategory
    )
    request, semantics = search.request, search.semantics
    price, price_min, price_max = request.price, semantics.price_min, semantics.price_max
    if not save_budget:
        earlier = preferences.measurements_for(subcategory)
        price = earlier.price if earlier is not None else None
        price_min = earlier.price_min_strength if earlier is not None else None
        price_max = earlier.price_max_strength if earlier is not None else None
    if request.dimensions or request.planar_dimensions is not None or price is not None:
        priced = price is not None
        others += (
            SavedMeasurements(
                commerce_subcategory=subcategory,
                dimensions=request.dimensions,
                dimension_semantics=semantics.dimensions,
                planar_dimensions=request.planar_dimensions,
                planar_semantics=semantics.planar_dimension,
                price=price,
                price_min_strength=price_min if priced else None,
                price_max_strength=price_max if priced else None,
            ),
        )
    return AgentStateV1(
        customer_preferences=_preferences(preferences, measurements_by_type=others),
        active_search=state.active_search,
        product_interaction=state.product_interaction,
        room_project=state.room_project,
        seating_offer=state.seating_offer,
        swap_budget_offer=state.swap_budget_offer,
        finished_rooms=state.finished_rooms,
        goals=state.goals,
        room_swap=state.room_swap,
        kind_asked=state.kind_asked,
        cross_sell_plan=state.cross_sell_plan,
        last_render=state.last_render,
        chat_photo=state.chat_photo,
        floor_plan=state.floor_plan,
        room_form=state.room_form,
        order_support=state.order_support,
        product_form=state.product_form,
        fit_form=state.fit_form,
        reply_language=state.reply_language,
        signals=state.signals,
        streaks=state.streaks,
        going_in_circles=state.going_in_circles,
        forgets_seen=state.forgets_seen,
        forgets_seen_by=state.forgets_seen_by,
        memory_forgotten=state.memory_forgotten,
        from_before=state.from_before,
        signed_in_from=state.signed_in_from,
        welcome_back=state.welcome_back,
    )


def remember_taste(
    state: AgentStateV1,
    *,
    colours: Sequence[str] = (),
    styles: Sequence[str] = (),
    materials: Sequence[str] = (),
    avoid_colours: Sequence[str] = (),
    avoid_styles: Sequence[str] = (),
    avoid_materials: Sequence[str] = (),
    forget: Sequence[str] = (),
    room: str | None = None,
) -> AgentStateV1:
    """Record the taste a customer said, in approved values.

    What they like and what they would rather avoid exclude each other within
    one family: a colour liked now leaves the colours avoided, and one avoided
    now leaves the colours they like - Gold the colour never touches Gold the
    material. `forget` takes a value off every list. All of it orders results
    and none of it filters (CLAUDE.md 12.4); a material is the product's one
    main material (CLAUDE.md 5).
    """
    current = state.customer_preferences
    liked = {
        AttributeFamily.COLOR: tuple(colours),
        AttributeFamily.STYLE: tuple(styles),
        AttributeFamily.MATERIAL: tuple(materials),
    }
    avoiding = {
        AttributeFamily.COLOR: set(avoid_colours),
        AttributeFamily.STYLE: set(avoid_styles),
        AttributeFamily.MATERIAL: set(avoid_materials),
    }
    dropped = {family: set(forget) | values for family, values in avoiding.items()}
    kept = tuple(
        p
        for p in current.semantic_preferences
        if (p.canonical_value or p.raw_value) not in dropped[p.family] | set(liked[p.family])
    )
    added = tuple(
        SemanticPreference(
            family=family,
            raw_value=value,
            canonical_value=value,
            strength=ConstraintStrength.PREFERRED,
        )
        for family, values in liked.items()
        for value in dict.fromkeys(values)
    )

    def avoided(
        family: AttributeFamily, before: tuple[str, ...], now: Sequence[str]
    ) -> tuple[str, ...]:
        unliked = set(forget) | set(liked[family])
        return tuple(dict.fromkeys(v for v in (*before, *now) if v not in unliked))

    search = state.active_search
    if search is not None:
        # A value no longer liked stops leaning the search on screen as well.
        search = search.model_copy(
            update={
                "semantic_preferences": tuple(
                    p
                    for p in search.semantic_preferences
                    if (p.canonical_value or p.raw_value) not in dropped[p.family]
                )
            }
        )
    return state.model_copy(
        update={
            "active_search": search,
            "customer_preferences": _preferences(
                current,
                semantic_preferences=kept + added,
                room=room or current.room,
                avoid_colours=avoided(AttributeFamily.COLOR, current.avoid_colours, avoid_colours),
                avoid_styles=avoided(AttributeFamily.STYLE, current.avoid_styles, avoid_styles),
                avoid_materials=avoided(
                    AttributeFamily.MATERIAL, current.avoid_materials, avoid_materials
                ),
            ),
        }
    )


def remember_about_them(
    state: AgentStateV1,
    *,
    add: Sequence[ShopperNote] = (),
    forget: Sequence[int] = (),
    first_name: str | None = None,
    forget_first_name: bool = False,
) -> AgentStateV1:
    """Keep what they told us about their home and life. `forget` names notes
    by their place (1 = the oldest); a note said again is not doubled; the
    newest `MAX_NOTES` are kept. Their first name is kept as they gave it."""
    current = state.customer_preferences
    gone = {current.notes[n - 1].key() for n in forget if 1 <= n <= len(current.notes)}
    new = {note.key() for note in add}
    kept = [n for n in current.notes if n.key() not in gone and n.key() not in new]
    notes = tuple([*kept, *{n.key(): n for n in add}.values()][-MAX_NOTES:])
    name = None if forget_first_name else (first_name or current.first_name)
    return state.model_copy(
        update={"customer_preferences": _preferences(current, notes=notes, first_name=name)}
    )


def forget_shopper(state: AgentStateV1) -> AgentStateV1:
    """Forget what we know of them, at their word ("forget everything about
    me"): their taste and sizes, notes and name, the record of earlier chats,
    and what they passed on or were shown. Their cart and liked list are theirs
    to clear, and the room this chat is working on stays until they change it.
    The saved record starts over when the turn is saved (`memory_forgotten`),
    and every other chat of theirs forgets its own copy as it next loads
    (`forgets_seen`)."""
    wiped = _wiped(state)
    return wiped.model_copy(
        update={
            "memory_forgotten": state.memory_forgotten + 1,
            "forgets_seen": state.forgets_seen + 1,
        }
    )


def forgotten_elsewhere(state: AgentStateV1, forgets: int) -> AgentStateV1:
    """This chat's own copy of what they told us, forgotten because they asked
    another chat to forget everything. Not a new ask: the saved record is
    left as that chat left it."""
    return _wiped(state).model_copy(update={"forgets_seen": forgets})


def _wiped(state: AgentStateV1) -> AgentStateV1:
    return state.model_copy(
        update={
            "customer_preferences": CustomerPreferenceState(),
            "product_interaction": state.product_interaction.model_copy(
                update={"turned_down_product_ids": (), "seen_product_ids": ()}
            ),
            "from_before": None,
            "order_support": None,
            "signals": (),
            "streaks": Streaks(),
            "going_in_circles": (),
        }
    )


def remember_order(state: AgentStateV1, record: OrderSupportState) -> AgentStateV1:
    """The order the shopper just proved is theirs: the one this chat is about.
    A new order replaces the last, and a change waiting on the old one's code
    goes with it - its code was for that order."""
    return state.model_copy(update={"order_support": record})


def list_orders(state: AgentStateV1, listed: tuple[OrderSummary, ...]) -> AgentStateV1:
    """The orders the platform listed for this shopper, by number, so one can be
    looked up without a contact; the order in hand stays."""
    record = state.order_support or OrderSupportState()
    empty = 0 if listed else record.empty_searches + 1
    return remember_order(
        state, record.model_copy(update={"orders_listed": listed, "empty_searches": empty})
    )


def hold_order_change(state: AgentStateV1, pending: PendingOrderChange) -> AgentStateV1:
    """A change whose code is on its way: kept until the code comes back."""
    record = state.order_support
    if record is None or record.order is None:
        raise InvalidRequestError(reason="cannot hold an order change without an order on record")
    return remember_order(state, record.model_copy(update={"pending_change": pending}))


def file_order_action(state: AgentStateV1, action: OrderAction) -> AgentStateV1:
    """What the widget's order cards sent with this turn, kept on the session
    and shown to no model: the code for the change waiting on it, a new
    address, where the store should reply - or a card dismissed: a form's
    Cancel forgets only that form's value, the code card's drops the change
    waiting on its code. A contact the card found no orders for counts as a
    search that found nothing."""
    record = state.order_support or OrderSupportState()
    match action.kind:
        case "code" if record.pending_change is not None and action.code is not None:
            update: dict[str, object] = {"code_entered": action.code.strip()}
        case "address":
            update = {"address_on_file": action.address}
        case "reply_contact":
            update = {"reply_on_file": action.reply}
        case "cancel" if action.card == "address":
            update = {"address_on_file": None}
        case "cancel" if action.card == "reply_contact":
            update = {"reply_on_file": None}
        case "cancel":
            update = {"pending_change": None, "code_entered": None, "address_on_file": None}
        case "contact_not_found":
            # A search of theirs already found nothing: the next one, empty
            # too, brings "Try again" and "Contact the store".
            update = {"empty_searches": max(record.empty_searches, 1)}
        case _:
            return state
    return remember_order(state, record.model_copy(update=update))


def forget_entered_code(state: AgentStateV1) -> AgentStateV1:
    """The code the shopper entered was refused: they enter it again in the card."""
    record = state.order_support
    if record is None or record.code_entered is None:
        return state
    return remember_order(state, record.model_copy(update={"code_entered": None}))


def forget_reply_contact(state: AgentStateV1) -> AgentStateV1:
    """The request went to the store, or the store refused the contact: it is
    not kept beyond it (refused, the form is drawn again)."""
    record = state.order_support
    if record is None or record.reply_on_file is None:
        return state
    return remember_order(state, record.model_copy(update={"reply_on_file": None}))


def forget_address(state: AgentStateV1) -> AgentStateV1:
    """The store refused the new address: the form is drawn again for another."""
    record = state.order_support
    if record is None or record.address_on_file is None:
        return state
    return remember_order(state, record.model_copy(update={"address_on_file": None}))


def settle_order_change(
    state: AgentStateV1, *, made: OrderChange | None = None, asked_only: bool = False
) -> AgentStateV1:
    """The held change is over - `made`, or its code given up. Made, the order as
    read no longer holds (`stale`) and nothing may change until it is read
    again, so `can` is emptied; which change it was is kept, so it is never
    denied later. `asked_only`: the store was only asked for it, kept so it is
    never told as done."""
    record = state.order_support
    if record is None:
        return state
    update: dict[str, object] = {"pending_change": None, "code_entered": None}
    if made is not None:
        others_made = tuple(c for c in record.changes_made if c is not made)
        others_asked = tuple(c for c in record.asked_of_store if c is not made)
        update.update(
            stale=True,
            can={},
            address_on_file=None,
            changes_made=others_made if asked_only else (*others_made, made),
            asked_of_store=(*others_asked, made) if asked_only else others_asked,
        )
        if made is OrderChange.CHANGE_ADDRESS and record.address_on_file is not None:
            update["address_sent"] = AddressSent(
                text=address_line(record.address_on_file), made=not asked_only
            )
    return remember_order(state, record.model_copy(update=update))


def note_signal(state: AgentStateV1, signal: ChatSignal) -> AgentStateV1:
    """How they feel, noted in this chat - the newest kept. The same kind about
    the same product said again this chat is noted once."""
    if any(
        (s.kind, s.product_id, s.what, s.about)
        == (signal.kind, signal.product_id, signal.what, signal.about)
        for s in state.signals
    ):
        return state
    signals = (*state.signals, signal)[-MAX_CHAT_SIGNALS:]
    return state.model_copy(update={"signals": signals})


def set_goal(
    state: AgentStateV1,
    *,
    goal: int | None,
    kind: GoalKind | None = None,
    summary: str | None = None,
    seats: int | None = None,
    for_kind: str | None = None,
    count: int | None = None,
    room: str | None = None,
    status: GoalStatus | None = None,
) -> tuple[AgentStateV1, GoalState]:
    """Open a goal (no number), or revise or close the one numbered.

    The agent's to call; what it changes is only what it says. A new goal
    takes the next number; the oldest closed goals make room when the list is
    full - an open goal is never dropped to make room.
    """
    goals = list(state.goals)
    if goal is None:
        if kind is None or not summary:
            raise InvalidRequestError(reason="a new goal needs its kind and summary")
        number = max((g.goal for g in goals), default=0) + 1
        made = GoalState(
            goal=number,
            kind=kind,
            summary=summary,
            seats=seats,
            for_kind=for_kind,
            count=count,
            room=room,
        )
        goals.append(made)
        while len(goals) > MAX_GOALS:
            closed = next((g for g in goals if g.status is not GoalStatus.OPEN), None)
            if closed is None:
                raise InvalidRequestError(reason="too many open goals")
            goals.remove(closed)
    else:
        current = next((g for g in goals if g.goal == goal), None)
        if current is None:
            raise InvalidRequestError(reason="no such goal")
        changes: dict[str, object] = {}
        for name, value in (
            ("kind", kind),
            ("summary", summary),
            ("seats", seats),
            ("for_kind", for_kind),
            ("count", count),
            ("room", room),
            ("status", status),
        ):
            if value is not None:
                changes[name] = value
        made = GoalState.model_validate({**current.model_dump(), **changes})
        goals[goals.index(current)] = made
    return state.model_copy(update={"goals": tuple(goals)}), made


def add_to_goal(state: AgentStateV1, goal: int, product_ids: Sequence[int]) -> AgentStateV1:
    """Products chosen for a goal join it; an unknown or closed goal is refused."""
    current = next((g for g in state.goals if g.goal == goal), None)
    if current is None or current.status is not GoalStatus.OPEN:
        raise InvalidRequestError(reason="no open goal with that number")
    members = tuple(dict.fromkeys((*current.members, *product_ids)))[-MAX_GOAL_MEMBERS:]
    goals = tuple(
        g.model_copy(update={"members": members}) if g.goal == goal else g for g in state.goals
    )
    return state.model_copy(update={"goals": goals})


# ── per-domain transitions ──────────────────────────────────────────────────


def _customer(
    current: CustomerPreferenceState, update: CustomerPreferenceUpdate | None
) -> CustomerPreferenceState:
    if update is None:
        return current
    return _preferences(
        current,
        semantic_preferences=apply_items(current.semantic_preferences, update.semantic_preferences),
        room=update.room or current.room,
    )


def _preferences(current: CustomerPreferenceState, **changed: object) -> CustomerPreferenceState:
    """`current` with `changed`, built through the constructor so every
    invariant is checked again - and every field not named is carried, so a
    field added later is never dropped by a reducer that does not know it."""
    return CustomerPreferenceState.model_validate({**dict(current), **changed})


def _search(
    current: ActiveSearchState | None, update: ActiveSearchUpdate | None
) -> ActiveSearchState | None:
    if update is None:
        return current
    if current is None:
        if update.request is None:
            raise InvalidRequestError(reason="a first active search needs a request")
        return ActiveSearchState(
            request=update.request,
            semantics=update.semantics or ConstraintSemantics(),
            semantic_preferences=apply_items((), update.semantic_preferences),
            semantic_intent=_intent(None, update.semantic_intent),
            revision=NO_RESULTS_REVISION,
        )
    return ActiveSearchState(
        request=update.request if update.request is not None else current.request,
        semantics=(update.semantics if update.semantics is not None else current.semantics),
        semantic_preferences=apply_items(current.semantic_preferences, update.semantic_preferences),
        semantic_intent=_intent(current.semantic_intent, update.semantic_intent),
        # Carried, never taken from the update: criteria changing is not a
        # search executing.
        revision=current.revision,
    )


def _intent(
    current: str | None, update: SetSemanticIntent | ClearSemanticIntent | None
) -> str | None:
    if update is None:
        return current
    if isinstance(update, ClearSemanticIntent):
        return None
    return update.value


def _interaction(
    current: ProductInteractionState, update: ProductInteractionUpdate | None
) -> ProductInteractionState:
    if update is None:
        return current
    if update.clear_focus:
        focus: int | None = None
    elif update.focused_product_id is not None:
        focus = update.focused_product_id
    else:
        focus = current.focused_product_id
    selected = apply_items(current.selected_product_ids, update.selected_product_ids)
    added = update.selected_product_ids
    last_added = (
        added.items[-1]
        if isinstance(added, AddItems) and added.items
        else current.last_added_product_id
    )
    liked = apply_items(current.liked_product_ids, update.liked_product_ids)
    # Liking or adding a product they had turned down takes the "no" back.
    chosen = (set(selected) - set(current.selected_product_ids)) | (
        set(liked) - set(current.liked_product_ids)
    )
    return ProductInteractionState(
        presented_product_ids=current.presented_product_ids,
        presented_search_revision=current.presented_search_revision,
        earlier_lists=current.earlier_lists,
        focused_product_id=focus,
        selected_product_ids=selected,
        cart_quantities=cart_quantities(current.cart_quantities, update.cart_quantities, selected),
        pick_rooms=tuple(tag for tag in current.pick_rooms if tag.product_id in selected),
        liked_product_ids=liked,
        explored_product_ids=apply_items(current.explored_product_ids, update.explored_product_ids),
        turned_down_product_ids=tuple(
            p for p in current.turned_down_product_ids if p not in chosen
        ),
        seen_product_ids=current.seen_product_ids,
        last_added_product_id=last_added if last_added in selected else None,
        # Replaced wholesale, never merged: a comparison is one table, and two
        # sets of columns at once would restore the ambiguity it exists to
        # remove. `None` keeps the table already on screen.
        compared_product_ids=(
            current.compared_product_ids
            if update.compared_product_ids is None
            else update.compared_product_ids
        ),
        compared_search_revision=(
            current.compared_search_revision
            if update.compared_product_ids is None
            else current.presented_search_revision
        ),
    )


def cart_quantities(
    current: Sequence[CartQuantity],
    changes: Sequence[SetCartQuantity],
    selected: Sequence[int],
) -> tuple[CartQuantity, ...]:
    """The cart's quantities after these changes, for the products still in it.

    A change of one clears the line, since one is what a pick without a line
    already means; a product that left the cart takes its quantity with it, so
    adding it again starts from one.
    """
    quantities = {line.product_id: line.quantity for line in current}
    for change in changes:
        quantities[change.product_id] = change.quantity
    in_cart = set(selected)
    return tuple(
        CartQuantity(product_id=product_id, quantity=quantity)
        for product_id, quantity in quantities.items()
        if product_id in in_cart and quantity > 1
    )


def _room(
    current: RoomProjectState | None, update: RoomProjectUpdate | None
) -> RoomProjectState | None:
    if update is None:
        return current
    base = current or RoomProjectState()
    return RoomProjectState(
        room_type=None if update.clear_room_type else (update.room_type or base.room_type),
        geometry=(
            None
            if update.clear_geometry
            else update.geometry or base.geometry
            if _another_room(base, update)
            else _merged_geometry(base.geometry, update.geometry)
        ),
        budget=None if update.clear_budget else (update.budget or base.budget),
        # How many sit there belongs to the room it was given for, as its
        # purpose does: another room asks it again (docs/room-one-form-plan.md).
        regular_seating_count=(
            None
            if update.clear_regular_seating_count
            else update.regular_seating_count
            or (None if _another_room(base, update) else base.regular_seating_count)
        ),
        design_preferences=apply_items(base.design_preferences, update.design_preferences),
        layout=_merged_layout(base, update),
        next_sizes=() if _another_room(base, update) else base.next_sizes,
        placements=() if _another_room(base, update) else base.placements,
        palette=(
            update.palette
            if update.palette is not None
            else ()
            if _another_room(base, update)
            else base.palette
        ),
        palette_styles=(
            update.palette_styles
            if update.palette_styles is not None
            else ()
            if _another_room(base, update)
            else base.palette_styles
        ),
        purpose=(
            update.purpose
            if update.purpose is not None
            else None
            if _another_room(base, update)
            else base.purpose
        ),
        already_own=tuple(
            dict.fromkeys(
                (
                    *(() if _another_room(base, update) else base.already_own),
                    *(update.already_own or ()),
                )
            )
        )[-12:],
        layout_idea=(
            update.layout_idea
            if update.layout_idea is not None
            else None
            if _another_room(base, update)
            else base.layout_idea
        ),
        size_declined=(
            update.size_declined
            if update.size_declined is not None
            else False
            if _another_room(base, update)
            else base.size_declined
        ),
        seats_carried=(
            update.seats_carried
            if update.seats_carried is not None
            else base.seats_carried
            and update.regular_seating_count is None
            and not update.clear_regular_seating_count
        ),
        **_room_pieces(base, update),
        **_bundle(base, update.bundle_operations),
    )


def _merged_layout(base: RoomProjectState, update: RoomProjectUpdate) -> tuple[WallNote, ...]:
    """The walls they described, a wall said again replacing itself by name;
    another room starts with none."""
    kept = () if _another_room(base, update) else base.layout
    named = {w.wall.casefold(): w for w in update.walls}
    merged = [_wall(w, named.pop(w.wall.casefold(), None)) for w in kept]
    merged.extend(named.values())
    return tuple(merged[-MAX_WALL_NOTES:])


def _wall(kept: WallNote, said: WallNote | None) -> WallNote:
    """A wall said again keeps what it does not restate."""
    if said is None:
        return kept
    return WallNote(
        wall=said.wall,
        length_cm=said.length_cm if said.length_cm is not None else kept.length_cm,
        features=tuple(dict.fromkeys((*kept.features, *said.features))),
        note=said.note or kept.note,
    )


def _another_room(base: RoomProjectState, update: RoomProjectUpdate) -> bool:
    """A different room is being described: its measurements start again
    rather than joining the last room's walls and doors."""
    return bool(
        (base.room_kind and update.room_kind and update.room_kind != base.room_kind)
        or (
            base.room_type
            and update.room_type
            and update.room_type.casefold().strip() != base.room_type.casefold().strip()
        )
    )


MAX_KEPT_PER_ROLE = 4
"""Walls, and doorways, kept per room - the newest - so names that vary
from turn to turn cannot grow the list without end."""


def _named(label: str | None) -> str | None:
    return label.casefold().strip() if label is not None else None


def _merged_geometry(
    current: RoomGeometry | None, update: RoomGeometry | None
) -> RoomGeometry | None:
    """The room's measurements after this turn's: a new figure replaces the
    same measurement - the room's length, the wall with that name - and every
    other one is kept, so a door said after a wall does not lose the wall."""
    if update is None or current is None:
        return update or current
    # A wall is the same wall however its name is cased, as in the layout.
    replaced = {(m.role, _named(m.label)) for m in update.measurements}
    singular = {m.role for m in update.measurements if m.role not in REPEATABLE_ROLES}
    kept = tuple(
        m
        for m in current.measurements
        if (m.role, _named(m.label)) not in replaced and m.role not in singular
    )
    merged = (*kept, *update.measurements)
    newest = tuple(
        m
        for index, m in enumerate(merged)
        if m.role not in REPEATABLE_ROLES
        or sum(1 for later in merged[index + 1 :] if later.role is m.role) < MAX_KEPT_PER_ROLE
    )
    return RoomGeometry(measurements=newest)


def _room_pieces(base: RoomProjectState, update: RoomProjectUpdate) -> dict[str, object]:
    """The room's kind and its chosen pieces.

    A different kind starts over: the pieces chosen for a bedroom say nothing
    about a living room.
    """
    kind = update.room_kind or base.room_kind
    fresh = kind != base.room_kind
    return {
        "room_kind": kind,
        "pieces": (update.pieces if update.pieces is not None or fresh else base.pieces),
        "anchor_product_ids": (
            update.anchor_product_ids
            if update.anchor_product_ids is not None
            else (() if fresh else base.anchor_product_ids)
        ),
        # The room in their cart stays so until it is finished (CLAUDE.md 36).
        "in_cart": not fresh and base.in_cart,
        "picks_before_cart": () if fresh else base.picks_before_cart,
    }


def _bundle(base: RoomProjectState, operations: Sequence[BundleOperation]) -> dict[str, object]:
    """The room bundle after this turn's operations, and what that cost.

    Three fields move together or not at all, which is why they are produced
    here rather than assigned independently: the lines, the id the next line
    will take, and the revision that says the content changed.

    **The revision advances on content, not on effort.** Applying an operation
    that changes nothing - locking a line that is already locked, removing a
    line that is not there - leaves it where it was, so a caller cannot make
    the bundle look edited by asking for a no-op. A whole-room commit is one
    operation and therefore advances it exactly once, whatever it replaces.

    Ids are never reused. The counter only ever rises, so a reference to a
    removed line stays dangling rather than quietly resolving to a different
    product later.
    """
    items = list(base.bundle_items)
    needs = list(base.design_needs)
    next_id = base.next_bundle_line_id
    next_need_id = base.next_design_need_id

    for operation in operations:
        match operation:
            case RefineBundle():
                needs, items, next_id = _refined(needs, items, operation, next_id)
            case ReplaceDesignPlan():
                needs, items, next_need_id, next_id = _replanned(
                    items, operation, next_need_id, next_id
                )
            case ReplaceBundle():
                items, next_id = _replaced(items, operation, next_id)
            case AddBundleLine():
                created, next_id = _allocate((operation.line,), next_id)
                items = [*items, *created]
            case RemoveBundleLine():
                items = [item for item in items if item.line_id != operation.line_id]
            case _:
                items = [_edited(item, operation) for item in items]

    lines = tuple(items)
    changed = lines != base.bundle_items
    return {
        "design_needs": tuple(needs),
        "next_design_need_id": next_need_id,
        "bundle_items": lines,
        "next_bundle_line_id": next_id,
        "bundle_revision": base.bundle_revision + 1 if changed else base.bundle_revision,
    }


def _refined(
    needs: Sequence[RoomDesignNeedState],
    items: Sequence[BundleItemState],
    operation: RefineBundle,
    next_line_id: int,
) -> tuple[list[RoomDesignNeedState], list[BundleItemState], int]:
    """One room refined: the roles that changed, and the room chosen under them.

    The plan keeps its identity - same ids, same order, same allocator - because
    refining a room is not replanning one. A removed role is gone for good and
    its id is never reissued, so a reference to it fails closed.

    Refinements and the bundle land together. A staged rejection is true only of
    a room that was chosen while excluding it, and persisting one beside a
    bundle picked without it would make state claim a reason the selection never
    satisfied.
    """
    removed = set(operation.removed_need_ids)
    changes = {entry.need_id: entry for entry in operation.refinements}
    unknown = (removed | set(changes)) - {need.need_id for need in needs}
    if unknown:
        raise InvalidRequestError(reason="a refinement names a design need the plan does not have")

    kept_needs = [
        _refined_need(need, changes.get(need.need_id))
        for need in needs
        if need.need_id not in removed
    ]
    surviving = {need.need_id for need in kept_needs}

    by_id = {item.line_id: item for item in items}
    kept_lines: list[BundleItemState] = []
    for entry in operation.preserved:
        existing = by_id.get(entry.line_id)
        if existing is None:
            raise InvalidRequestError(reason="a preserved bundle line must already exist")
        if existing.status is not BundleItemStatus.LOCKED:
            raise InvalidRequestError(reason="only a locked bundle line may be preserved")
        if existing.need_id is not None and existing.need_id not in surviving:
            # Its role is gone, so the line goes with it: an explicit removal
            # supersedes an earlier instruction to keep the piece filling it.
            continue
        kept_lines.append(existing)

    created, next_line_id = _allocate(operation.added, next_line_id)
    for line in created:
        if line.need_id is not None and line.need_id not in surviving:
            raise InvalidRequestError(
                reason="a bundle line names a design need the plan does not have"
            )
    return kept_needs, [*kept_lines, *created], next_line_id


def _refined_need(
    need: RoomDesignNeedState, change: DesignNeedRefinement | None
) -> RoomDesignNeedState:
    """One role with what the refinement changed, rebuilt through its validators."""
    if change is None:
        return need
    update: dict[str, object] = {}
    if change.rejected_product_ids is not None:
        update["rejected_product_ids"] = change.rejected_product_ids
    if change.clear_semantic_intent:
        update["semantic_intent"] = None
    elif change.semantic_intent is not None:
        update["semantic_intent"] = change.semantic_intent
    if change.design is not None:
        update["design"] = change.design.model_dump()
    return RoomDesignNeedState.model_validate({**need.model_dump(), **update})


def _replanned(
    items: Sequence[BundleItemState],
    operation: ReplaceDesignPlan,
    next_need_id: int,
    next_line_id: int,
) -> tuple[list[RoomDesignNeedState], list[BundleItemState], int, int]:
    """A whole plan and the room chosen from it, committed together.

    The atomicity is the point. A plan and the bundle built from it are one
    proposal, so there is no ordering in which new needs could be observed
    beside a bundle chosen from different ones - the state moves once or not at
    all.

    Needs take fresh ids in the plan's own order. A line's `need_index` is a
    position in *that* list and is mapped here; a position outside it is an
    invariant violation rather than something to drop quietly, because a line
    filling a need nobody planned means the caller mapped the wrong plan.

    A preserved lock keeps its identity and **loses its need**: the role it
    belonged to no longer exists, and matching it onto one of the new roles
    would be a guess (M12E-4A 14).
    """
    needs = [
        RoomDesignNeedState(
            need_id=next_need_id + offset,
            commerce_category=spec.commerce_category,
            commerce_subcategory=spec.commerce_subcategory,
            priority=spec.priority,
            quantity=spec.quantity,
            seating_capacity=spec.seating_capacity,
            semantic_intent=spec.semantic_intent,
            design=spec.design,
            rejected_product_ids=spec.rejected_product_ids,
        )
        for offset, spec in enumerate(operation.needs)
    ]
    next_need_id += len(operation.needs)

    by_id = {item.line_id: item for item in items}
    kept: list[BundleItemState] = []
    for entry in operation.preserved:
        existing = by_id.get(entry.line_id)
        if existing is None:
            raise InvalidRequestError(reason="a preserved bundle line must already exist")
        if existing.status is not BundleItemStatus.LOCKED:
            raise InvalidRequestError(reason="only a locked bundle line may be preserved")
        position = dict(operation.locked_needs).get(entry.line_id)
        if position is not None and position >= len(needs):
            raise InvalidRequestError(
                reason="a locked line names a design need the plan does not have"
            )
        kept.append(
            existing.model_copy(
                update={"need_id": needs[position].need_id if position is not None else None}
            )
        )

    created: list[BundleItemState] = []
    for offset, spec in enumerate(operation.added):
        if spec.need_index is not None and spec.need_index >= len(needs):
            raise InvalidRequestError(
                reason="a bundle line names a design need the plan does not have"
            )
        created.append(
            BundleItemState(
                line_id=next_line_id + offset,
                product_id=spec.product_id,
                quantity=spec.quantity,
                acquisition=spec.acquisition,
                status=spec.status,
                need_id=(None if spec.need_index is None else needs[spec.need_index].need_id),
            )
        )
    return needs, [*kept, *created], next_need_id, next_line_id + len(operation.added)


def _replaced(
    items: Sequence[BundleItemState], operation: ReplaceBundle, next_id: int
) -> tuple[list[BundleItemState], int]:
    """The whole bundle, in one step: what survives, then what is new.

    A preserved line is **copied unchanged** - id, product, quantity,
    acquisition, status and need index all exactly as they already are. The
    reducer never builds one from the caller's description, because the caller
    performing a whole-room commit holds an optimiser result, and an optimiser
    has no state-line provenance: with duplicate SKUs and unit-by-unit lock
    allocation there is no honest way to say which of two identical locked
    lines its output came from. Copying removes the question.

    Only `LOCKED` lines may be preserved. A suggestion is by definition what a
    re-plan is allowed to reconsider, so asking to preserve one is a caller
    mistake rather than a quiet no-op.
    """
    by_id = {item.line_id: item for item in items}
    kept: list[BundleItemState] = []
    for entry in operation.preserved:
        existing = by_id.get(entry.line_id)
        if existing is None:
            raise InvalidRequestError(reason="a preserved bundle line must already exist")
        if existing.status is not BundleItemStatus.LOCKED:
            raise InvalidRequestError(reason="only a locked bundle line may be preserved")
        kept.append(existing)

    created, next_id = _allocate(operation.added, next_id)
    return [*kept, *created], next_id


def _allocate(specs: Sequence[BundleLineSpec], next_id: int) -> tuple[list[BundleItemState], int]:
    """Specs become lines, each taking the next id in turn."""
    created = [
        BundleItemState(
            line_id=next_id + offset,
            product_id=spec.product_id,
            quantity=spec.quantity,
            acquisition=spec.acquisition,
            status=spec.status,
            need_id=spec.need_id,
        )
        for offset, spec in enumerate(specs)
    ]
    return created, next_id + len(specs)


def _edited(item: BundleItemState, operation: BundleOperation) -> BundleItemState:
    """One line with one field changed, or the line untouched.

    Rebuilt through the real constructor rather than mutated, so every
    invariant is re-checked on every edit.
    """
    match operation:
        case SetBundleLineQuantity() if item.line_id == operation.line_id:
            return item.model_copy(update={"quantity": operation.quantity})
        case SetBundleLineAcquisition() if item.line_id == operation.line_id:
            return item.model_copy(update={"acquisition": operation.acquisition})
        case SetBundleLineStatus() if item.line_id == operation.line_id:
            return item.model_copy(update={"status": operation.status})
        case _:
            return item


def turn_down(state: AgentStateV1, product_id: int) -> AgentStateV1:
    """A product they turned down, newest last: later searches leave it out
    (CLAUDE.md 10.2). Turned down again, it moves to the end."""
    interaction = state.product_interaction
    kept = _newest(
        (*(p for p in interaction.turned_down_product_ids if p != product_id), product_id),
        MAX_TURNED_DOWN,
    )
    return state.model_copy(
        update={
            "product_interaction": interaction.model_copy(update={"turned_down_product_ids": kept})
        }
    )


def take_back(state: AgentStateV1, product_ids: Sequence[int]) -> AgentStateV1:
    """Products they turned down and now want to see again: searches may show
    them once more."""
    interaction = state.product_interaction
    kept = tuple(p for p in interaction.turned_down_product_ids if p not in set(product_ids))
    if kept == interaction.turned_down_product_ids:
        return state
    return state.model_copy(
        update={
            "product_interaction": interaction.model_copy(update={"turned_down_product_ids": kept})
        }
    )


def _newest(product_ids: Sequence[int], limit: int) -> tuple[int, ...]:
    """Each product once, at its newest place, the newest `limit` kept."""
    last = {product_id: n for n, product_id in enumerate(product_ids)}
    ordered = sorted(last, key=lambda product_id: last[product_id])
    return tuple(ordered[-limit:])


def note_kind_asked(
    state: AgentStateV1,
    category: str,
    subcategory: str | None,
    decided: ProductSearchRequest | None = None,
) -> AgentStateV1:
    """The kind Sara is asking about, and what of it is already decided,
    replacing the last one."""
    asked = KindAsked(commerce_category=category, commerce_subcategory=subcategory, decided=decided)
    if state.kind_asked == asked:
        return state
    return state.model_copy(update={"kind_asked": asked})


def room_key(words: str) -> str:
    """A room's words as tags compare them: lower case, single spaces, "_"
    read as a space ("living_room" is "living room")."""
    return " ".join(words.replace("_", " ").casefold().split())


def tag_pick_rooms(state: AgentStateV1, product_ids: Sequence[int], room: str) -> AgentStateV1:
    """These cart products are for this room - replacing any room they had,
    keeping the piece each was added beside. A product not in the cart is not
    tagged."""
    interaction = state.product_interaction
    wanted = {pid for pid in product_ids if pid in interaction.selected_product_ids}
    if not wanted:
        return state
    key = room_key(room)
    old = {tag.product_id: tag for tag in interaction.pick_rooms}
    kept = tuple(tag for tag in interaction.pick_rooms if tag.product_id not in wanted)
    added = tuple(
        PickRoom(
            product_id=pid,
            room=key,
            with_product=old[pid].with_product if pid in old else None,
        )
        for pid in interaction.selected_product_ids
        if pid in wanted
    )
    return _with_pick_rooms(state, kept + added)


def link_pick(state: AgentStateV1, product_id: int, with_product: int) -> AgentStateV1:
    """A product added beside another - from its suggestions - goes where it
    goes. Never linked to itself or to what left the cart; a room already
    known for it stays."""
    interaction = state.product_interaction
    cart = interaction.selected_product_ids
    if product_id == with_product or product_id not in cart or with_product not in cart:
        return state
    old = next((t for t in interaction.pick_rooms if t.product_id == product_id), None)
    if old is not None and old.room is not None:
        return state
    kept = tuple(t for t in interaction.pick_rooms if t.product_id != product_id)
    return _with_pick_rooms(
        state, (*kept, PickRoom(product_id=product_id, with_product=with_product))
    )


def _with_pick_rooms(state: AgentStateV1, tags: tuple[PickRoom, ...]) -> AgentStateV1:
    interaction = state.product_interaction
    return state.model_copy(
        update={"product_interaction": interaction.model_copy(update={"pick_rooms": tags})}
    )


def pick_group(state: AgentStateV1, product_id: int) -> int:
    """The piece a cart product was added beside, followed back to the first -
    the product itself when it stands alone."""
    links = {t.product_id: t.with_product for t in state.product_interaction.pick_rooms}
    seen = {product_id}
    current = product_id
    while (nxt := links.get(current)) is not None and nxt not in seen:
        seen.add(nxt)
        current = nxt
    return current


def room_of_pick(state: AgentStateV1, product_id: int) -> str | None:
    """Its own room, else the room of the piece it was added beside."""
    rooms = {t.product_id: t.room for t in state.product_interaction.pick_rooms}
    seen: set[int] = set()
    links = {t.product_id: t.with_product for t in state.product_interaction.pick_rooms}
    current: int | None = product_id
    while current is not None and current not in seen:
        seen.add(current)
        if rooms.get(current) is not None:
            return rooms[current]
        current = links.get(current)
    return None


def plan_cross_sell(state: AgentStateV1, plan: CrossSellPlan) -> AgentStateV1:
    """Nora's plan for what goes with a pick, replacing the last one."""
    if state.cross_sell_plan == plan:
        return state
    return state.model_copy(update={"cross_sell_plan": plan})


def remember_next_sizes(state: AgentStateV1, sizes: Sequence[NextSize]) -> AgentStateV1:
    """The designer's sizes for the room's next pieces, replacing her last
    ones kind by kind - so a later search at her size reads them, never a
    figure an agent made up."""
    if not sizes:
        return state
    room = state.room_project or RoomProjectState()
    named = {(n.commerce_category, n.commerce_subcategory): n for n in sizes}
    kept = [
        n for n in room.next_sizes if (n.commerce_category, n.commerce_subcategory) not in named
    ]
    merged = (*kept, *named.values())[-MAX_NEXT_SIZES:]
    return state.model_copy(update={"room_project": room.model_copy(update={"next_sizes": merged})})


def designer_size(
    room: RoomProjectState | None, category: str, subcategory: str | None
) -> NextSize | None:
    """The designer's saved size for this kind: its own type first, else one
    she gave for the whole family."""
    if room is None:
        return None
    exact = [
        n
        for n in room.next_sizes
        if n.commerce_subcategory == subcategory and n.commerce_category == category
    ]
    family = [
        n
        for n in room.next_sizes
        if n.commerce_subcategory is None and n.commerce_category == category
    ]
    found = exact or family
    return found[-1] if found else None


def keep_screen(staged: AgentStateV1, before: AgentStateV1) -> AgentStateV1:
    """The turn's work with the screen as it was before it: the list on
    screen, its earlier lists and the search behind it go back, so "the second
    one" still means the card the customer can see. Everything else the turn
    did - the cart, likes, goals, the room - stays."""
    shown = before.product_interaction
    interaction = staged.product_interaction.model_copy(
        update={
            "presented_product_ids": shown.presented_product_ids,
            "presented_search_revision": shown.presented_search_revision,
            "earlier_lists": shown.earlier_lists,
            "focused_product_id": shown.focused_product_id,
        }
    )
    return staged.model_copy(
        update={
            "product_interaction": interaction,
            "active_search": before.active_search,
            "room_swap": before.room_swap,
        }
    )


def remember_placements(state: AgentStateV1, placements: Sequence[Placement]) -> AgentStateV1:
    """Nora's placements for the room on record, replacing her last ones piece
    by piece. Never creates a room: a placement belongs to the room it is for."""
    room = state.room_project
    if room is None or not placements:
        return state
    named = {p.piece.casefold(): p for p in placements}
    kept = [p for p in room.placements if p.piece.casefold() not in named]
    merged = (*kept, *named.values())[-MAX_PLACEMENTS:]
    return state.model_copy(update={"room_project": room.model_copy(update={"placements": merged})})


def record_seen(state: AgentStateV1, product_id: int) -> AgentStateV1:
    """A product shown on its own card outside a list - a line of their order -
    counted as seen, so it can be kept in focus like any card."""
    interaction = state.product_interaction
    seen = _newest((*interaction.seen_product_ids, product_id), MAX_SEEN)
    return state.model_copy(
        update={"product_interaction": interaction.model_copy(update={"seen_product_ids": seen})}
    )


def record_render(state: AgentStateV1, record: RenderRecord | None) -> AgentStateV1:
    """The newest room picture, kept for every agent to follow up on
    (`AgentStateV1.last_render`); it replaces the one before, and its pieces
    count as seen. None - a picture that names no piece - leaves the state as
    it is."""
    if record is None:
        return state
    # Its pieces are listed under the picture: shown to them, so "the second
    # piece in that picture" can be opened and kept in focus like any card.
    interaction = state.product_interaction
    seen = _newest(
        (*interaction.seen_product_ids, *(piece.product_id for piece in record.pieces)), MAX_SEEN
    )
    return state.model_copy(
        update={
            "last_render": record,
            "product_interaction": interaction.model_copy(update={"seen_product_ids": seen}),
        }
    )


def record_product_form(state: AgentStateV1, record: ProductFormRecord) -> AgentStateV1:
    """The product form just shown, replacing the one before: what a tap on it
    may name (docs/product-form-plan.md)."""
    return state.model_copy(update={"product_form": record})


def record_fit_form(state: AgentStateV1, record: FitFormRecord) -> AgentStateV1:
    """The fit form just shown, replacing the one before: the product it checks
    and the rooms a tap on it may name (docs/fit-form-plan.md)."""
    return state.model_copy(update={"fit_form": record})


def record_room_form(state: AgentStateV1, record: RoomFormRecord) -> AgentStateV1:
    """The room form just shown, replacing the one before: its chips are what a
    tap on it may name (docs/room-form-plan.md)."""
    return state.model_copy(update={"room_form": record})
