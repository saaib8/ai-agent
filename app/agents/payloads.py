"""What a tool leaves for the screen: typed, verified, never shown to a model.

The agent reads a tool's facts; the customer's screen is built from these. A
turn holds at most one thing that owns the screen - the last list, product,
comparison, room or seating offer an agent put there.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.bundle_presentation import GroundedBundlePresentation
from app.schemas.comparison import ProductComparisonResult
from app.schemas.fit_form import FitForm
from app.schemas.furniture_finder import PhotoPieces
from app.schemas.grounding import GroundedProduct, SearchExecutionGrounding
from app.schemas.orders import OrderPresentation
from app.schemas.product_form import ProductForm
from app.schemas.room_form import RoomForm
from app.schemas.seating_solution import SeatingSolution
from app.schemas.store_knowledge import StoreKnowledgeGrounding
from app.schemas.support import SupportGrounding
from app.schemas.visualization import RoomRenderPresentation


class _Payload(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)


class GridChip(_Payload):
    """A chip code draws beside a grid of kinds (CLAUDE.md 10.3), worded from the
    labels: the room around the piece, the piece in their room, another product,
    their cart - the behaviour simulator's four (2026-12-29). Beside a picture of
    a piece already in the cart: the room around it, what goes with it
    (`matching`), their cart."""

    offers: Literal["whole_room", "a_room", "visualize", "shop_another", "cart", "matching"]
    name: str
    """The piece's kind in customer words."""
    name_ar: str | None = None
    room: str | None = None
    """The piece's room, when a fact says it (CLAUDE.md 36)."""


class SearchShown(_Payload):
    grounding: SearchExecutionGrounding
    shown_first: int | None = None
    """A product search in the chat: how many cards the screen shows first,
    Show more revealing as many more each tap. None: all at once."""
    kind_cards: bool = False
    """True for that grid: each card stands for its kind, drawn small - an image
    and the kind's name - and a tap opens that kind's page."""
    kind_names: dict[str, tuple[str, str | None]] = {}
    grid_chips: tuple[GridChip, ...] = ()
    """With kind_cards: the only chips beside the grid, built by code."""
    """Each kind on the grid in customer words, English and Arabic ("rugs",
    not the catalog's "carpet"), by subcategory."""


class ProductShown(_Payload):
    product: GroundedProduct


class SelectionShown(_Payload):
    products: tuple[GroundedProduct, ...]
    liked: bool = False


class ComparisonShown(_Payload):
    comparison: ProductComparisonResult


class RoomShown(_Payload):
    room: GroundedBundlePresentation


class OptionsShown(_Payload):
    """A room piece's alternatives, as a list the customer can pick from."""

    products: tuple[GroundedProduct, ...]
    shown_first: int | None = None
    """How many of them show first, Show more revealing the rest."""


class RenderShown(_Payload):
    """One product staged in a room of its own - the picture this turn made."""

    render: RoomRenderPresentation
    chips: tuple[GridChip, ...] = ()
    """Drawn in place of the reply's chips: for a piece already in the cart, the
    next steps that grow around it, never adding it again (2026-12-29)."""


class ProductFormShown(_Payload):
    """The product form Sara showed: drawn beneath her reply, whatever else the
    turn shows (docs/product-form-plan.md)."""

    form: ProductForm


class RoomFormShown(_Payload):
    """The room form Nora showed: drawn beneath her reply, whatever else the
    turn shows (docs/room-form-plan.md)."""

    form: RoomForm


class FitFormShown(_Payload):
    """The fit form Nora showed: drawn beneath her reply, whatever else the
    turn shows (docs/fit-form-plan.md)."""

    form: FitForm


class SeatingShown(_Payload):
    solution: SeatingSolution


class SupportShown(_Payload):
    support: SupportGrounding


class OrderShown(_Payload):
    """The shopper's order after purchase, drawn beside the reply."""

    order: OrderPresentation


class KnowledgeShown(_Payload):
    knowledge: StoreKnowledgeGrounding


ScreenPayload = (
    SearchShown
    | OrderShown
    | ProductShown
    | SelectionShown
    | ComparisonShown
    | RoomShown
    | OptionsShown
    | SeatingShown
    | RenderShown
)
"""Payloads that replace what the customer is looking at."""


class PhotoPiecesShown(_Payload):
    """The chat's photo with what the finder outlined in it - drawn beside
    whatever owns the screen, never in its place."""

    photo: PhotoPieces
