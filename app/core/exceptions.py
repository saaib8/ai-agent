"""Domain exception hierarchy and its safe public projection.

Two rules hold everywhere in the service (CLAUDE.md 20.5, 21):

* ``public_message`` is the ONLY text that may reach a caller. It is written by
  us, never derived from an exception's ``str()``, a driver message or a
  traceback.
* internal detail travels in ``context`` and is logged against the request's
  trace id, never serialised into a response.

This deliberately does not mirror the existing Django ``core/exception.py``
decorator, which returns ``str(e)`` to the client.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Any


class ZoryError(Exception):
    """Base class for every error this service raises deliberately."""

    code: str = "internal_error"
    http_status: int = HTTPStatus.INTERNAL_SERVER_ERROR
    public_message: str = "Something went wrong. Please try again."

    def __init__(
        self,
        *,
        public_message: str | None = None,
        **context: Any,
    ) -> None:
        if public_message is not None:
            self.public_message = public_message
        self.context: dict[str, Any] = context
        # The exception's own str() is for logs only.
        super().__init__(self.public_message)


# ── Request / context errors ────────────────────────────────────────────────


class InvalidRequestError(ZoryError):
    code = "invalid_request"
    http_status = HTTPStatus.UNPROCESSABLE_ENTITY
    public_message = "The request could not be processed as written."


class StoreContextMissingError(ZoryError):
    code = "store_context_missing"
    http_status = HTTPStatus.BAD_REQUEST
    public_message = "A store must be identified before this request can be handled."


class StoreNotFoundError(ZoryError):
    code = "store_not_found"
    http_status = HTTPStatus.NOT_FOUND
    public_message = "That store is not available."


class ProductNotFoundError(ZoryError):
    code = "product_not_found"
    http_status = HTTPStatus.NOT_FOUND
    public_message = "That product is not available."


# ── Integration errors ──────────────────────────────────────────────────────


class IntegrationUnavailableError(ZoryError):
    """A dependency this service does not own is unreachable or failing."""

    code = "dependency_unavailable"
    http_status = HTTPStatus.SERVICE_UNAVAILABLE
    public_message = "The service is temporarily unavailable. Please try again shortly."


class CatalogUnavailableError(IntegrationUnavailableError):
    code = "catalog_unavailable"


class SessionStoreUnavailableError(IntegrationUnavailableError):
    code = "session_store_unavailable"


class EmbeddingUnavailableError(IntegrationUnavailableError):
    """The query could not be embedded. Ranking is skipped, discovery is not.

    Semantic ranking is an enhancement, so this never reaches a customer as a
    failure: the caller returns eligible products in deterministic order.
    """

    code = "embedding_unavailable"


class SemanticIndexUnavailableError(IntegrationUnavailableError):
    """The semantic index could not be reached or answered. Same treatment."""

    code = "semantic_index_unavailable"


class StoreKnowledgeUnavailableError(IntegrationUnavailableError):
    """The store's own documents could not be searched.

    Unlike semantic ranking this is the turn itself - the customer asked about
    the store - so it is reported as a failure the reply owns, never answered
    from anywhere else.
    """

    code = "store_knowledge_unavailable"


class LLMUnavailableError(IntegrationUnavailableError):
    """The model provider was unreachable, timed out, or refused the call."""

    code = "llm_unavailable"


class DetectionUnavailableError(IntegrationUnavailableError):
    """The object detector could not analyse a photo.

    Unlike semantic ranking, there is no degraded answer to fall back to: a
    photo with no detection has nothing on it to pick, so this reaches the
    customer as a retryable failure.
    """

    code = "detection_unavailable"
    public_message = "We couldn't analyse that photo right now. Please try again shortly."
    public_message_ar = "تعذّر تحليل هذه الصورة الآن. يُرجى المحاولة مرة أخرى بعد قليل."


class VisualSearchUnavailableError(IntegrationUnavailableError):
    """The object crop could not be embedded, or the image index not queried."""

    code = "visual_search_unavailable"
    public_message = "We couldn't search for that item right now. Please try again shortly."
    public_message_ar = "تعذّر البحث عن هذه القطعة الآن. يُرجى المحاولة مرة أخرى بعد قليل."


class RenderUnavailableError(IntegrationUnavailableError):
    """No image model could render the room, or the render could not be stored."""

    code = "render_unavailable"
    public_message = "We couldn't create the visualisation right now. Please try again."


# ── Furniture Finder request errors ─────────────────────────────────────────


class ImageRejectedError(InvalidRequestError):
    """An upload that is not a usable photo: wrong type, too large, too small.

    The public message is chosen by the raiser from a fixed set, because the
    customer can act on "too small" and cannot act on "invalid".
    """

    code = "image_rejected"
    public_message = "That file could not be used. Please upload a JPEG, PNG or WebP photo."


class FinderAccessRefusedError(ZoryError):
    """The main platform would not run the finder for this shopper.

    Their widget token was missing, expired or not for this store, or the
    store is not entitled to it. Nothing about why reaches the customer: the
    platform's own reason is logged as `reason`.
    """

    code = "finder_access_refused"
    http_status = HTTPStatus.FORBIDDEN
    public_message = "Finding furniture from a photo isn't available right now."
    public_message_ar = "البحث عن الأثاث من صورة غير متاح حاليًا."


class ZoryTokenRejectedError(FinderAccessRefusedError):
    """The shopper's token itself was refused - expired, most often.

    Distinct so that a token this service signed in for itself can be replaced
    once; a token the gateway forwarded is the shopper's, and is never retried.
    """


class OrdersUnavailableError(IntegrationUnavailableError):
    """The main platform could not answer about a shopper's order: unreachable,
    or an answer this service cannot read. The store's own systems may still
    be fine; the shopper is asked to try again shortly."""

    code = "orders_unavailable"
    public_message = "Orders can't be looked up right now. Please try again shortly."


class OrderRefusedError(ZoryError):
    """The main platform answered an order call with a refusal of its own.

    `refusal` is the platform's code (`order_not_found`, `change_not_allowed`,
    `code_incorrect`, ...), what the agent branches on; `detail` and
    `detail_arabic` are the platform's words for the shopper. Never a defect
    of ours and never surfaced as an HTTP error: the tool that asked turns it
    into a refusal the agent words (CLAUDE.md 38).
    """

    code = "order_refused"
    http_status = HTTPStatus.CONFLICT
    public_message = "The store could not do that for this order."

    def __init__(
        self,
        *,
        refusal: str,
        detail: str | None = None,
        detail_arabic: str | None = None,
        status: int | None = None,
        ways_in: tuple[str, ...] | None = None,
        stock: tuple[tuple[str, int, int], ...] = (),
        store_sign_in: bool = True,
    ) -> None:
        self.refusal = refusal
        self.detail = detail
        self.detail_arabic = detail_arabic
        self.ways_in = ways_in
        """With `identity_required`: how this store lets a guest prove who
        they are ("sign_in", "phone") - None when the platform did not say."""
        self.stock = stock
        self.store_sign_in = store_sign_in
        """False where the store's platform gives no sign-in the widget can
        trust (Zid, Magento): the card offers none."""
        """With `not_enough_stock`: each line short of stock, as the platform's
        `(variant_id, in_order, more_available)`."""
        super().__init__(refusal=refusal, status=status)


class VisualizationNotAllowedError(ZoryError):
    """This shopper may not have a room drawn: the backend's gateway said so
    for this request, or sent no answer where one is required
    (`ChatRequest.visualization`). Refused before any image is paid for; the
    gateway's own reason is logged as `reason`."""

    code = "visualization_not_allowed"
    http_status = HTTPStatus.FORBIDDEN
    public_message = "Room pictures aren't available for you right now."
    public_message_ar = "صور الغرف غير متاحة لك حاليًا."


class FinderImageNotFoundError(ZoryError):
    """A pick against a photo this session no longer holds.

    Expired, never uploaded, or uploaded under another store or session - all
    indistinguishable on purpose, like a product another retailer owns.
    """

    code = "finder_image_not_found"
    http_status = HTTPStatus.NOT_FOUND
    public_message = "That photo is no longer available. Please upload it again."


# ── The customer's own room photo ───────────────────────────────────────────


class NotARoomError(ImageRejectedError):
    """An upload that is a usable photo, but not of a room. Refused before it
    is emptied, so nothing is paid for a picture that cannot be furnished."""

    code = "not_a_room"
    public_message = "This doesn't look like a room - please upload a photo of the room."


class RoomPhotoNotFoundError(ZoryError):
    """A render asked for a room photo this session no longer holds.

    Expired, replaced by a newer upload, or uploaded under another store or
    session - indistinguishable on purpose, like a finder photo.
    """

    code = "room_photo_not_found"
    http_status = HTTPStatus.NOT_FOUND
    public_message = "Your room photo is no longer available. Please upload it again."


class RoomPhotoUnavailableError(IntegrationUnavailableError):
    """The room photo could not be checked or emptied right now."""

    code = "room_photo_unavailable"
    public_message = "We couldn't prepare your room photo right now. Please try again."


class LLMRequestError(ZoryError):
    """The provider refused our request as invalid.

    An unsupported parameter, a rejected schema, a bad credential: the provider
    is healthy and answering, and what it rejected is ours to fix. Retrying
    cannot help, so this is a server fault (500) and never reported as a
    temporary outage - a persistent misconfiguration must not masquerade as a
    transient one.
    """

    code = "llm_request_error"
    http_status = HTTPStatus.INTERNAL_SERVER_ERROR
    public_message = "We could not complete that request."


class LLMResponseInvalidError(ZoryError):
    """The provider answered, but not with output we can use.

    Model output is untrusted input. A response that does not satisfy the
    structured schema is a failure, never something to repair by guessing.
    """

    code = "llm_response_invalid"
    http_status = HTTPStatus.BAD_GATEWAY
    public_message = "We could not interpret that request. Please rephrase it."


class AgentTurnIncompleteError(LLMResponseInvalidError):
    """The agents spent the turn's budget without a reply we can send.

    A kind of unusable model output (CLAUDE.md 21.1). The team first lets the
    agent who was working word what was done, keeping its tools' work (17.1);
    raised past that, the turn ends on the fixed reply with nothing kept.
    """

    code = "agent_turn_incomplete"


class AgentTurnOutOfTimeError(AgentTurnIncompleteError):
    """The agents ran out of time: the model was slow, or could not be reached.

    Nothing was wrong with the customer's words, so they are never asked to say
    it another way - only to send it again.
    """

    code = "agent_turn_out_of_time"


# ── Taxonomy errors ─────────────────────────────────────────────────────────


class TaxonomyValidationError(ZoryError):
    """A commerce category/subcategory outside the approved taxonomy.

    Raised by deterministic validation, including on values an LLM proposed.
    An unapproved value must never reach SQL or be persisted (CLAUDE.md 14.3).
    """

    code = "taxonomy_validation_failed"
    http_status = HTTPStatus.UNPROCESSABLE_ENTITY
    public_message = "That product type is not one we carry."


class UnknownCommerceCategoryError(TaxonomyValidationError):
    code = "unknown_commerce_category"


class UnknownCommerceSubcategoryError(TaxonomyValidationError):
    code = "unknown_commerce_subcategory"


class UnsupportedDimensionRoleError(TaxonomyValidationError):
    """A dimension role the registry does not support for this product type.

    Raised if one reaches discovery. Query understanding should have surfaced it
    as an unsupported requirement long before, so this is defence in depth.
    """

    code = "unsupported_dimension_role"
    public_message = "We cannot search that measurement for this kind of product."


class UnknownCatalogAttributeError(TaxonomyValidationError):
    """A colour or style outside the approved controlled vocabulary."""

    code = "unknown_catalog_attribute"


class DimensionSemanticsMissingError(ZoryError):
    """A request dimension has no recorded strength.

    Unreachable through the query-understanding path: the outcome contracts
    validate that every request dimension has exactly one semantics entry. It
    exists so a caller asking for a strength that was never recorded fails
    loudly instead of receiving a silent default, because a missing strength
    read as consent is exactly how a locked bound gets widened.
    """

    code = "dimension_semantics_missing"


class RankingIntegrityError(ZoryError):
    """Ranking returned a different population from the one it was given.

    M9's contract is that it decides ORDER and never eligibility: the candidate
    list it receives is the list it returns, reordered. If that stops holding,
    the customer is being shown a set nothing established - a product ranking
    invented, or one the catalog qualified silently lost.

    An internal defect, not a customer-visible condition and not a degradation:
    every ranking path, including every fallback, is required to carry all
    candidates through. Raised rather than repaired, because a pipeline that
    quietly restored the missing products would hide the defect and answer with
    an order nothing produced.
    """

    code = "ranking_integrity_error"


# ── Runtime session errors ──────────────────────────────────────────────────


class SessionConflictError(ZoryError):
    """Another turn changed this session first.

    Raised in two situations that mean the same thing to a caller. A client may
    send the revision its screen was rendered from, and that revision may
    already be superseded; or two requests may load the same revision and race
    to persist it. Either way the answer computed here describes a session that
    no longer exists.

    **The computed reply is discarded rather than returned.** It resolved "the
    second one" and "keep that sofa" against a room that has since moved, so
    returning it would apply the customer's words to products they were not
    looking at. There is no automatic replay in V1: re-running would spend a
    second set of provider calls on an intent the customer may no longer have,
    so retrying is the client's decision (CLAUDE.md 21).
    """

    code = "session_conflict"
    http_status = HTTPStatus.CONFLICT
    public_message = "This conversation moved on while that was being prepared. Please try again."


class SessionStateInvalidError(ZoryError):
    """Stored session data is not something this version can read.

    Malformed JSON, an envelope version nobody supports, or state that no
    longer validates against the current agent-state schema. Distinct from an
    absent key, which is simply a new conversation.

    **Never silently reset.** Starting fresh would discard a room the customer
    built and then reinterpret "the second one" against an empty session, which
    is worse than saying the conversation cannot be continued (M13 7).
    """

    code = "session_state_invalid"
    http_status = HTTPStatus.CONFLICT
    public_message = "This conversation can no longer be continued. Please start a new one."


# ── Startup / programming errors ────────────────────────────────────────────


class BundlePresentationError(ZoryError):
    """A committed room could not be rendered from the outcome that made it.

    An invariant violation rather than a shortfall: every committed line came
    from that same outcome, so a card with no verified facts behind it means
    the two describe different rooms. Surfaced rather than papered over,
    because rendering a room with a piece missing would be quietly wrong.
    """


class ConfigurationError(ZoryError):
    """Raised at startup when the service is misconfigured.

    These abort the process rather than answering a request, so ``str()``
    carries the diagnostic ``detail`` - an operator reading the crash needs to
    know which file or column was wrong. That leaks nothing: responses are
    always built from ``public_message``, never from ``str(exc)``.
    """

    code = "configuration_error"
    http_status = HTTPStatus.INTERNAL_SERVER_ERROR

    def __str__(self) -> str:
        detail = self.context.get("detail")
        return str(detail) if detail else self.public_message


class ResourceNotInitialisedError(ConfigurationError):
    """A lifespan-managed resource was used before startup completed."""

    code = "resource_not_initialised"


class TaxonomyConfigurationError(ConfigurationError):
    """The taxonomy file is missing or malformed. Fails startup."""

    code = "taxonomy_configuration_error"


class CatalogSchemaError(ConfigurationError):
    """The live catalog lacks a column this service requires. Fails startup."""

    code = "catalog_schema_error"


class NothingToVisualizeError(ZoryError):
    """A visualisation was asked for with no room package in the session."""

    code = "nothing_to_visualize"
    http_status = HTTPStatus.CONFLICT
    public_message = "There's no room package to visualise yet. Ask me to furnish a room first."


# ── Browse Catalogue ────────────────────────────────────────────────────────


class CatalogFilterRejectedError(InvalidRequestError):
    """A browse filter naming something outside the approved vocabulary, or a
    search too long to be one. The raiser picks a message the screen can show."""

    code = "catalog_filter_rejected"
    public_message = "That filter isn't available. Please clear it and try again."


class SelectionRejectedError(InvalidRequestError):
    """A catalogue selection or room outside what a render allows: too many
    products, too many of one, a room size or style out of bounds."""

    code = "selection_rejected"
    public_message = "That selection can't be visualised as it is."


class SelectionUnavailableError(ZoryError):
    """None of the picked products are in the store's live catalog any more."""

    code = "selection_unavailable"
    http_status = HTTPStatus.CONFLICT
    public_message = "None of the products you picked are available any more. Please pick again."


# ── Picks ───────────────────────────────────────────────────────────────────


class PickUnavailableError(ZoryError):
    """A tick or untick that no longer points at anything.

    The card is not in the results on screen any more, the pick is not in the
    picks, or the product has left the catalog. The raiser picks a message the
    customer can act on.
    """

    code = "pick_unavailable"
    http_status = HTTPStatus.CONFLICT
    public_message = "That product isn't on screen any more. Please pick from the latest results."


class ComparisonRefusedError(InvalidRequestError):
    """Checked cards that cannot be compared: different kinds of thing, too
    many, or a card no longer on screen. The raiser says which, in words the
    customer can act on."""

    code = "comparison_refused"
    public_message = "Compare products of the same kind - sofas with sofas, or rugs with rugs."


class PickLimitError(InvalidRequestError):
    """A tick past the most picks the tray keeps."""

    code = "pick_limit"
    public_message = "Your picks are full. Remove one to add another."


class CartQuantityError(InvalidRequestError):
    """More of one product than the cart takes (`cart_max_quantity`)."""

    code = "cart_quantity"
    public_message = "That's more of one product than the cart takes."


# ── Support ─────────────────────────────────────────────────────────────────


class ConversationAdoptionOffError(ZoryError):
    """The platform asked for a guest's chat to move to an account where
    `session.guest_handover` is off."""

    code = "guest_handover_off"
    http_status = HTTPStatus.NOT_FOUND
    public_message = "Keeping a chat after signing in is not available here."


class SupportHandoverOffError(ZoryError):
    """The platform asked for a conversation to hand to the store's support
    where `customer_agent.support_handover` is off."""

    code = "support_handover_off"
    http_status = HTTPStatus.NOT_FOUND
    public_message = "Sending a request to the store's support is not available here."


# ── Voice input ─────────────────────────────────────────────────────────────


class SpeechToTextUnavailableError(IntegrationUnavailableError):
    """The recording could not be turned into text right now."""

    code = "speech_to_text_unavailable"
    public_message = "We couldn't hear that right now. Please try again, or type your message."


class AudioRejectedError(InvalidRequestError):
    """An upload that is not a usable recording: empty, too large, not audio."""

    code = "audio_rejected"
    public_message = "That recording could not be used. Please try again."
