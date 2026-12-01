"""How a chat is going, counted from what the shopper did (docs/same-store-memory-plan.md,
Part C).

Some feelings show in actions, not words: product after product turned down,
list after list with nothing liked or added, the same products compared again.
Code counts them as each turn is saved - nothing a model judges - and when a
count passes its limit (`session.signals`), every agent is told the chat is
going in circles and the moment is kept as a signal like any other. Anything
liked or added starts the counts again.
"""

from __future__ import annotations

from datetime import datetime

from app.core.config import SignalSettings
from app.schemas.agent_state import MAX_CHAT_SIGNALS, AgentStateV1, ChatSignal, Streaks

GOING_IN_CIRCLES_REASONS = ("turned_down_in_a_row", "searches_without_a_pick", "compared_again")


def counted(
    before: AgentStateV1,
    after: AgentStateV1,
    limits: SignalSettings | None,
    now: datetime,
) -> AgentStateV1:
    """`after` with what this turn did counted. Without `limits` - a tap with
    no session settings at hand - counts still move, and only a pick can
    change whether the chat is going in circles."""
    was, now_ = before.product_interaction, after.product_interaction
    picked = bool(
        set(now_.selected_product_ids) - set(was.selected_product_ids)
        or set(now_.liked_product_ids) - set(was.liked_product_ids)
        # A change to the room being designed - a piece swapped, added or
        # set - is progress too, never going in circles.
        or _room_revision(after) != _room_revision(before)
    )
    turned_down = len(set(now_.turned_down_product_ids) - set(was.turned_down_product_ids))
    search = after.active_search
    # Only a list they searched for: a room piece's options, a grid of what
    # goes with a pick and its pages are work in progress, never a search
    # that found nothing they wanted.
    theirs = (
        search is not None
        and not search.one_per_kind
        and not search.ordered_by_pick
        and after.room_swap is None
    )
    searched = (
        theirs
        and bool(now_.presented_product_ids)
        and (
            now_.presented_search_revision != was.presented_search_revision
            or now_.presented_product_ids != was.presented_product_ids
        )
    )
    streaks = after.streaks
    if picked:
        streaks = Streaks()
    else:
        streaks = streaks.model_copy(
            update={
                "turned_down_in_a_row": streaks.turned_down_in_a_row + turned_down,
                "searches_without_a_pick": streaks.searches_without_a_pick + int(searched),
            }
        )
    if limits is None:
        reasons = () if picked else after.going_in_circles
    else:
        reasons = tuple(
            reason
            for reason in GOING_IN_CIRCLES_REASONS
            if getattr(streaks, reason) >= getattr(limits, reason)
        )
    new = [r for r in reasons if r not in before.going_in_circles]
    signals = after.signals
    if new:
        signals = (
            *signals,
            *(ChatSignal(kind="going_in_circles", source="counted", about=r, at=now) for r in new),
        )[-MAX_CHAT_SIGNALS:]
    if (streaks, reasons, signals) == (after.streaks, after.going_in_circles, after.signals):
        return after
    return after.model_copy(
        update={"streaks": streaks, "going_in_circles": reasons, "signals": signals}
    )


def compared(
    state: AgentStateV1,
    before: frozenset[int],
    ids: tuple[int, ...],
    *,
    already_this_turn: bool = False,
) -> AgentStateV1:
    """`state` with a comparison counted: the same products as the last one
    compared again adds one - at most once a turn, so a comparison shown
    twice while answering one message is not torn - and another set starts
    the count over."""
    if already_this_turn:
        return state
    again = bool(ids) and before == frozenset(ids)
    count = state.streaks.compared_again + 1 if again else 0
    if count == state.streaks.compared_again:
        return state
    return state.model_copy(
        update={"streaks": state.streaks.model_copy(update={"compared_again": count})}
    )


def _room_revision(state: AgentStateV1) -> int:
    return state.room_project.bundle_revision if state.room_project is not None else 0
