"""Application lifecycle for long-lived resources.

The engine, pool and Redis client are created once per process here and torn
down on shutdown. Nothing constructs a client per request (CLAUDE.md 24).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field

from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from app.agents.team import AgentTeam
from app.core.config import Settings, get_settings
from app.core.exceptions import ResourceNotInitialisedError
from app.core.logging import configure_logging, get_logger
from app.core.vocabulary import VocabularyRefresher, team_models
from app.db.catalog_schema import (
    verify_commerce_schema,
    verify_product_data_schema,
    verify_product_features_schema,
    verify_support_schema,
)
from app.integrations.embeddings import OpenAIQueryEmbedder
from app.integrations.image_generation import (
    FallbackImageGenerator,
    GeminiImageGenerator,
    ImageGenerator,
    OpenAIImageGenerator,
)
from app.integrations.llm import OpenAIStructuredClient
from app.integrations.pinecone import PineconeSemanticIndex, SemanticIndex
from app.integrations.postgres import Database
from app.integrations.product_images import ProductImageFetcher
from app.integrations.redis import RedisClient
from app.integrations.salla_storefront import SallaStorefrontClient
from app.integrations.speech_to_text import ElevenLabsTranscriber
from app.integrations.store_knowledge import PineconeKnowledgeIndex
from app.integrations.zory_finder import ZoryFinderClient
from app.integrations.zory_orders import ZoryOrdersClient
from app.integrations.zory_preferences import ZoryPreferencesClient
from app.observability.tracing import Tracing
from app.orchestration.graph import NODE_ORDER, ChatGraphRunner
from app.repositories.preferences_pending import PendingPreferences
from app.repositories.store_topics import StoreTopicsCache
from app.repositories.type_profiles import TypeProfileStore
from app.repositories.vocabulary_copy import VocabularyCopy
from app.services.history_summary import HistorySummarizer
from app.services.preferences_flush import PreferencesFlusher
from app.services.service_health import OutsideHealthCache
from app.services.store_knowledge import StoreKnowledgeService
from app.services.type_profiles import PROMPT_VERSION as TYPE_PROFILE_VERSION
from app.services.type_profiles import TypeProfileWriter, TypeProfiling
from app.taxonomy.attributes import CatalogAttributes
from app.taxonomy.compare_groups import CompareGroups
from app.taxonomy.complements import Complements
from app.taxonomy.dimensions import DimensionSemantics
from app.taxonomy.features import NO_FEATURES, ProductFeatures
from app.taxonomy.registry import CommerceTaxonomy
from app.taxonomy.rooms import RoomPieces
from app.taxonomy.seating import SeatingSemantics

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class AppResources:
    settings: Settings
    database: Database
    redis: RedisClient
    llm: OpenAIStructuredClient
    taxonomy: CommerceTaxonomy
    attributes: CatalogAttributes
    dimensions: DimensionSemantics
    seating: SeatingSemantics
    chat_graph: ChatGraphRunner
    rooms: RoomPieces
    # The supervisor and the four agents, compiled once. None until every one
    # of them has a model: a team missing an agent cannot take every turn.
    agent_team: AgentTeam | None = None
    # Both None when semantic ranking is not configured. Discovery still
    # works; results come back in deterministic order. Defaulted so a
    # deployment without them constructs exactly as it did before.
    embedder: OpenAIQueryEmbedder | None = None
    semantic_index: SemanticIndex | None = None
    # None when store knowledge is not configured: the agent then never looks
    # in the store's documents and answers exactly as before.
    store_knowledge: StoreKnowledgeService | None = None
    # None when Furniture Finder is not configured: the main platform's own
    # finder answers it, so one client is the whole capability.
    zory_finder: ZoryFinderClient | None = None
    # None when orders are not configured: the main platform answers a
    # shopper's order as that shopper, so one client is the whole capability.
    zory_orders: ZoryOrdersClient | None = None
    # Salla's public storefront API, asked before a Salla store's cart takes
    # a product; None when that check is switched off (CLAUDE.md 36).
    salla: SallaStorefrontClient | None = None
    # Both None when room visualisation is not configured.
    render_generator: ImageGenerator | None = None
    render_photos: ProductImageFetcher | None = None
    # The customer's own room photo: a vision model that says whether it is a
    # room, and the image models that empty it. Both None when room photos
    # are not configured.
    room_checker: OpenAIStructuredClient | None = None
    empty_room_generator: ImageGenerator | None = None
    # The reviewed pairings - what goes with what. Defaulted so a deployment
    # built without them constructs as before: products open without
    # cross-sell, and nothing else changes.
    complements: Complements | None = None
    # Which types compare with which. Defaulted: without it the comparison
    # pop-up is refused rather than comparing anything with anything.
    compare_groups: CompareGroups | None = None
    # What products carry beyond colour, style and material. Empty while
    # product features are off: nothing is then searched or said of them.
    features: ProductFeatures = NO_FEATURES
    # Folds a conversation's oldest messages into its rolling summary. None
    # when summaries are off: the oldest messages are then dropped.
    history_summarizer: HistorySummarizer | None = None
    # The public health check's last outside-probe results, kept per process
    # so a polled URL never becomes a stream of provider calls.
    outside_health: OutsideHealthCache = field(default_factory=OutsideHealthCache)
    # None when voice input is not configured: the microphone route refuses.
    speech_to_text: ElevenLabsTranscriber | None = None
    # Reads a floor plan sent in the chat. None when floor plans are not
    # configured: a plan is then kept as an ordinary photo.
    floor_plan_reader: OpenAIStructuredClient | None = None
    # Zory's store of a verified shopper's cross-store preferences. None when
    # switched off: each store then keeps only its own memory, as before.
    shopper_preferences: ZoryPreferencesClient | None = None


def get_resources(app: FastAPI) -> AppResources:
    resources = getattr(app.state, "resources", None)
    if not isinstance(resources, AppResources):
        raise ResourceNotInitialisedError(resource="app.state.resources")
    return resources


def _shopper_preferences_client(settings: Settings) -> ZoryPreferencesClient | None:
    """The client for Zory's cross-store preferences, or None when switched
    off or no Zory host is configured (for it, or for the finder)."""
    preferences = settings.shopper_preferences
    if not preferences.enabled:
        return None
    base_url = preferences.zory_base_url or (
        settings.furniture_finder.zory_base_url if settings.furniture_finder else None
    )
    if base_url is None:
        logger.info("shopper_preferences_off", reason="no_zory_base_url")
        return None
    return ZoryPreferencesClient(
        base_url, preferences.timeout_s, flush_timeout_s=preferences.flush_timeout_s
    )


async def _check_catalog_schema(
    database: Database, *, support: bool = False, features: bool = False
) -> None:
    """Verify the live catalog has the commerce columns this service requires,
    the store's support columns where the support agent reads them, and what
    product features read where they are on.

    A reachable catalog missing a required column is a deployment error and
    raises, failing startup. An *unreachable* catalog is not treated as a schema
    failure: that is transient and the health endpoint already reports it.
    """
    try:
        async with database.engine.connect() as connection:
            await verify_commerce_schema(connection)
            await verify_product_data_schema(connection)
            if support:
                await verify_support_schema(connection)
            if features:
                await verify_product_features_schema(connection)
    except (SQLAlchemyError, OSError) as exc:
        # `OSError` as well as SQLAlchemy's own: asyncpg raises a bare
        # ConnectionRefusedError when nothing is listening, and SQLAlchemy does
        # not wrap it at connect time. Without it here, a database that is
        # briefly away during a rolling deploy crash-loops the service instead
        # of starting and reporting itself unhealthy - which is the opposite of
        # what this function is for.
        #
        # A *reachable* catalog missing a required column still raises: that is
        # `CatalogSchemaError`, it is a deployment mistake rather than a blip,
        # and it must stop the process.
        logger.warning("catalog_schema_check_skipped", error_type=type(exc).__name__)
        return
    logger.info("catalog_schema_verified")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.observability)
    logger.info("service_starting", **settings.redacted())
    # On or off for the whole process before any model is called, so the only
    # traces ever sent are ones that carry no conversation (CLAUDE.md 22).
    tracing = Tracing.start(settings)

    # The vocabulary comes from the database - the one source - with every
    # reviewed file checked against it, and is checked again every few minutes
    # while the service runs (CLAUDE.md 14.1). It never stops the service: an
    # unreadable database is answered from the last good copy.
    database = Database.create(settings.db)
    redis_client = RedisClient.create(settings.redis)
    # Types no reviewed file names get a model-written profile, kept in Redis
    # while they are sold (CLAUDE.md 14.1); its own model, effort and timeout.
    profile_client: OpenAIStructuredClient | None = None
    profiling: TypeProfiling | None = None
    profiles = settings.vocabulary.type_profiles
    if profiles.enabled:
        profile_client = OpenAIStructuredClient(
            settings.llm.model_copy(
                update={
                    "model": profiles.model or settings.llm.model,
                    "reasoning_effort": (
                        None if profiles.reasoning_effort == "none" else profiles.reasoning_effort
                    ),
                    "temperature": None,
                    "timeout_s": profiles.timeout_s,
                }
            )
        )
        profiling = TypeProfiling(
            TypeProfileStore(
                redis_client.client,
                written_by=TYPE_PROFILE_VERSION,
                ttl_s=profiles.ttl_s,
                retry_after_s=profiles.retry_after_s,
                timeout_s=settings.session.operation_timeout_s,
            ),
            TypeProfileWriter(profile_client, profiles),
            profiles,
        )
    vocabulary = VocabularyRefresher(
        database,
        VocabularyCopy(redis_client.client, settings.session.operation_timeout_s),
        settings,
        team_models(settings),
        profiling,
    )
    if settings.products.features_enabled:
        # Before the vocabulary, which reads the features' tables: missing ones
        # are named here, never met as an unreadable database.
        await _check_catalog_schema(database, features=True)
    words = await vocabulary.at_startup()
    # Compiled once for the process. The per-request runtime travels with each
    # invocation, so one graph serves every customer (CLAUDE.md 24).
    chat_graph = ChatGraphRunner(tracing)
    llm_client = OpenAIStructuredClient(settings.llm)
    summary_client: OpenAIStructuredClient | None = None
    history_summarizer: HistorySummarizer | None = None
    if settings.session.summary.enabled:
        # Same provider and key; its own model, effort and timeout - it runs
        # beside a turn and must never be what the customer waits for.
        summary = settings.session.summary
        summary_client = OpenAIStructuredClient(
            settings.llm.model_copy(
                update={
                    "model": summary.model or settings.llm.model,
                    "reasoning_effort": (
                        None if summary.reasoning_effort == "none" else summary.reasoning_effort
                    ),
                    "temperature": None,
                    "timeout_s": summary.timeout_s,
                }
            )
        )
        history_summarizer = HistorySummarizer(summary_client, settings.session)
    embedder: OpenAIQueryEmbedder | None = None
    semantic_index: SemanticIndex | None = None
    if settings.pinecone is not None and settings.llm.embedding_model:
        embedder = OpenAIQueryEmbedder(settings.llm)
        semantic_index = PineconeSemanticIndex(settings.pinecone)
    store_knowledge: StoreKnowledgeService | None = None
    knowledge_embedder: OpenAIQueryEmbedder | None = None
    if settings.store_knowledge is not None and settings.llm.embedding_model:
        # The same embedding model the platform indexed the passages with;
        # its own client only when semantic ranking has none to share.
        shared = embedder
        if shared is None:
            shared = knowledge_embedder = OpenAIQueryEmbedder(settings.llm)
        store_knowledge = StoreKnowledgeService(
            shared,
            PineconeKnowledgeIndex(settings.store_knowledge),
            settings.store_knowledge,
            topics_cache=(
                StoreTopicsCache(
                    redis_client.client,
                    settings.store_knowledge.topics_ttl_s,
                    settings.session.operation_timeout_s,
                )
                if settings.store_knowledge.topics_ttl_s
                else None
            ),
        )
    zory_finder: ZoryFinderClient | None = None
    if settings.furniture_finder is not None:
        zory_finder = ZoryFinderClient(settings.furniture_finder)
    zory_orders: ZoryOrdersClient | None = None
    if settings.store_orders is not None:
        zory_orders = ZoryOrdersClient(settings.store_orders)
    salla = SallaStorefrontClient(settings.salla) if settings.salla.check_cart else None
    shopper_preferences = _shopper_preferences_client(settings)
    speech_to_text = (
        ElevenLabsTranscriber(settings.speech_to_text) if settings.speech_to_text else None
    )
    render_generator: ImageGenerator | None = None
    render_photos: ProductImageFetcher | None = None
    room_checker: OpenAIStructuredClient | None = None
    empty_room_generator: ImageGenerator | None = None
    closables: list[OpenAIImageGenerator | GeminiImageGenerator | ProductImageFetcher] = []
    visualization = settings.visualization
    if visualization is not None:
        generators: dict[str, OpenAIImageGenerator | GeminiImageGenerator] = {}
        if visualization.openai_model is not None:
            generators["openai"] = OpenAIImageGenerator(
                visualization,
                api_key=settings.llm.api_key.get_secret_value(),
                base_url=settings.llm.base_url,
            )
        if visualization.gemini_model is not None:
            generators["gemini"] = GeminiImageGenerator(visualization)
        primary = generators[visualization.primary]
        fallback = next(
            (g for name, g in generators.items() if name != visualization.primary), None
        )
        render_generator = FallbackImageGenerator(primary, fallback)
        if visualization.room_check_model is not None:
            # Same provider and key as every other model client; its own
            # model, effort and timeout - the customer is waiting on it.
            room_checker = OpenAIStructuredClient(
                settings.llm.model_copy(
                    update={
                        "model": visualization.room_check_model,
                        "reasoning_effort": visualization.room_check_reasoning_effort,
                        "temperature": None,
                        "timeout_s": visualization.room_check_timeout_s,
                    }
                )
            )
            # The same two image models, in the order that keeps a photo
            # closest to itself; whichever is configured when only one is.
            emptier = generators.get(visualization.empty_room_primary, primary)
            empty_room_generator = FallbackImageGenerator(
                emptier, next((g for g in generators.values() if g is not emptier), None)
            )
        render_photos = ProductImageFetcher(
            timeout_s=visualization.reference_timeout_s,
            max_bytes=visualization.reference_max_bytes,
        )
        closables.extend([*generators.values(), render_photos])
    floor_plan_reader: OpenAIStructuredClient | None = None
    if settings.floor_plan is not None:
        # Same provider and key as every other model client; its own model,
        # effort and timeout.
        floor_plan_reader = OpenAIStructuredClient(
            settings.llm.model_copy(
                update={
                    "model": settings.floor_plan.model,
                    "reasoning_effort": settings.floor_plan.reasoning_effort,
                    "temperature": None,
                    "timeout_s": settings.floor_plan.timeout_s,
                }
            )
        )
    logger.info("chat_graph_compiled", nodes=len(NODE_ORDER), agents=words.agent_team is not None)
    logger.info(
        "semantic_ranking_configured",
        enabled=semantic_index is not None,
        embedding_model=settings.llm.embedding_model,
        index=settings.pinecone.index_name if settings.pinecone else None,
    )
    logger.info(
        "store_knowledge_configured",
        enabled=store_knowledge is not None,
        index=settings.store_knowledge.index_name if settings.store_knowledge else None,
    )
    logger.info(
        "furniture_finder_configured",
        enabled=zory_finder is not None,
        upstream=settings.furniture_finder.zory_base_url if settings.furniture_finder else None,
    )
    logger.info(
        "store_orders_configured",
        enabled=zory_orders is not None,
        upstream=settings.store_orders.zory_base_url if settings.store_orders else None,
    )
    logger.info(
        "visualization_configured",
        enabled=render_generator is not None,
        room_photos_enabled=room_checker is not None,
        primary=visualization.primary if visualization else None,
        fallback_configured=bool(
            visualization and visualization.openai_model and visualization.gemini_model
        ),
    )
    app.state.resources = AppResources(
        settings=settings,
        database=database,
        redis=redis_client,
        llm=llm_client,
        embedder=embedder,
        semantic_index=semantic_index,
        store_knowledge=store_knowledge,
        chat_graph=chat_graph,
        **words.fields(),
        zory_finder=zory_finder,
        zory_orders=zory_orders,
        salla=salla,
        render_generator=render_generator,
        render_photos=render_photos,
        room_checker=room_checker,
        empty_room_generator=empty_room_generator,
        history_summarizer=history_summarizer,
        speech_to_text=speech_to_text,
        floor_plan_reader=floor_plan_reader,
        shopper_preferences=shopper_preferences,
    )

    await _check_catalog_schema(database, support=settings.customer_agent.support_agent)
    refresh = asyncio.create_task(vocabulary.run(app), name="vocabulary_refresh")
    flusher: PreferencesFlusher | None = None
    flushing: asyncio.Task[None] | None = None
    if shopper_preferences is not None:
        flusher = PreferencesFlusher(
            PendingPreferences(
                redis_client.client,
                settings.shopper_preferences.pending_ttl_s,
                settings.session.operation_timeout_s,
            ),
            shopper_preferences,
            settings.shopper_preferences,
        )
        flushing = asyncio.create_task(flusher.run(), name="shopper_preferences_flush")
    logger.info("service_started", vocabulary_version=vocabulary.version)
    try:
        yield
    finally:
        refresh.cancel()
        with suppress(asyncio.CancelledError):
            await refresh
        if flushing is not None and flusher is not None:
            flushing.cancel()
            with suppress(asyncio.CancelledError):
                await flushing
            # What waits is saved before this process goes; whatever is left
            # another process sends.
            with suppress(TimeoutError):
                async with asyncio.timeout(settings.shopper_preferences.flush_timeout_s):
                    await flusher.flush()
        if embedder is not None:
            await embedder.close()
        if knowledge_embedder is not None:
            await knowledge_embedder.close()
        if zory_finder is not None:
            await zory_finder.close()
        if zory_orders is not None:
            await zory_orders.close()
        if salla is not None:
            await salla.close()
        if shopper_preferences is not None:
            await shopper_preferences.close()
        if speech_to_text is not None:
            await speech_to_text.close()
        if room_checker is not None:
            await room_checker.close()
        if floor_plan_reader is not None:
            await floor_plan_reader.close()
        if summary_client is not None:
            await summary_client.close()
        if profile_client is not None:
            await profile_client.close()
        for closable in closables:
            await closable.close()
        await llm_client.close()
        await redis_client.close()
        await database.dispose()
        await tracing.close()
        logger.info("service_stopped")
