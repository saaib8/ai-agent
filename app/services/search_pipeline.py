"""The one place M6, M8, M9, selection and hydration are composed.

A facade, and deliberately nothing more. It owns no policy: it does not decide
what the customer meant, which bounds may widen, how candidates are ordered, or
what to say. Each of those already has an owner, and a facade that started
deciding would become a second one.

What it does own is the **order**, and one invariant that only exists here:

    eligible  ->  ranked  ->  selected  ->  presented

Every product the catalog holds is ranked; only then does the presentation
limit choose; only then is anything read for display. A limit applied earlier
would pick the customer's options before anything had judged them, which is the
defect M11B-1 removed (CLAUDE.md 16.1).

Two things a careless composition would get wrong, and are structural here:

* **The ids and the grounding come from one pass over one hydrated sequence.**
  The grounded shape carries no product id, so no validator can prove the two
  lists describe the same products - building them together is the guarantee.
* **A stale row is dropped, never replaced.** Nothing re-enters selection after
  hydration, so the products rendered are exactly the products committed.

Two ways out, sharing one way in. `execute` is the customer path and ends at a
page with ordinals and grounding; `execute_candidate_pool` is the internal path
and ends at the whole ranked pool, for deterministic services that choose
across products rather than display them. Both run the same controlled search,
the same ranking and the same conservation check, so the set an optimiser
reasons over can never be a different set from the one a customer could have
been shown. Only the last two steps differ - what is selected, and what is
built from it - and the presentation limit belongs to exactly one of them.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from decimal import Decimal

from app.core.config import PineconeSettings
from app.core.exceptions import ConfigurationError, RankingIntegrityError
from app.core.logging import get_logger
from app.schemas.grounding import (
    DroppedConstraint,
    GroundedProduct,
    RelaxationSummaryItem,
    SearchExecutionGrounding,
    SearchOutcome,
    TypeMix,
    TypeOnScreen,
)
from app.schemas.query import (
    ConstraintStrength,
    RankingLean,
    ResolvedSearch,
    SemanticPreference,
)
from app.schemas.relaxation import (
    AppliedRelaxation,
    AttributeRelaxationChange,
    ClosestSizeChange,
    ControlledSearchResult,
    DimensionRelaxationChange,
    RelaxableField,
    StopReason,
)
from app.schemas.resolution import (
    CandidatePoolResult,
    ProductSearchExecutionResult,
    RankedProductCandidate,
)
from app.schemas.retailer import RetailerContext
from app.schemas.semantic import SemanticRankingResult
from app.services.controlled_search import ControlledRelaxationService
from app.services.grounding_builder import to_grounded_product
from app.services.hydration import ProductHydrationService
from app.services.presentation import select_for_presentation
from app.services.semantic_ranking import SemanticRankingService
from app.taxonomy.attributes import AttributeFamily
from app.taxonomy.dimensions import DimensionRole

logger = get_logger(__name__)

_NO_NAMESPACE = ""
"""Passed when semantic ranking is unconfigured. `rank` reports
`NOT_CONFIGURED` before reading it, so no namespace is invented."""


class ProductSearchPipeline:
    """A resolved search in, verified products out.

    The only search facade. Everything that needs products goes through one of
    its two methods, so no caller reconstructs M6, M8 or M9 for itself.
    """

    def __init__(
        self,
        relaxation: ControlledRelaxationService,
        ranking: SemanticRankingService,
        hydration: ProductHydrationService,
        *,
        presentation_limit: int,
        pinecone: PineconeSettings | None = None,
    ) -> None:
        if presentation_limit < 1:
            # A pipeline that shows nothing cannot exist, so this is refused
            # at construction rather than on a request.
            raise ConfigurationError(
                detail="presentation_limit must allow at least one product",
                public_message="Search is not configured correctly.",
            )
        self._relaxation = relaxation
        self._ranking = ranking
        self._hydration = hydration
        self._presentation_limit = presentation_limit
        self._pinecone = pinecone

    async def execute(
        self,
        resolved: ResolvedSearch,
        context: RetailerContext,
        *,
        dropped_constraints: tuple[DroppedConstraint, ...] = (),
        earlier_sizes_applied: bool = False,
        presentation_limit: int | None = None,
        show_up_to: int | None = None,
        closest_sizes: bool = False,
    ) -> ProductSearchExecutionResult:
        """Run one search and return what may be committed and explained.

        `dropped_constraints` and `earlier_sizes_applied` are carried through
        from composition: a product type change leaves one type's sizes behind
        and may bring back another's, and the reply has to be able to say so.
        The pipeline does not discover them.

        `presentation_limit` lets one search show fewer cards than usual - a
        suggestion beside a product is a few pieces, not a page. It can only
        lower the configured limit, never raise it, and like that limit it is
        display policy applied after ranking (CLAUDE.md 16.1).

        `show_up_to` is a product search in the chat's own number, which the
        screen shows a few at a time (`customer_agent.search_fetch`,
        docs/show-more-plan.md): it replaces the configured limit, up or down.

        `closest_sizes` is for a customer's own search: sizes nothing met are
        answered with the closest, said as such (CLAUDE.md 13.5).
        """
        started = time.perf_counter()

        searched, ranked = await self._search_and_rank(
            resolved, context, explain_empty=True, closest_sizes=closest_sizes
        )

        limit = (
            show_up_to
            if show_up_to is not None
            else self._presentation_limit
            if presentation_limit is None
            else min(presentation_limit, self._presentation_limit)
        )
        selected = select_for_presentation(ranked.product_ids, limit=limit)
        hydrated = await self._hydration.hydrate_ids(selected, context)

        depth_by_id = {c.product_id: c.relaxation_depth for c in ranked.candidates}
        presented_ids: list[int] = []
        grounded: list[GroundedProduct] = []
        # One pass, one sequence: the id and the grounding at each position
        # come from the same hydrated product, which is the only guarantee
        # available once the grounded shape has dropped the id.
        for ordinal, product in enumerate(hydrated, start=1):
            presented_ids.append(product.product_id)
            grounded.append(
                to_grounded_product(
                    product,
                    grounding_ref=ordinal,
                    # Renumbered over what survived: a stale row leaves no gap,
                    # because the customer never sees an empty second card.
                    presented_ordinal=ordinal,
                    relaxation_depth=depth_by_id[product.product_id],
                )
            )

        grounding = SearchExecutionGrounding(
            outcome=SearchOutcome.RESULTS if grounded else SearchOutcome.ZERO_RESULTS,
            products=tuple(grounded),
            eligible_count=len(searched.candidates),
            ranked_count=len(ranked.candidates),
            selected_count=len(selected),
            presented_count=len(grounded),
            exact_candidate_count=searched.exact_candidate_count,
            was_relaxed=searched.was_relaxed,
            relaxations=_summarise(searched),
            stop_reason=searched.stop_reason,
            dropped_constraints=dropped_constraints,
            earlier_sizes_applied=earlier_sizes_applied,
            set_aside=searched.set_aside,
            semantic_used=ranked.semantic_used,
            semantic_skip_reason=ranked.skip_reason,
            type_mix=_type_mix(resolved, searched, grounded),
        )
        logger.info(
            "product_search_pipeline_completed",
            store_id=context.store_id,
            commerce_category=resolved.request.commerce_category,
            commerce_subcategory=resolved.request.commerce_subcategory,
            eligible_count=grounding.eligible_count,
            ranked_count=grounding.ranked_count,
            selected_count=grounding.selected_count,
            presented_count=grounding.presented_count,
            stale_dropped_count=grounding.stale_dropped_count,
            truncated_for_presentation=grounding.truncated_for_presentation,
            exact_candidate_count=grounding.exact_candidate_count,
            was_relaxed=grounding.was_relaxed,
            stop_reason=str(grounding.stop_reason),
            semantic_used=grounding.semantic_used,
            semantic_skip_reason=(str(ranked.skip_reason) if ranked.skip_reason else None),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return ProductSearchExecutionResult(
            presented_product_ids=tuple(presented_ids), grounding=grounding
        )

    async def _search_and_rank(
        self,
        resolved: ResolvedSearch,
        context: RetailerContext,
        *,
        explain_empty: bool = False,
        closest_sizes: bool = False,
    ) -> tuple[ControlledSearchResult, SemanticRankingResult]:
        """Eligibility, then order, then the proof that they are the same set.

        The whole of the search path both public methods share, and the reason
        neither can drift from the other: there is one controlled search, one
        ranking and one conservation check, not a customer copy and an internal
        copy that could answer differently.

        What it deliberately does not do is select or hydrate. Those are the
        two steps where the customer path and the optimiser path genuinely
        differ, so they stay with the callers rather than being hidden behind a
        flag here.
        """
        searched = await self._relaxation.search(
            resolved, context, explain_empty=explain_empty, closest_sizes=closest_sizes
        )
        eligible_ids = tuple(c.product.product_id for c in searched.candidates)
        ranked = await self._ranking.rank(
            _ranking_view(resolved, searched),
            searched.candidates,
            context,
            namespace=self._namespace(context),
        )
        # Checked before anything is chosen or read, so a violated contract
        # cannot reach the customer as a plausible-looking page of products,
        # nor an optimiser as a room built from products nothing qualified.
        _require_conserved(eligible_ids, ranked.product_ids, context)
        return searched, ranked

    async def execute_candidate_pool(
        self, resolved: ResolvedSearch, context: RetailerContext
    ) -> CandidatePoolResult:
        """One search, and every eligible product it found, ranked and verified.

        The internal counterpart to :meth:`execute`, for deterministic services
        that reason over a whole pool rather than showing a page of it - a
        room optimiser choosing a sofa has to see the sofas, not the three
        cards a customer would have been shown.

        **Unbounded, deliberately.** M8 and M9 already produce and order the
        complete eligible pool; truncating here would be a new selection
        policy choosing a room's options before anything had judged them.
        `presentation_limit` is customer display policy and is never read on
        this path.

        Nothing customer-facing is produced: no ordinal, no grounding, no
        presented ids, and no state is written. A stale row is dropped by the
        same hydration path `execute` uses, never substituted or backfilled.
        """
        started = time.perf_counter()

        searched, ranked = await self._search_and_rank(resolved, context)
        ranked_at = time.perf_counter()
        hydrated = await self._hydration.hydrate_ids(ranked.product_ids, context)
        hydrate_ms = round((time.perf_counter() - ranked_at) * 1000, 1)

        depth_by_id = {c.product_id: c.relaxation_depth for c in ranked.candidates}
        # Kept beside the order for one use only: a room piece is upgraded to
        # a dearer product only when its look is as close (`bundle_optimizer`).
        similarity_by_id = {
            c.product_id: getattr(c, "semantic_similarity", None) for c in ranked.candidates
        }
        pool = CandidatePoolResult(
            candidates=tuple(
                RankedProductCandidate(
                    product=product,
                    relaxation_depth=depth_by_id[product.product_id],
                    similarity=similarity_by_id.get(product.product_id),
                )
                for product in hydrated
            ),
            eligible_count=len(searched.candidates),
            was_relaxed=searched.was_relaxed,
            stop_reason=searched.stop_reason,
            semantic_used=ranked.semantic_used,
        )
        logger.info(
            "candidate_pool_completed",
            store_id=context.store_id,
            commerce_category=resolved.request.commerce_category,
            commerce_subcategory=resolved.request.commerce_subcategory,
            eligible_count=pool.eligible_count,
            candidate_count=len(pool.candidates),
            stale_dropped_count=pool.stale_dropped_count,
            was_relaxed=pool.was_relaxed,
            stop_reason=str(pool.stop_reason),
            semantic_used=pool.semantic_used,
            search_and_rank_ms=round((ranked_at - started) * 1000, 1),
            hydrate_ms=hydrate_ms,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return pool

    async def execute_forced_pool(
        self, product_id: int, context: RetailerContext
    ) -> CandidatePoolResult:
        """A pool of exactly one chosen product, verified present in this store.

        For a deterministic swap where the customer already picked a specific
        product for a role: there is nothing to search or rank, so this hydrates
        that one id through the same path :meth:`execute_candidate_pool` uses and
        returns it as the sole candidate at depth zero. The optimiser will select
        it because it is the only option.

        If hydration drops it — deactivated, or owned by another retailer — the
        pool is empty. The caller then treats the role as unfillable rather than
        inventing a substitute, exactly as a zero-result search would
        (CLAUDE.md 16.1, 31). Scope is the context's, never the caller's, so a
        product from another store cannot be forced in.
        """
        return (await self.execute_forced_pools((product_id,), context))[product_id]

    async def execute_forced_pools(
        self, product_ids: Sequence[int], context: RetailerContext
    ) -> dict[int, CandidatePoolResult]:
        """:meth:`execute_forced_pool` for several products in one read: each
        id's pool is that product, or empty when the store no longer carries
        it - a room's pinned pieces re-read together, never one query each."""
        wanted = tuple(dict.fromkeys(product_ids))
        hydrated = await self._hydration.hydrate_ids(wanted, context) if wanted else ()
        by_id = {product.product_id: product for product in hydrated}
        return {
            product_id: CandidatePoolResult(
                candidates=(
                    (RankedProductCandidate(product=by_id[product_id], relaxation_depth=0),)
                    if product_id in by_id
                    else ()
                ),
                eligible_count=1 if product_id in by_id else 0,
                was_relaxed=False,
                stop_reason=StopReason.EXACT_SUFFICIENT,
                semantic_used=False,
            )
            for product_id in wanted
        }

    def _namespace(self, context: RetailerContext) -> str:
        """Derived from the request's scope, never from anything a caller said."""
        if self._pinecone is None:
            return _NO_NAMESPACE
        return self._pinecone.namespace_for(context.store_id)


def _require_conserved(
    eligible_ids: tuple[int, ...],
    ranked_ids: tuple[int, ...],
    context: RetailerContext,
) -> None:
    """Ranking returned the same products, in some order.

    Count equality is not enough. A ranking of `[1, 2, 999]` over an eligible
    `[1, 2, 3]` has the right length and the wrong products, and `[1, 1, 2]`
    has duplicated one while losing another - both would be invisible to a
    length check and both would show the customer something nothing qualified.

    Set equality plus no duplicates is what actually says "reordered".
    """
    if (
        len(ranked_ids) == len(eligible_ids)
        and len(set(ranked_ids)) == len(ranked_ids)
        and set(ranked_ids) == set(eligible_ids)
    ):
        return
    logger.error(
        "ranking_candidate_population_changed",
        store_id=context.store_id,
        eligible_count=len(eligible_ids),
        ranked_count=len(ranked_ids),
        duplicate_ranked=len(ranked_ids) - len(set(ranked_ids)),
        missing_count=len(set(eligible_ids) - set(ranked_ids)),
        unexpected_count=len(set(ranked_ids) - set(eligible_ids)),
    )
    raise RankingIntegrityError(eligible_count=len(eligible_ids), ranked_count=len(ranked_ids))


def _summarise(
    searched: ControlledSearchResult,
) -> tuple[RelaxationSummaryItem, ...]:
    """The widenings that ended up applied, one per bound that moved.

    Later steps supersede earlier ones - a budget widened twice ended at the
    second figure - so the last change for each bound is the one a reply
    should quote. Reading the recorded changes rather than recomputing keeps
    M8 the only place a percentage is applied.
    """
    latest: dict[tuple[RelaxableField, DimensionRole | None], AppliedRelaxation] = {}
    for attempt in searched.attempts:
        for change in attempt.changes:
            role = change.role if isinstance(change, DimensionRelaxationChange) else None
            latest[(change.field, role)] = change
    return tuple(_summary_item(change) for change in latest.values())


def _type_mix(
    resolved: ResolvedSearch,
    searched: ControlledSearchResult,
    shown: Sequence[GroundedProduct],
) -> TypeMix | None:
    """What a search covering several types found of each, or None.

    "Meets the request exactly" is the customer's own request, unwidened, and -
    when a head count orders the cards - a recorded seat count of at least
    that many: an unrecorded one is unverified, never a match (CLAUDE.md 13.5).
    """
    request = resolved.request
    if not request.alongside_subcategories or request.commerce_subcategory is None:
        return None
    people = resolved.seat_preference
    matches = sum(
        1
        for candidate in searched.candidates
        if candidate.relaxation_depth == 0
        and candidate.product.subcategory == request.commerce_subcategory
        and (
            people is None
            or (
                candidate.product.seating_capacity is not None
                and candidate.product.seating_capacity >= people
            )
        )
    )
    counts: dict[str, int] = {}
    for product in shown:
        if product.commerce.subcategory is not None:
            counts[product.commerce.subcategory] = counts.get(product.commerce.subcategory, 0) + 1
    return TypeMix(
        asked_type=request.commerce_subcategory,
        alongside=request.alongside_subcategories,
        asked_type_matches=matches,
        on_screen=tuple(
            TypeOnScreen(commerce_subcategory=kind, count=count) for kind, count in counts.items()
        ),
    )


def _ranking_view(resolved: ResolvedSearch, searched: ControlledSearchResult) -> ResolvedSearch:
    """What ranking orders by, including a strict requirement that was lifted.

    When a colour or style filter had to be removed because nothing matched,
    what the customer insisted on still defines "closest": it becomes a
    ranking preference, so the nearest products lead instead of catalog order.
    Ranking only - eligibility was already settled by the search itself.
    """
    resolved = _with_lifted_features(resolved, searched)
    known = {
        word.casefold()
        for p in resolved.semantic_preferences
        for word in (p.raw_value, p.canonical_value)
        if word
    }
    lifted = tuple(
        SemanticPreference(
            family=AttributeFamily(change.field.value),
            raw_value=value,
            canonical_value=value,
            strength=ConstraintStrength.LOCKED,
        )
        for attempt in searched.attempts
        for change in attempt.changes
        if isinstance(change, AttributeRelaxationChange)
        and change.field is not RelaxableField.FEATURE
        for value in change.required
        # Words already there - an unmatchable "red" arrives as a preference
        # of its own - are not repeated in the ranking query.
        if value.casefold() not in known
    )
    if not lifted:
        return resolved
    return resolved.model_copy(
        update={"semantic_preferences": (*resolved.semantic_preferences, *lifted)}
    )


def _with_lifted_features(
    resolved: ResolvedSearch, searched: ControlledSearchResult
) -> ResolvedSearch:
    """Features lifted because nothing was listed with them still order what is
    shown, first among the ones they would like."""
    lifted = any(
        change.field is RelaxableField.FEATURE
        for attempt in searched.attempts
        for change in attempt.changes
    )
    if not lifted:
        return resolved
    lean = resolved.lean or RankingLean()
    wanted = (*resolved.request.features, *lean.features_wanted)
    return resolved.model_copy(update={"lean": lean.model_copy(update={"features_wanted": wanted})})


def _summary_item(change: AppliedRelaxation) -> RelaxationSummaryItem:
    if isinstance(change, ClosestSizeChange):
        return RelaxationSummaryItem(
            field=change.field,
            strength=change.strength,
            original_value=change.asked,
            applied_value="none at that size - the closest sizes, nearest first",
        )
    if isinstance(change, AttributeRelaxationChange):
        return RelaxationSummaryItem(
            field=change.field,
            strength=change.strength,
            original_value=", ".join(change.required),
            applied_value="closest available",
        )
    if isinstance(change, DimensionRelaxationChange):
        return RelaxationSummaryItem(
            field=RelaxableField.DIMENSION,
            role=change.role,
            strength=change.strength,
            original_value=_render(
                change.original_min_cm, change.original_max_cm, change.original_target_cm
            ),
            applied_value=_render(change.applied_min_cm, change.applied_max_cm, None),
        )
    return RelaxationSummaryItem(
        field=change.field,
        strength=change.strength,
        original_value=str(change.from_value),
        applied_value=str(change.to_value),
    )


def _render(minimum: Decimal | None, maximum: Decimal | None, target: Decimal | None) -> str:
    """A measurement as the customer would recognise it.

    A widened target executes as a band, so both edges are shown; a single
    bound shows its one figure. Nothing is recomputed - every value here was
    recorded by the policy that applied it.
    """
    if target is not None:
        return str(target)
    if minimum is not None and maximum is not None:
        return f"{minimum}-{maximum}"
    return str(maximum if maximum is not None else minimum)
