"""The customer's screen after a turn, built from what the tools did.

Never from the reply's words. The replying agent names what to show - a list,
one product, a comparison, a room, a seating offer, the cart - among what this
turn's tools produced; when it names nothing, the last of them is shown. The
store's support channels are drawn from its contacts.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from app.agents.operations.rooms import open_room_options
from app.agents.payloads import (
    ComparisonShown,
    GridChip,
    KnowledgeShown,
    OptionsShown,
    OrderShown,
    PhotoPiecesShown,
    ProductFormShown,
    ProductShown,
    RenderShown,
    RoomFormShown,
    RoomShown,
    SearchShown,
    SeatingShown,
    SelectionShown,
    SupportShown,
)
from app.agents.work import ToolRecord, ToolStatus, TurnWork
from app.schemas.agent_state import AgentStateV1
from app.schemas.chat import ChatPresentation
from app.schemas.language import ReplyLanguage
from app.schemas.orders import ORDER_TOOLS, PROVE_IT_FIRST, WAYS_IN, ShopperIdentity
from app.schemas.product_action import CompanionAction
from app.schemas.reply_choice import ReplyChoice
from app.schemas.text_choice import TextReplyChoice
from app.services.agent_state import room_key
from app.services.card_labels import card_labels
from app.services.media_wording import ARABIC_ROOMS
from app.services.order_words import (
    code_card,
    more_in_stock_chips,
    order_action_chips,
    order_form,
)
from app.services.room_cart import room_in_cart
from app.services.seating_presentation import present_seating_solution
from app.services.support_channels import channels_for, order_access_for

ORDER_CHANGE_TOOLS = frozenset({"change_order", "confirm_order_change", "ask_store_about_order"})
"""The order tools that change an order or ask the store about it, not only read it."""

_REVIEWED_BEFORE_SHOWN = frozenset({"design_room"})
"""Tools whose result is checked by the agent before the customer sees it."""

_SHOWN_AS: dict[str, tuple[type, ...]] = {
    "list": (SearchShown, OptionsShown),
    "product": (ProductShown,),
    "comparison": (ComparisonShown,),
    "room": (RoomShown,),
    "seating": (SeatingShown,),
    "cart": (SelectionShown,),
    "liked": (SelectionShown,),
    "render": (RenderShown,),
    "order": (OrderShown,),
    "unchanged": (),
}

_CHANGES_AN_ORDER = frozenset({"change_order", "confirm_order_change", "ask_store_about_order"})
"""The calls that change an order or ask its store: after one, the order's
buttons follow `_change_just_made`."""

# The order form each refusal asks for.
FORM_FOR = {"address_needed": "address", "reply_contact_needed": "reply_contact"}


def _change_just_made(work: TurnWork) -> frozenset[str] | None:
    """What the turn's order buttons leave out: nothing when no change ran,
    the change itself when the last one ran was made. None - no buttons - when
    the last one was refused, waits on a code or a yes, or only asked the store."""
    last = next((r for r in reversed(work.records) if r.tool in _CHANGES_AN_ORDER), None)
    if last is None:
        return frozenset()
    change = last.facts.get("change")
    if (
        last.tool == "ask_store_about_order"
        or last.status is not ToolStatus.OK
        or last.facts.get("done") is not True
        or not isinstance(change, str)
    ):
        return None
    return frozenset({change})


def _more_in_stock(
    work: TurnWork, state: AgentStateV1, language: ReplyLanguage
) -> tuple[ReplyChoice, ...]:
    """When the turn's last change was refused as `not_enough_stock`: a button
    for each line the store has some more of; none otherwise."""
    last = next((r for r in reversed(work.records) if r.tool in _CHANGES_AN_ORDER), None)
    record = state.order_support
    if last is None or last.code != "not_enough_stock" or record is None or record.order is None:
        return ()
    lines = last.facts.get("not_enough_stock")
    if not isinstance(lines, list):
        return ()
    return tuple(
        ReplyChoice(label=label, value=value)
        for label, value in more_in_stock_chips(lines, record.order.number, language)
    )


def shows_a_screen(record: ToolRecord) -> bool:
    """Whether a tool call put something on the screen beside the reply -
    not a form, a support card or knowledge drawn under it."""
    return (
        record.status is ToolStatus.OK
        and record.payload is not None
        and not isinstance(
            record.payload, SupportShown | KnowledgeShown | RoomFormShown | ProductFormShown
        )
    )


def _chip_key(label: str) -> str:
    return " ".join(label.casefold().split())


def _kinds_offered(work: TurnWork) -> dict[str, CompanionAction]:
    """The kinds this turn's what_goes_with offered, by their words: a chip
    the reply words exactly as one ("Rugs") becomes that kind's button, so a
    tap opens its page beside the pick (CLAUDE.md 10.3, 17.3) instead of being
    read as typed words. Any other chip stays words."""
    offered: dict[str, CompanionAction] = {}
    for record in work.records:
        if record.tool != "what_goes_with" or record.status is not ToolStatus.OK:
            continue
        entries = record.facts.get("kinds")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            kind, family = entry.get("kind"), entry.get("family")
            if not isinstance(kind, str) or not isinstance(family, str):
                continue
            action = CompanionAction(category=family, subcategory=kind)
            for words in (entry.get("label"), entry.get("label_ar")):
                if isinstance(words, str) and words:
                    offered[_chip_key(words)] = action
    return offered


def presentation(
    work: TurnWork,
    state: AgentStateV1,
    choices: Sequence[TextReplyChoice],
    language: ReplyLanguage,
    show: str | None = None,
    shopper_identity: ShopperIdentity | None = None,
    asks: bool = False,
) -> ChatPresentation | None:
    """`choices` are the reply's chips as the customer receives them - only
    those that answer a question the reply asks. `show` is what the replying
    agent chose to put on screen, from what this turn's tools produced; the
    last thing a tool showed when it chose nothing this turn produced. `asks`:
    the reply asks the customer something, so no buttons answer anything else."""
    shown = [r.payload for r in work.records if r.status is ToolStatus.OK and r.payload is not None]
    screens = [r.payload for r in work.records if shows_a_screen(r)]
    # A room just designed is a draft until Nora has read it: it is drawn only
    # when she says so (show: "room"), never as the default.
    drafts = [
        r.payload
        for r in work.records
        if r.tool in _REVIEWED_BEFORE_SHOWN and r.status is ToolStatus.OK and r.payload is not None
    ]
    # A list the turn showed is the list "the second one" means from now on:
    # nothing shown before it may be chosen over it.
    last_list = max(
        (n for n, p in enumerate(screens) if isinstance(p, SearchShown | OptionsShown)), default=0
    )
    chosen = [
        p
        for p in screens[last_list:]
        if show is not None
        and isinstance(p, _SHOWN_AS[show])
        and (not isinstance(p, SelectionShown) or p.liked == (show == "liked"))
    ]
    candidates = chosen or [p for p in screens if not any(p is d for d in drafts)]
    # "unchanged": the agent judged this turn's results wrong to show - they
    # were drafts, and the screen stays as the customer last saw it.
    screen = candidates[-1] if candidates and show != "unchanged" else None
    # The store's contacts: asked for, or beside an order change the agent
    # could not make here.
    support = next(
        (
            p
            for p in reversed([*shown, *(r.beside for r in work.records if r.tool in ORDER_TOOLS)])
            if isinstance(p, SupportShown)
        ),
        None,
    )
    form = next((p for p in reversed(shown) if isinstance(p, RoomFormShown)), None)
    product_form = next((p for p in reversed(shown) if isinstance(p, ProductFormShown)), None)
    pieces = next(
        (
            r.beside
            for r in reversed(work.records)
            if r.status is ToolStatus.OK and isinstance(r.beside, PhotoPiecesShown)
        ),
        None,
    )
    fields: dict[str, object] = {}
    beside_grid: tuple[GridChip, ...] = ()
    match screen:
        case SearchShown(
            grounding=grounding,
            kind_cards=kind_cards,
            kind_names=kind_names,
            grid_chips=grid_chips,
            shown_first=shown_first,
        ) if grounding.products:
            beside_grid = grid_chips
            fields.update(
                products=grounding.products,
                product_source="search",
                kind_cards=kind_cards,
                kind_names={
                    kind: (arabic if language is ReplyLanguage.AR and arabic else english)
                    for kind, (english, arabic) in kind_names.items()
                },
                list_revision=state.product_interaction.presented_search_revision,
            )
            if shown_first is not None and shown_first < len(grounding.products):
                fields["shown_first"] = shown_first
            if shown_first is not None and not kind_cards:
                # A chat search: once every card shows, the two ways on.
                fields["different_options"] = True
                fields["similar_options"] = grounding.eligible_count > len(grounding.products)
        case OptionsShown(products=products, shown_first=shown_first) if products:
            piece = open_room_options(state)
            fields.update(
                products=products,
                product_source="search" if piece is None else "room_options",
                options_for_piece=piece,
                list_revision=state.product_interaction.presented_search_revision,
            )
            if shown_first is not None and shown_first < len(products):
                fields["shown_first"] = shown_first
        case SelectionShown(products=products, liked=liked):
            fields.update(products=products, product_source="liked" if liked else "selection")
        case ProductShown(product=product):
            fields.update(products=(product,), product_source="detail")
            if product.presented_ordinal is not None:
                # One of the cards on screen: its buttons act on that list.
                fields["list_revision"] = state.product_interaction.presented_search_revision
        case ComparisonShown(comparison=comparison):
            fields.update(comparison=comparison)
        case RoomShown(room=room):
            fields.update(room=room, room_in_cart=room_in_cart(state) is not None)
        case SeatingShown(solution=solution):
            fields.update(seating_bundles=present_seating_solution(solution))
        case RenderShown(render=render):
            fields.update(render=render)
        case OrderShown(order=order):
            fields.update(order=order)
        case _:
            pass
    if form is not None:
        # The room form is drawn beneath the reply, whatever else it shows.
        fields["room_form"] = form.form
    if product_form is not None:
        # Sara's product form, beneath her reply, whatever else it shows.
        fields["product_form"] = product_form.form
    if pieces is not None:
        fields["photo_pieces"] = pieces.photo
    if support is not None:
        offered = support.support
        fields["support"] = channels_for(offered.contacts, language, handover=offered.handover)
    # Nothing proved yet, or nothing on what was proved: the card to verify the
    # email or phone the order was placed with.
    asked = next(
        (
            r
            for r in reversed(work.records)
            if r.tool in ORDER_TOOLS
            and (
                (r.code == "identity_required" and shopper_identity == "anonymous")
                or (r.code == "no_orders_on_record" and "ways_in" in r.facts)
                or r.code == PROVE_IT_FIRST
            )
        ),
        None,
    )
    if asked is not None:
        # The platform asked who they are: the ways in its platform supports
        # are drawn by code, never by a model, and none where it supports none.
        # A shopper who has proved nothing yet is also offered the store's own
        # sign-in; one already signed in or phone-verified is never asked to
        # sign in again.
        ways = asked.facts.get("ways_in")
        platform_ways = [str(w) for w in ways] if isinstance(ways, list) else None
        # The store's sign-in only where its platform gives one the widget can
        # trust (`store_sign_in`; not Zid or Magento).
        combined = (
            ["sign_in", *(platform_ways if platform_ways is not None else WAYS_IN)]
            if shopper_identity == "anonymous" and asked.facts.get("store_sign_in") is not False
            else platform_ways
        )
        # Nothing found again, with the store's buttons beside: the card offers
        # "Try again" or "Contact the store" first.
        then_store = asked.facts.get("store_contacts_shown_beneath") is True and support is not None
        fields["order_access"] = order_access_for(language, combined, then_store=then_store)
    elif not any(r.tool in ORDER_CHANGE_TOOLS for r in work.records) and any(
        r.tool in ("look_up_order", "my_orders")
        and r.facts.get("status_and_tracking")
        and not r.facts.get("asked_before_they_proved_it")
        for r in work.records
    ):
        # An order shown without its status and parcels: the store shows them
        # only to shoppers signed in to it, and the platform says so only of a
        # guest - phone-verified too. Its sign-in alone is offered: a code by
        # email or phone would not show them. Only on a turn that just reads
        # the order: one changing it, or going on with a change asked before
        # they proved it, is about the change, never about where it is.
        # A store no one signs in to (Odoo) shows them to a shopper who proves
        # the order by its email or phone instead: those are offered.
        shown_to = state.order_support
        if shown_to is not None and not shown_to.store_sign_in:
            fields["order_access"] = order_access_for(language, list(shown_to.ways_in))
        else:
            fields["order_access"] = order_access_for(language, ["sign_in"])
    record = state.order_support
    if (
        record is not None
        and record.pending_change is not None
        and record.code_entered is None
        and not record.pending_change.expired(datetime.now(UTC))
    ):
        # A change waits on the code emailed for it: the card stays until it
        # comes, or until the code can no longer be used.
        fields["order_code"] = code_card(record.pending_change, language)
    # A form when one is needed, or again when the store refused what was entered.
    needs = next(
        (
            FORM_FOR.get(r.code or "") or r.facts.get("enter_again")
            for r in reversed(work.records)
            if r.tool in ORDER_TOOLS
            and (r.code in FORM_FOR or r.facts.get("enter_again") in FORM_FOR.values())
        ),
        None,
    )
    if isinstance(needs, str):
        fields["order_form"] = order_form(
            needs,
            language,
            asked=record.address_fields if record is not None else (),
            # Where it goes now, for the form to start from - unless changed since it was read.
            now=record.address_now if record is not None and not record.stale else None,
        )
    if fields.get("support") is not None:
        # The store's channels are drawn as buttons: a chip the reply wrote
        # ("WhatsApp", "Email") would only repeat one of them.
        choices = ()
    kinds = _kinds_offered(work)
    if fields.get("kind_cards"):
        # Beside a grid of kinds code draws the chips (CLAUDE.md 10.3): the
        # cards are the kinds, so a chip the reply wrote would only repeat one.
        fields["choices"] = _grid_choices(beside_grid, language)
        built = ChatPresentation.model_validate(fields)
        return None if built.is_empty() else built
    more = _more_in_stock(work, state, language)
    if more and not fields.keys() & {"order_form", "order_code"}:
        # Too few left for the quantity asked: a button to add what the store
        # still has, answering the reply's own offer (in place of its chips).
        fields["choices"] = more
        return ChatPresentation.model_validate(fields)
    made = _change_just_made(work)
    if (
        isinstance(screen, OrderShown)
        and not (choices or asks)
        and not fields.keys() & {"order_form", "order_code"}
        and made is not None
    ):
        # An order just shown: what may be done with it, from the platform's
        # own answer, never from the reply's words. After a change made this
        # turn, the others it still allows, so the shopper need not ask again.
        fields["choices"] = tuple(
            ReplyChoice(label=label, value=value)
            for label, value in order_action_chips(screen.order, language, leave_out=made)
        )
        return ChatPresentation.model_validate(fields)
    fields["choices"] = tuple(
        ReplyChoice(label=c.label, value=c.value, product_action=kinds.get(_chip_key(c.label)))
        for c in choices
    )
    built = ChatPresentation.model_validate(fields)
    return None if built.is_empty() else built


def _grid_choices(chips: Sequence[GridChip], language: ReplyLanguage) -> tuple[ReplyChoice, ...]:
    labels = card_labels(language)
    choices = []
    for chip in chips:
        if chip.offers == "another_of_its_kind":
            label, said = labels.another_kind, labels.say_another_kind
        elif chip.offers == "a_room":
            label, said = labels.design_a_room, labels.say_design_a_room
        elif chip.offers == "visualize":
            if chip.room is not None:
                label, said = labels.visualize_named_room, labels.say_visualize_named_room
            else:
                label, said = labels.visualize_cart, labels.say_visualize_cart
        elif chip.room is not None:
            label, said = labels.design_named_room, labels.say_design_named_room
        else:
            label, said = labels.design_room_around, labels.say_design_room_around
        name = chip.name_ar if language is ReplyLanguage.AR and chip.name_ar else chip.name
        room = _room_words(chip.room, language)
        choices.append(
            ReplyChoice(
                label=label.replace("{name}", name).replace("{room}", room),
                value=said.replace("{name}", name).replace("{room}", room),
            )
        )
    return tuple(choices)


def _room_words(room: str | None, language: ReplyLanguage) -> str:
    """A room as a chip names it, in the reply's language: "bedroom" is
    "غرفة النوم" in Arabic. A room with no Arabic name stays in its words."""
    if not room:
        return ""
    if language is ReplyLanguage.AR:
        kind = room_key(room).replace(" ", "_")
        arabic = next((words for key, words in ARABIC_ROOMS.items() if key == kind), None)
        if arabic:
            return arabic
    return room
