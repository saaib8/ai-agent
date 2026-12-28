"""A button the customer tapped, as a typed event the team reads.

A tap is not turned into words someone wrote for it, and it belongs to no
agent and no tool in advance: the supervisor reads it, with who offered the
button, and sends it to whoever should handle it; that agent decides what to
do, with the same tools and checks a typed message gets. A button that runs one
tool with one owner (`Tap.runs`) starts with that owner instead.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from app.schemas.agent_state import AgentStateV1
from app.schemas.bundle_action import BundleActionRequest
from app.schemas.card_comparison import CardRef
from app.schemas.chat import ChatRequest
from app.schemas.product_action import ProductActionRequest
from app.schemas.room_form import RoomFormAction
from app.schemas.search_action import SearchActionRequest
from app.services.product_form import read_product_form

DIFFERENT_OPTIONS = "show_different_options"
"""The button "Show different options" sends (`TapEvent.button`)."""


class TapEvent(BaseModel):
    """What was tapped, by the places the customer sees - never an id."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    button: str
    room_piece: int | None = None
    option: int | None = None
    card: int | None = None
    cards: tuple[int, ...] | None = None
    pick: int | None = None
    picks: tuple[int, ...] | None = None
    liked: int | None = None
    requirement: str | None = None
    seating_option: int | None = None
    kind: str | None = None
    answers: dict[str, str | list[str]] | None = None
    view: str | None = None
    in_their_photo: bool | None = None

    def described(self) -> str:
        return json.dumps(self.model_dump(mode="json", exclude_none=True), ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Tap:
    event: TapEvent
    cards: tuple[CardRef, ...] = ()
    """The cards the button named, with the list each was on."""
    runs: str | None = None
    """The tool this button runs, when it is a fixed command rather than an
    answer to read: the turn then starts with that tool's owner, when the
    allowlist gives it exactly one (CLAUDE.md 17.3)."""

    @property
    def said(self) -> str:
        """What the customer did, for the agents."""
        return f"[tapped a button] {self.event.described()}"

    @property
    def recorded(self) -> str:
        """The tap in history when the client sent no words for it: which
        button, with no figure a later reply could pass off as theirs."""
        return f"[tapped: {self.event.button.replace('_', ' ')}]"


def tap_of(request: ChatRequest, state: AgentStateV1 | None = None) -> Tap | None:
    """The tap this request carries, or None for a typed message. The
    session's state reads a product form's answers back against what it
    offered."""
    if request.bundle_action is not None:
        action = request.bundle_action
        if action.kind == "visualize":
            # A fixed command: straight to the one agent who draws.
            return Tap(
                TapEvent(
                    button="visualize_room",
                    view=action.view.value,
                    in_their_photo=action.in_their_photo or None,
                ),
                runs="visualize_room",
            )
        return Tap(_bundle(action))
    if request.search_action is not None:
        event = _search(request.search_action)
        # Show different options is a fixed command: Sara's what_could_change.
        runs = "what_could_change" if event.button == DIFFERENT_OPTIONS else None
        return Tap(event, runs=runs)
    if request.product_action is not None:
        return _product(request.product_action)
    if request.support_action is not None:
        return Tap(TapEvent(button="contact_store"))
    if request.order_action is not None:
        # An order card's answer: its value is already on the session
        # (ChatRuntime.load_session) and named to no model - only that it came.
        kind = request.order_action.kind
        if kind == "cancel":
            # Its button reads only "Cancel": named for what it closes, so it is
            # never read as cancelling the order.
            card = request.order_action.card or "code"
            return Tap(TapEvent(button=f"closed_the_{card}_card_without_using_it"))
        runs = {
            "code": "confirm_order_change",
            "address": "change_order",
            "reply_contact": "ask_store_about_order",
        }.get(kind)
        return Tap(TapEvent(button=f"order_{kind}"), runs=runs)
    if request.room_form_action is not None:
        # The room form's answers, straight to Nora: the budget and size are
        # already saved where they could be read (ChatRuntime.load_session).
        return Tap(
            TapEvent(button="room_form_answers", answers=_form_answers(request.room_form_action)),
            runs="ask_room_form",
        )
    if request.product_form_action is not None:
        # Sara's form, straight to her: she searches with what they chose.
        record = state.product_form if state is not None else None
        answers = (
            read_product_form(record, request.product_form_action) if record is not None else None
        )
        return Tap(
            TapEvent(
                button="product_form_answers",
                answers=answers
                if answers is not None
                else {"form": "an older form; read what they say or ask again"},
            ),
            runs="ask_product_form",
        )
    return None


def _form_answers(action: RoomFormAction) -> dict[str, str | list[str]]:
    """The answers as the shopper gave them: the keys tapped - an amount, a
    size, approved colours and styles - and their own words."""
    said: dict[str, str | list[str]] = {}
    for name, value in (
        ("budget", action.budget),
        ("budget_words", action.budget_text),
        ("size", action.size),
        ("look_words", action.look_text),
    ):
        if value:
            said[name] = value
    if action.length_m is not None and action.width_m is not None:
        said["size"] = f"{action.length_m} x {action.width_m} m"
    if action.colours:
        said["colours"] = list(action.colours)
    if action.styles:
        said["styles"] = list(action.styles)
    if "budget" not in said and "budget_words" not in said:
        said["budget"] = "not given"
    return said


def _bundle(action: BundleActionRequest) -> TapEvent:
    match action.kind:
        case "list_alternatives":
            return TapEvent(button="room_piece_options", room_piece=action.bundle_ordinal)
        case "swap":
            return TapEvent(
                button="swap_room_piece",
                room_piece=action.bundle_ordinal,
                option=action.alternative_ordinal,
            )
        case "remove":
            return TapEvent(button="remove_room_piece", room_piece=action.bundle_ordinal)
        case "swap_confirm":
            return TapEvent(button="accept_over_budget_offer")
        case "swap_decline" | "swap_keep_original" | "swap_dismiss":
            return TapEvent(button="decline_over_budget_offer")
        case "swap_alternatives":
            return TapEvent(button="cheaper_options_within_budget")
        case "add_piece":
            return TapEvent(button="add_piece_to_room", kind=action.piece)
        case "finishing_touches":
            return TapEvent(button="finishing_touches")
        case "add_to_room":
            return TapEvent(button="add_card_to_room", card=action.ordinal)
        case "room_done":
            return TapEvent(button="done_with_room")
        case "add_to_cart":
            return TapEvent(button="add_room_to_cart")
        case "visualize":
            return TapEvent(button="visualize_room", view=action.view.value)
    raise AssertionError(f"unhandled room action {action.kind}")


def _search(action: SearchActionRequest) -> TapEvent:
    match action.kind:
        case "more_options":
            return TapEvent(button="more_results")
        case "different_options":
            return TapEvent(button=DIFFERENT_OPTIONS)
        case "exclude":
            return TapEvent(button="not_this_card", card=action.ordinal)
        case "drop":
            return TapEvent(button="drop_requirement", requirement=str(action.facet))
        case "combination":
            if action.op == "choose" and action.position:
                return TapEvent(button="choose_seating_option", seating_option=action.position)
            if action.op == "dismiss" and action.position:
                return TapEvent(button="not_this_seating_option", seating_option=action.position)
            return TapEvent(button="more_seating_options")
        case "brief" | "taste":
            answers = _answers(action)
            if not answers:
                return TapEvent(button="skip_questions")
            return TapEvent(button="answers", answers=answers)
    raise AssertionError(f"unhandled search action {action.kind}")


def _answers(action: SearchActionRequest) -> dict[str, str | list[str]]:
    said: dict[str, str | list[str]] = {
        name: str(v)
        for name in ("piece", "room", "people", "budget", "space", "feel", "answer")
        if (v := getattr(action, name, None))
    }
    for name in ("colours", "styles", "feels"):
        if values := getattr(action, name, ()):
            said[name] = [str(v) for v in values]
    return said


def _product(action: ProductActionRequest) -> Tap:
    match action.kind:
        case "goes_with":
            return Tap(TapEvent(button="what_goes_with_pick", pick=action.pick))
        case "compare":
            return Tap(TapEvent(button="compare_picks", picks=tuple(action.picks)))
        case "compare_cards":
            return Tap(
                TapEvent(button="compare_cards", cards=tuple(c.ordinal for c in action.cards)),
                tuple(action.cards),
            )
        case "companion":
            return Tap(
                TapEvent(button="show_what_goes_with_it", kind=action.subcategory),
                runs="what_goes_with",
            )
        case "more_like_this":
            if action.liked is not None:
                return Tap(TapEvent(button="more_like_this", liked=action.liked))
            if action.card is None:
                return Tap(TapEvent(button="more_like_this"))
            return Tap(TapEvent(button="more_like_this", card=action.card.ordinal), (action.card,))
        case "add_to_cart":
            if action.card is None:
                return Tap(TapEvent(button="add_to_cart"))
            return Tap(
                TapEvent(button="add_card_to_cart", card=action.card.ordinal), (action.card,)
            )
        case "added_to_cart":
            return Tap(TapEvent(button="added_to_cart", pick=action.pick))
        case "visualize":
            return Tap(TapEvent(button="visualize_card", card=action.card.ordinal), (action.card,))
    raise AssertionError(f"unhandled product action {action.kind}")
