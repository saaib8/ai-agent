"""The services behind the agents' tools, built once per request.

The tools close over these; no model ever sees them, their credentials or the
store they serve.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from app.agents.operations.cart import CartOperations
from app.agents.operations.rooms import RoomEngine
from app.agents.operations.search import SearchRunner
from app.core.config import CHEAPER_BUDGET_STEPS, ProductFormSettings, RoomFormSettings
from app.repositories.cross_sell_plans import CrossSellPlanCache
from app.services.best_sellers import BestSellerService
from app.services.cart import CartService
from app.services.catalog_capability import CatalogCapabilityService
from app.services.comparison import ProductComparisonService
from app.services.cross_sell import CompanionSearchBuilder
from app.services.discovery import ProductDiscoveryService
from app.services.hydration import ProductHydrationService
from app.services.orders import OrderService
from app.services.product_details import ProductDetailsService
from app.services.product_display import ProductDisplayWords
from app.services.query_understanding import QueryUnderstandingService
from app.services.reference_resolver import ProductReferenceResolver
from app.services.similar_search import SimilarSearchBuilder
from app.services.stocked_looks import StockedLooks
from app.services.store_cart_mirror import StoreCartMirror
from app.services.store_knowledge import StoreKnowledgeService
from app.services.support import SupportService
from app.taxonomy.attributes import CatalogAttributes
from app.taxonomy.compare_groups import CompareGroups
from app.taxonomy.complements import Complements
from app.taxonomy.dimensions import DimensionSemantics
from app.taxonomy.features import NO_FEATURES, ProductFeatures
from app.taxonomy.registry import CommerceTaxonomy
from app.taxonomy.rooms import RoomPieces
from app.taxonomy.seating import SeatingSemantics

if TYPE_CHECKING:
    from app.repositories.room_photos import RoomPhotoStore
    from app.services.chat_photo import ChatPhotoService
    from app.services.floor_plan import FloorPlanService
    from app.services.furniture_finder import FurnitureFinderService
    from app.services.room_photo import RoomPhotoService
    from app.services.room_visualization import RoomVisualizer


@dataclass(frozen=True, slots=True)
class AgentServices:
    taxonomy: CommerceTaxonomy
    attributes: CatalogAttributes
    dimensions: DimensionSemantics
    query_understanding: QueryUnderstandingService
    search: SearchRunner
    hydration: ProductHydrationService
    references: ProductReferenceResolver
    comparison: ProductComparisonService
    similar_search: SimilarSearchBuilder
    capabilities: CatalogCapabilityService
    cart_operations: CartOperations
    rooms: RoomEngine
    features: ProductFeatures = NO_FEATURES
    """What products carry beyond colour, style and material (CLAUDE.md 39);
    empty while that is off, and nothing is then asked or said of it."""
    compare_groups: CompareGroups | None = None
    room_pieces: RoomPieces | None = None
    complements: Complements | None = None
    companion_search: CompanionSearchBuilder | None = None
    cart: CartService | None = None
    store_knowledge: StoreKnowledgeService | None = None
    details: ProductDetailsService | None = None
    """One product's description and reviews, for product details."""
    visualizer: RoomVisualizer | None = None
    """Draws a room picture - one product (visualize_product) or the room
    package (visualize_room); None when visualisation is not configured."""
    room_photos: RoomPhotoStore | None = None
    """The room photo each chat keeps, for the old room photo upload's taps
    (visualize_room); None when room photos are not configured."""
    chat_photos: ChatPhotoService | None = None
    """The photo sent with a chat message: received before the turn, read by
    the finder and drawn into (docs/photos-and-cart-pictures-plan.md D2)."""
    floor_plans: FloorPlanService | None = None
    """Reads a floor plan sent in the chat and answers Nora's questions about
    it; None where floor plans are not configured."""
    finder: FurnitureFinderService | None = None
    """Finds furniture like a piece in the chat's photo (find_in_photo); None
    where the finder is not configured."""
    room_photo_service: RoomPhotoService | None = None
    """Empties a chat photo checked as a room, the first time their cart is
    drawn into it; None when room photos are off."""
    best_sellers: BestSellerService | None = None
    """Which products are best sellers, asked for by the customer only."""
    support: SupportService | None = None
    orders: OrderService | None = None
    """A shopper's own order after purchase, read and changed through the main
    platform as that shopper (Faysal's tools); None where not configured."""
    display: ProductDisplayWords | None = None
    looks: StockedLooks | None = None
    cross_sell_plans: CrossSellPlanCache | None = None
    """Nora's plans for what goes with a product, kept for the next shopper who
    picks it on its own (`agents.cross_sell_plan_ttl_s`); None keeps none."""
    discovery: ProductDiscoveryService | None = None
    """Every product a request so far admits, for what the store carries of what
    the customer already decided (`app/agents/decided_stock.py`)."""
    """What each kind comes in at this store - for a design direction."""
    seating: SeatingSemantics | None = None
    """How many each seating type seats - reviewed data."""
    catalog_reset: Callable[[], Awaitable[None]] | None = None
    """Rolls the request's catalog session back. Work stopped by the deadline
    can be cancelled mid-query, leaving the session unusable; it is reset
    before anything reads the catalog again. The agent service only reads the
    catalog, so a rollback loses nothing."""
    store_cart_mirror: StoreCartMirror | None = None
    """Makes our cart match the store's own cart (Salla) when the widget sends
    it with a message, before the turn starts. None where switched off
    (`salla.mirror_store_cart`)."""
    room_form: RoomFormSettings = field(default_factory=RoomFormSettings)
    """The room form's fixed budget amounts and room sizes (`room_form.*`)."""
    product_form: ProductFormSettings = field(default_factory=ProductFormSettings)
    """How many options a product form question shows (`product_form.*`)."""
    shelf_depth: tuple[int, int] = (3, 15)
    """Where a kind's range stops being "few" and "some" on the store shelf -
    the depth of a choice as a word, never a count (`catalog.shelf_few_max`,
    `catalog.shelf_some_max`)."""
    cheaper_budget_steps: tuple[Decimal, ...] = CHEAPER_BUDGET_STEPS
    """How far below a product's price the budgets Sara asks with lie, when they
    call it too expensive (`customer_agent.cheaper_budget_steps`)."""
