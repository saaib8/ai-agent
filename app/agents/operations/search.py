"""Running a product search for an agent, and committing what it showed.

One path for every search an agent starts - a new one, the next page, one
card left out, more like a card - so each commits the same way: the criteria
through the reducer, then the results it really showed, atomically with the
revision they belong to. A search that cannot run leaves the state as it was.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.core.exceptions import IntegrationUnavailableError, LLMResponseInvalidError
from app.core.logging import get_logger
from app.schemas.agent_state import ActiveSearchState, AgentStateV1
from app.schemas.agent_updates import (
    ActiveSearchUpdate,
    AgentStateUpdate,
    ClearSemanticIntent,
    ReplaceItems,
    SetSemanticIntent,
)
from app.schemas.composition import ComposedSearch
from app.schemas.discovery import MAX_EXCLUDED_PRODUCT_IDS
from app.schemas.grounding import SearchExecutionGrounding
from app.schemas.query import RankingLean, ResolvedSearch
from app.schemas.retailer import RetailerContext
from app.services.agent_state import apply_update, commit_search_results, remember_measurements
from app.services.refinement_composer import SearchRefinementComposer
from app.services.search_pipeline import ProductSearchPipeline
from app.services.shopper_memory import log_shopper_event
from app.taxonomy.seating import SeatingSemantics

logger = get_logger(__name__)

NO_RESULTS_REVISION = 0

_UNAVAILABLE = (IntegrationUnavailableError, LLMResponseInvalidError)


@dataclass(frozen=True, slots=True)
class SearchRun:
    state: AgentStateV1
    grounding: SearchExecutionGrounding | None
    """None when the search could not run now."""
    continued: bool = False
    """A search stated again exactly as the one on screen: its next page, so
    "show me more" never brings back what was just shown."""
    earlier_budget_applied: bool = False
    """The budget they gave for this kind before was brought back, since this
    search named none - said in the reply, never a silent limit."""
    shown_first: int | None = None
    """How many of its cards the screen shows first, Show more revealing as
    many more each tap - only on a product search in the chat."""


class SearchRunner:
    def __init__(
        self,
        pipeline: ProductSearchPipeline,
        composer: SearchRefinementComposer,
        seating: SeatingSemantics | None,
        *,
        in_threes: tuple[int, int] | None = None,
    ) -> None:
        """`in_threes` is how many a product search in the chat finds and how
        many of them it shows first (`customer_agent.search_fetch`,
        `search_shown_first`); None, and it finds as many as every list."""
        self._pipeline = pipeline
        self._composer = composer
        self._seating = seating
        self._in_threes = in_threes

    @property
    def in_threes(self) -> tuple[int, int] | None:
        """How many a list shown a few at a time finds, and how many of them
        show first - None when every list shows all it finds."""
        return self._in_threes

    @property
    def shown_first(self) -> int | None:
        """How many cards a product search in the chat shows first, None when
        every list shows all it finds."""
        return self._in_threes[1] if self._in_threes else None

    @property
    def composer(self) -> SearchRefinementComposer:
        """How a search is recorded as the one on screen - shared with the
        finder, whose matches become that search too."""
        return self._composer

    async def new(
        self,
        resolved: ResolvedSearch,
        state: AgentStateV1,
        context: RetailerContext,
        *,
        alongside: bool,
        earlier_sizes: bool = True,
        earlier_budget: bool = True,
        save_budget: bool = True,
        in_threes: bool = False,
        asked: bool = True,
        with_taste: bool = True,
    ) -> SearchRun:
        """A search the agent stated whole, seeded with the taste on record.

        `alongside` also shows the types reviewed to stand beside the asked
        one - sofa sets and sectionals beside sofas - when no size is asked,
        which those listings cannot answer. `earlier_sizes` brings back the
        sizes they gave for this type before, when this search states none
        (CLAUDE.md 13.5); false when they said any size is fine. `asked` is
        false for a search that is ours, not theirs - what goes with a pick -
        which neither brings back nor saves anyone's sizes. `earlier_budget`
        does the same for the budget they gave for this type: a budget for a
        sofa comes back on sofas, never on a rug. `save_budget` false keeps the
        type's budget as it was - a search whose limit is not the shopper's
        (Nora's or Salman's, often the room's budget left).
        """
        room = state.room_project
        subcategory = resolved.request.commerce_subcategory
        saved = next(
            (
                m
                for m in state.customer_preferences.measurements_by_type
                if m.commerce_subcategory == subcategory
            ),
            None,
        )
        budget_back = (
            earlier_budget
            and asked
            and saved is not None
            and saved.price is not None
            and resolved.request.price is None
        )
        if budget_back and saved is not None:
            resolved = resolved.model_copy(
                update={
                    "request": resolved.request.model_copy(update={"price": saved.price}),
                    "semantics": resolved.semantics.model_copy(
                        update={
                            "price_min": saved.price_min_strength,
                            "price_max": saved.price_max_strength,
                        }
                    ),
                }
            )
        composed = self._composer.seed_new_task(
            resolved,
            room_preferences=room.design_preferences if room else (),
            customer_defaults=state.customer_preferences.semantic_preferences if with_taste else (),
            saved_measurements=saved if earlier_sizes and asked else None,
            revision=state.active_search.revision if state.active_search else NO_RESULTS_REVISION,
        )
        if not with_taste:
            composed = composed.model_copy(
                update={"candidate": composed.candidate.model_copy(update={"without_taste": True})}
            )
        if alongside:
            composed = self._with_family(composed)
        if resolved.customer_words:
            # The customer's own words travel with this search and its pages.
            words = {"customer_words": resolved.customer_words}
            composed = composed.model_copy(
                update={
                    "resolved": composed.resolved.model_copy(update=words),
                    "candidate": composed.candidate.model_copy(update=words),
                }
            )
        composed = _with_avoids(composed, state)
        active = state.active_search
        if (
            active is not None
            and not active.one_per_kind
            and _same_search(composed.candidate, active)
        ):
            # The same search stated again is its next page, never its first
            # page again: only a change of criteria starts a fresh set (13.5).
            again = await self.again_excluding(
                state.product_interaction.presented_product_ids, state, context, in_threes=in_threes
            )
            if again is not None:
                return SearchRun(
                    state=again.state,
                    grounding=again.grounding,
                    continued=True,
                    earlier_budget_applied=budget_back,
                )
        run = await self.run(
            composed,
            state,
            context,
            save_sizes=asked,
            save_budget=save_budget,
            in_threes=in_threes,
        )
        return replace(run, earlier_budget_applied=budget_back) if budget_back else run

    async def again_excluding(
        self,
        excluded: tuple[int, ...],
        state: AgentStateV1,
        context: RetailerContext,
        *,
        in_threes: bool = False,
    ) -> SearchRun | None:
        """The search on screen again, leaving more products out - the next
        page, or one card turned down. None with no search on screen. A page
        of a product search in the chat is shown a few at a time like its
        first, and so is one `in_threes` asks for."""
        active = state.active_search
        if active is None or active.one_per_kind:
            # A grid of one per kind is no search to page.
            return None
        merged = tuple(dict.fromkeys((*active.request.exclude_product_ids, *excluded)))
        request = active.request.model_copy(
            update={"exclude_product_ids": merged[-MAX_EXCLUDED_PRODUCT_IDS:]}
        )
        composed = ComposedSearch(
            candidate=active.model_copy(update={"request": request}),
            resolved=ResolvedSearch(
                request=request,
                semantics=active.semantics,
                semantic_preferences=active.semantic_preferences,
                seat_preference=active.seat_preference,
                lean=active.lean,
                semantic_text=active.semantic_intent,
                customer_words=active.customer_words,
            ),
        )
        if not active.from_product:
            # Every page of a sofa search shows sets and sectionals beside the
            # sofas, as its first did; "more like this" keeps to its card's type.
            composed = self._with_family(composed)
        return await self.run(
            _with_avoids(composed, state),
            state,
            context,
            in_threes=in_threes or active.in_threes,
        )

    async def run(
        self,
        composed: ComposedSearch,
        state: AgentStateV1,
        context: RetailerContext,
        *,
        save_sizes: bool = False,
        save_budget: bool = True,
        in_threes: bool = False,
    ) -> SearchRun:
        threes = self._in_threes if in_threes else None
        try:
            execution = await self._pipeline.execute(
                _leaving_out_turned_down(composed.resolved, state),
                context,
                dropped_constraints=composed.dropped_constraints,
                earlier_sizes_applied=composed.earlier_sizes_applied,
                closest_sizes=True,
                show_up_to=threes[0] if threes else None,
            )
        except _UNAVAILABLE:
            logger.warning("agent_search_unavailable", store_id=context.store_id)
            return SearchRun(state=state, grounding=None)
        log_shopper_event("seen", context, execution.presented_product_ids)
        candidate = composed.candidate
        promoted = apply_update(
            state,
            AgentStateUpdate(
                active_search=ActiveSearchUpdate(
                    request=candidate.request,
                    semantics=candidate.semantics,
                    semantic_preferences=ReplaceItems(items=candidate.semantic_preferences),
                    semantic_intent=(
                        ClearSemanticIntent()
                        if candidate.semantic_intent is None
                        else SetSemanticIntent(value=candidate.semantic_intent)
                    ),
                )
            ),
        )
        committed = _with_orderings(
            commit_search_results(promoted, execution.presented_product_ids),
            candidate,
            in_threes=threes is not None,
        )
        return SearchRun(
            state=(
                remember_measurements(committed, save_budget=save_budget)
                if save_sizes
                else committed
            ),
            grounding=execution.grounding,
            shown_first=threes[1] if threes else None,
        )

    def _with_family(self, composed: ComposedSearch) -> ComposedSearch:
        request = composed.resolved.request
        if (
            self._seating is None
            or request.single_type
            or request.dimensions
            or request.planar_dimensions is not None
        ):
            return composed
        family = self._seating.shown_with(request.commerce_subcategory)
        if not family:
            return composed
        widened = request.model_copy(update={"alongside_subcategories": family})
        return composed.model_copy(
            update={"resolved": composed.resolved.model_copy(update={"request": widened})}
        )


def _leaving_out_turned_down(resolved: ResolvedSearch, state: AgentStateV1) -> ResolvedSearch:
    """The search as run, leaving out what they turned down (CLAUDE.md 10.2).
    Only what runs: the search kept on record stays the one they asked for, so
    the same search stated again is still its next page."""
    turned_down = state.product_interaction.turned_down_product_ids
    if not turned_down:
        return resolved
    request = resolved.request
    left_out = tuple(dict.fromkeys((*request.exclude_product_ids, *turned_down)))
    return resolved.model_copy(
        update={
            "request": request.model_copy(
                update={"exclude_product_ids": left_out[-MAX_EXCLUDED_PRODUCT_IDS:]}
            )
        }
    )


def _same_search(candidate: ActiveSearchState, active: ActiveSearchState) -> bool:
    """The same criteria as the search on screen - what it filters, how firmly,
    what it leans to and how it is ordered (a designer's direction or size, a
    liked look, the head count) and its words - whatever has been paged past.
    A search matched or sized anew is a fresh set, never the old one's page."""
    return (
        candidate.request.model_copy(update={"exclude_product_ids": ()})
        == active.request.model_copy(update={"exclude_product_ids": ()})
        and candidate.semantics == active.semantics
        and candidate.semantic_preferences == active.semantic_preferences
        and candidate.semantic_intent == active.semantic_intent
        and candidate.lean == active.lean
        and candidate.seat_preference == active.seat_preference
        and candidate.without_taste == active.without_taste
    )


def _with_avoids(composed: ComposedSearch, state: AgentStateV1) -> ComposedSearch:
    """The search leaning away from what they said they would rather avoid -
    pushed down, never hidden (CLAUDE.md 12.4) - as it stands now, so an avoid
    said since the search began reaches its next page too."""
    if composed.candidate.without_taste:
        # Set aside for this search and its pages, at their word.
        return composed
    said = state.customer_preferences
    lean = composed.resolved.lean or RankingLean()
    avoids = {
        "said_avoid_colours": said.avoid_colours,
        "said_avoid_styles": said.avoid_styles,
        "said_avoid_materials": said.avoid_materials,
    }
    if all(getattr(lean, name) == value for name, value in avoids.items()):
        return composed
    leaning = lean.model_copy(update=avoids)
    return composed.model_copy(
        update={
            "resolved": composed.resolved.model_copy(update={"lean": leaning}),
            "candidate": composed.candidate.model_copy(update={"lean": leaning}),
        }
    )


def _with_orderings(
    state: AgentStateV1, executed: ActiveSearchState, *, in_threes: bool
) -> AgentStateV1:
    """The committed search, keeping how the executed one ordered its cards,
    so the next page is ordered the same way - and shown the same way."""
    search = state.active_search
    if search is None:
        return state
    return state.model_copy(
        update={
            "active_search": search.model_copy(
                update={
                    "ordered_by_pick": executed.ordered_by_pick,
                    "from_product": executed.from_product,
                    "seat_preference": executed.seat_preference,
                    "lean": executed.lean,
                    "customer_words": executed.customer_words,
                    "without_taste": executed.without_taste,
                    "in_threes": in_threes,
                }
            )
        }
    )
