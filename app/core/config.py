"""Centralised, validated runtime configuration.

Every environment-dependent value in the service is declared here and nowhere
else. No module calls ``os.getenv`` outside this file, so there is exactly one
place to audit for defaults, secrets and tuning knobs (CLAUDE.md 3.1).

Settings are grouped into nested models and populated from ``ZORY_``-prefixed
environment variables using ``__`` as the nesting delimiter, e.g.::

    ZORY_DB__DSN=postgresql+asyncpg://user:pass@host/db
    ZORY_DB__POOL_SIZE=10

In ``stage``/``prod`` an additional source hydrates secret material from AWS
Secrets Manager, matching how the existing Django platform stores credentials.
Local and test runs never import boto3.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ENV_PREFIX = "ZORY_"

AZURE_KEY_VARIABLE = "AZURE_OPENAI_API_KEY"
ELEVENLABS_KEY_VARIABLE = "ELEVENLABS_API_KEY"
AZURE_ENDPOINT_VARIABLE = "AZURE_OPENAI_ENDPOINT"


def azure_v1_base(endpoint: str) -> str:
    """The v1 API root of an Azure OpenAI resource, from any URL on it.

    Azure hands out per-operation URLs (`.../openai/v1/responses`,
    `.../openai/v1/images/generations`) or the bare resource. Every client
    needs the one root they share; anything after `/openai/v1` is dropped.
    """
    parts = urlsplit(endpoint.strip())
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError(f"{AZURE_ENDPOINT_VARIABLE} must be an https URL")
    path = parts.path
    marker = path.find("/openai/v1")
    root = path[:marker] if marker >= 0 else path.rstrip("/")
    return f"https://{parts.netloc}{root}/openai/v1/"


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGE = "stage"
    PROD = "prod"

    @property
    def uses_secrets_manager(self) -> bool:
        return self in (Environment.STAGE, Environment.PROD)


class DatabaseSettings(BaseModel):
    """PostgreSQL connection and pool tuning.

    The DSN is required to name an async driver: a blocking driver on the async
    request path would stall the event loop under load (CLAUDE.md 24).
    """

    dsn: SecretStr
    pool_size: int = Field(default=10, ge=1, le=100)
    max_overflow: int = Field(default=5, ge=0, le=100)
    pool_timeout_s: float = Field(default=10.0, gt=0)
    pool_recycle_s: int = Field(default=1800, gt=0)
    pool_pre_ping: bool = True
    connect_timeout_s: int = Field(default=10, gt=0)
    command_timeout_s: float = Field(default=15.0, gt=0)
    echo_sql: bool = False
    # Opens every connection with ``default_transaction_read_only``. Django owns
    # the catalog schema and all writes to it, so the database itself refuses a
    # write from this service rather than relying on review (CLAUDE.md 4).
    read_only: bool = True

    @field_validator("dsn")
    @classmethod
    def _require_async_driver(cls, value: SecretStr) -> SecretStr:
        dsn = value.get_secret_value()
        if not dsn.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "database DSN must use the asyncpg driver "
                "(expected a 'postgresql+asyncpg://' prefix)"
            )
        return value


class RedisSettings(BaseModel):
    """Redis connection settings.

    Key prefixes and cache TTLs are added by the milestones that introduce
    session state and the capability cache; nothing reads them yet.
    """

    url: SecretStr
    connect_timeout_s: float = Field(default=2.0, gt=0)
    socket_timeout_s: float = Field(default=2.0, gt=0)
    max_connections: int = Field(default=20, ge=1)

    @field_validator("url")
    @classmethod
    def _require_redis_scheme(cls, value: SecretStr) -> SecretStr:
        url = value.get_secret_value()
        if not url.startswith(("redis://", "rediss://", "unix://")):
            raise ValueError("redis URL must start with redis://, rediss:// or unix://")
        return value


class HistorySummarySettings(BaseModel):
    """The rolling summary that takes the place of the oldest messages.

    When a conversation reaches `session.max_history_messages`, its oldest
    `fold_messages` are folded into one short summary, made beside the turn by
    a model of its own, and saved with that turn. The summary holds words only:
    budgets, sizes, seats and prices are kept in the session state, exact, and
    a second copy in prose could only disagree with them.
    """

    enabled: bool = True
    model: str | None = Field(default=None, min_length=1)
    """Absent: the platform's own model (`llm.model`)."""
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = "low"
    """Sent with the model; "none" (or unset) sends no effort, for a model
    that takes none."""
    timeout_s: float = Field(default=20.0, gt=0, le=60)
    """Past it the summary is given up; the next turn tries again."""
    wait_after_turn_s: float = Field(default=3.0, ge=0, le=30)
    """How long a reply the agents have finished may wait for the summary.
    Not ready by then, it is cancelled and the next turn folds instead."""
    fold_messages: int = Field(default=10, ge=2, le=40)
    """How many of the oldest messages one summary takes in. Even, so it
    folds whole exchanges."""
    max_chars: int = Field(default=1200, ge=200, le=4000)
    """The summary's length, however many messages it has taken in."""
    hard_cap_messages: int = Field(default=50, ge=2, le=200)
    """While a summary keeps failing, messages are kept rather than dropped -
    up to this many, then the oldest go unsummarised."""

    @field_validator("fold_messages")
    @classmethod
    def _whole_exchanges(cls, value: int) -> int:
        if value % 2:
            raise ValueError("fold_messages must be even, so whole exchanges are folded")
        return value


class SignalSettings(BaseModel):
    """When a chat is going in circles: how many of each in a row before every
    agent is told so (docs/same-store-memory-plan.md, Part C)."""

    turned_down_in_a_row: int = Field(default=4, ge=2, le=20)
    """Products turned down with nothing liked or added between."""
    searches_without_a_pick: int = Field(default=5, ge=2, le=30)
    """Lists shown with nothing liked or added between."""
    compared_again: int = Field(default=2, ge=1, le=10)
    """The same products compared again - two repeats, so a third look at the
    same pair."""
    events_kept: int = Field(default=50, ge=1, le=500)
    """Signals kept per shopper with their memory - the newest - for phase 2."""


class SessionSettings(BaseModel):
    """Short-term runtime session lifetime and size.

    Redis expiry here is a **technical** session lifetime and nothing else. It
    is not customer memory, not a billing period and not a commercial
    engagement window; conflating them would let an infrastructure timeout
    redefine a product concept (CLAUDE.md 19).
    """

    ttl_s: int = Field(default=86_400, ge=60, le=86_400)
    """How long an idle session survives. Refreshed on every successful save,
    so an active conversation does not expire mid-way through."""

    max_history_messages: int = Field(default=40, ge=2, le=200)
    """How many prior messages are kept word for word.

    Counted in messages rather than turns, and even by default so a bound can
    always be met by whole user/assistant pairs. Reaching it folds the oldest
    into the rolling summary (`summary`); with summaries off, the oldest are
    dropped.
    """

    summary: HistorySummarySettings = HistorySummarySettings()

    operation_timeout_s: float = Field(default=2.0, gt=0, le=30)
    """Ceiling on one session read or write. Distinct from the connection
    timeouts on `RedisSettings`: those bound reaching Redis at all, this bounds
    a single session operation once connected."""

    signals: SignalSettings = SignalSettings()
    shopper_cart_ttl_s: int = Field(default=604_800, ge=0, le=2_592_000)
    """How long a shopper's cart outlives their conversations (seven days by
    default), so a new chat - the widget's "New chat", or a conversation that
    expired - starts with what they already added (CLAUDE.md 36). Kept for the
    shopper the platform names at the front of a conversation id; an id with
    no shopper keeps its cart to itself. 0 switches it off."""

    guest_handover: bool = True
    """A guest who signs in keeps their chat: the platform, having checked the
    guest was that browser, asks for it to move from the guest's name to the
    account's (`POST /v1/sessions/adopt`) - the chat, its room photo and its
    finder photos - and the guest's cart joins the account's (CLAUDE.md 36).
    Off, the route refuses and a signed-in shopper starts their chat afresh."""

    @model_validator(mode="after")
    def _summary_fits_the_window(self) -> SessionSettings:
        if self.summary.enabled:
            if self.summary.fold_messages >= self.max_history_messages:
                raise ValueError("summary.fold_messages must be fewer than max_history_messages")
            if self.summary.hard_cap_messages < self.max_history_messages:
                raise ValueError("summary.hard_cap_messages must be at least max_history_messages")
        return self


class ApiSettings(BaseModel):
    prefix: str = "/v1"
    cors_origins: tuple[str, ...] = ()
    enable_docs: bool = False

    @field_validator("prefix")
    @classmethod
    def _leading_slash(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("api prefix must start with '/'")
        return value.rstrip("/")

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if "*" in value:
            raise ValueError("CORS origins must be an explicit allowlist, not '*'")
        return value


class LLMSettings(BaseModel):
    """Language-model provider configuration.

    The model name is required rather than defaulted, so no model identifier is
    ever baked into the codebase (CLAUDE.md 31).
    """

    api_key: SecretStr
    model: str = Field(min_length=1)
    timeout_s: float = Field(default=20.0, gt=0)
    max_retries: int = Field(default=2, ge=0)
    # Both of the following are sent only when set. Which one a model accepts
    # depends on the model: reasoning models reject `temperature` outright,
    # and non-reasoning models have no reasoning effort to spend. Leaving the
    # inapplicable one unset is how a model is configured, not a code branch.
    #
    # Structured extraction wants the same answer every time, not variety, so
    # set this to 0 on a model that supports it.
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None

    base_url: str | None = Field(default=None, min_length=1)
    """An OpenAI-compatible endpoint to send every model call to - Azure
    OpenAI's v1 API (`https://<resource>.services.ai.azure.com/openai/v1/`).
    Absent means OpenAI itself. Model names are then the endpoint's deployment
    names. Filled from `AZURE_OPENAI_ENDPOINT` by `Settings`."""

    # Same provider and same key as the chat model, but a different model and a
    # different job. Left unset until semantic ranking is configured; a service
    # that needs it and finds it absent must say so rather than default to one,
    # because no model identifier belongs in the codebase (CLAUDE.md 31).
    embedding_model: str | None = Field(default=None, min_length=1)


class DiscoverySettings(BaseModel):
    """Bounds on structured product retrieval.

    The candidate pool feeds later ranking; it is never a bulk export. Both
    bounds are configuration rather than constants scattered through the code.
    """

    default_candidate_limit: int = Field(default=50, ge=1)
    max_candidate_limit: int = Field(default=200, ge=1)
    pair_tolerance_share: Decimal = Field(default=Decimal("0.05"), ge=0, lt=Decimal("0.5"))
    """How close each side of a piece must be to a pair they give - "a bed
    160 x 200", "a desk 120 x 60" - read by side. Rugs, whose sizes are
    standard, are matched exactly."""
    size_by_side: bool = True
    """A size they ask for is read as the piece's longer or shorter floor side
    - the larger or smaller of its two floor measurements, whatever column a
    merchant put each in - so any store's column habits give the same answer.
    Off, each measurement reads the column reviewed for store 50, as before."""

    @model_validator(mode="after")
    def _default_within_maximum(self) -> DiscoverySettings:
        if self.default_candidate_limit > self.max_candidate_limit:
            raise ValueError("discovery default_candidate_limit cannot exceed max_candidate_limit")
        return self


class SizeSettings(BaseModel):
    """How product sizes are read when no convention is known (the shape rule).

    A merchant may store a sofa's width in `length` or in `width`, so sizes are
    read convention-free: the longer floor side and the shorter. For a kind the
    store's own data shows to be long and shallow - one floor side at least
    `elongation_ratio` times the other in `long_and_shallow_share` of the
    pieces measured, over at least `min_measured` of them - the longer side is
    the width and the shorter the depth, in any store
    (docs/designer-led-shopping-plan.md, 4.2a).
    """

    elongation_ratio: Decimal = Field(default=Decimal("1.3"), gt=1)
    long_and_shallow_share: Decimal = Field(default=Decimal("0.95"), gt=0, le=1)
    min_measured: int = Field(default=8, ge=1)
    min_side_cm: Decimal = Field(default=Decimal("5"), gt=0)
    max_side_cm: Decimal = Field(default=Decimal("1200"), gt=0)
    """A floor side outside this range is a data slip - a value in metres
    recorded as centimetres, a height in a floor column - and is not read."""
    near_share: Decimal = Field(default=Decimal("0.25"), gt=0)
    close_share: Decimal = Field(default=Decimal("0.5"), gt=0)
    """A size within `near_share` of the one asked for ranks first, within
    `close_share` next - bands, so similarity still orders inside each."""
    similar_low: Decimal = Field(default=Decimal("0.85"), gt=0)
    similar_high: Decimal = Field(default=Decimal("1.15"), gt=0)
    """A size proportion between these is "similar" to the pick in words;
    below is "smaller", above "larger"."""
    fit_share: Decimal = Field(default=Decimal("0.03"), gt=0, lt=1)
    """A piece that goes in the pick - a mattress in a bed - is in the pick's
    size when its shorter floor side is within this share of the size the
    designer read off the pick: 180 matches 183, never 160."""


class PineconeSettings(BaseModel):
    """The text semantic index. Absent when semantic ranking is not configured.

    Deliberately small: only what M9 needs to reach one index and scope a query
    to one retailer. The index's own dimension and metric are read from the
    live index rather than restated here, so there is no second copy of a
    number that could disagree with the index itself.
    """

    api_key: SecretStr
    index_name: str = Field(min_length=1)

    namespace_template: str = "store-{store_id}"
    """Namespace scope, derived by application code from RetailerContext.

    A template rather than a literal so the convention is configuration. It is
    never built from a customer message, a model's output or a query parameter
    (CLAUDE.md 20.2).
    """

    @field_validator("namespace_template")
    @classmethod
    def _requires_store_id(cls, value: str) -> str:
        if "{store_id}" not in value:
            raise ValueError("pinecone namespace_template must contain '{store_id}'")
        return value

    def namespace_for(self, store_id: int) -> str:
        return self.namespace_template.format(store_id=store_id)


class StoreKnowledgeSettings(BaseModel):
    """The store's own documents, as the main platform indexed them.

    Absent when store knowledge is not configured: the agent then never asks
    for it and answers exactly as before. The platform writes these passages -
    delivery, returns, warranty, payment, contact details - into its own
    namespace per store; this service only reads them (CLAUDE.md 4, 16).

    Its own block rather than more fields on `PineconeSettings`: product
    ranking and store documents are different data in different namespaces,
    and either can be configured without the other.
    """

    api_key: SecretStr
    index_name: str = Field(min_length=1)

    namespace_template: str = "knowledge-store-{store_id}"
    """Apart from the product namespaces (`store-{store_id}`), so a product
    score never meets a passage. Derived from RetailerContext only, never from
    a customer message or a model's output (CLAUDE.md 20.2)."""

    top_k: int = Field(default=6, ge=1, le=20)
    """Passages read per question - enough for a policy split across pages,
    few enough that the reply is written from what is relevant."""

    min_score: float = Field(default=0.3, ge=0.0, le=1.0)
    """Below this a passage is not about the question, and is not shown to the
    reply at all; none left means the documents do not say."""

    max_passage_chars: int = Field(default=1500, ge=100, le=4000)

    covers_min_score: float = Field(default=0.4, ge=0.0, le=1.0)
    """How close a passage must be for the documents to count as covering a
    topic, so the assistant may offer it unasked: above `min_score`, since
    offering a policy the store never wrote is worse than not offering one it
    did. Measured on four stores' documents: real policies score 0.42 to 0.55,
    passages merely near a topic 0.35 at most."""

    topics_ttl_s: int = Field(default=600, ge=0, le=86_400)
    """How long a store's covered topics are kept before its documents are
    asked again: a policy uploaded now is offered within this long."""

    @field_validator("namespace_template")
    @classmethod
    def _requires_store_id(cls, value: str) -> str:
        if "{store_id}" not in value:
            raise ValueError("store_knowledge namespace_template must contain '{store_id}'")
        return value

    def namespace_for(self, store_id: int) -> str:
        return self.namespace_template.format(store_id=store_id)


class FurnitureFinderSettings(BaseModel):
    """Photo-based product finding, answered by the main platform's own finder.

    Absent when the finder is not configured. Three calls to Zory, each made
    as the shopper: the photo is uploaded into the shopper's own prefix, Zory's
    finder detects what is in it (as an inner step - the ai-agent session has
    already paid for the turn), and for a picked piece Zory's recommendations
    compare the piece's own pixels with every product photo in the store
    (CLAUDE.md 16). PostgreSQL still decides which matches this retailer sells.

    The shopper is whoever the widget token the gateway forwards names - a
    member, or an anonymous visitor. With no token, a local run signs in its
    own anonymous visitor per session on `local_widget_key`; every other
    environment refuses, so no deployment silently acts as someone else.
    """

    zory_base_url: str = Field(min_length=1)
    """The Zory API host, e.g. https://stageapi.zory.ai. No default: no
    environment's host belongs in the codebase (CLAUDE.md 31)."""

    stored_image_base_url: str = Field(min_length=1)
    """Where Zory keeps the copy of the photo its detector saw. Recommendations
    are cut from that copy, so the outlines and the pixels share one grid."""

    timeout_s: float = Field(default=240.0, gt=0)
    """Detection can take minutes on a cold start, and the customer waits."""

    step_type: str = Field(default="ai_agent", min_length=1, max_length=40)
    """Marks the detection as a step inside the ai-agent turn, which Zory does
    not charge again: the session the gateway opened has paid for it."""

    local_widget_key: str | None = Field(default=None, min_length=1, max_length=64)
    """The widget an anonymous local visitor signs in on (Product Discovery,
    `furniture-detection`). Used only when the environment is local."""

    local_origin: str | None = Field(
        default=None, pattern=r"^https?://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?$"
    )
    """The website a local visitor's calls name as `Origin`. The platform
    refuses widget calls from a website it has not approved (strict origins),
    and a missing one too - so with none, a local run's photos are refused.
    One of its Zory-hosted pages (e.g. https://stage.zory.ai) is approved for
    every store's widget. Used only with `local_widget_key`."""

    result_limit: int = Field(default=10, gt=0, le=50)
    """How many products one pick presents."""

    candidate_limit: int = Field(default=20, gt=0, le=200)
    """How many matches are asked of Zory before PostgreSQL decides which of
    them are still sellable here. Larger than `result_limit` so that matches
    this store no longer sells do not leave the customer with a short list."""

    min_confidence: float = Field(default=0.3, ge=0, lt=1)
    """Outlines the detector is less sure of are not offered."""

    max_objects: int = Field(default=12, gt=0, le=50)
    """At most this many pieces are offered on one photo, so the picture stays
    readable."""

    duplicate_overlap: float = Field(default=0.6, gt=0, le=1)
    """Two outlines overlapping more than this are one piece the detector
    labelled twice (a sofa and a 3-seater sofa); the surer one is kept."""

    min_short_side: int = Field(default=512, gt=0)
    """A smaller photo is enlarged until its shorter side reaches this: Zory
    refuses images under 500 pixels on either side."""

    max_upload_bytes: int = Field(default=40 * 1024 * 1024, gt=0)
    """A memory ceiling, not a rule about photos: the console shrinks a photo
    before sending it, so a customer never meets it."""
    min_image_side: int | None = Field(default=None, gt=0)
    """None accepts a photo of any size."""
    detection_max_side: int = Field(default=1600, gt=0)
    """Uploads are downscaled to this before they are sent; Zory keeps the
    copy it detects on, and every coordinate is in that copy's pixel space."""

    @model_validator(mode="after")
    def _candidates_cover_results(self) -> FurnitureFinderSettings:
        if self.candidate_limit < self.result_limit:
            raise ValueError("furniture_finder candidate_limit must be at least result_limit")
        return self


class StoreOrdersSettings(BaseModel):
    """A shopper's own orders after purchase, answered by the main platform.

    Absent when orders are not configured: Faysal then has no order tools and
    says so. Every call is made as the shopper - the widget session the gateway
    forwards with the turn - and the platform reads the order live from the
    store that session names, once the shopper has proved it is theirs. No
    local stand-in: a turn with no forwarded session cannot look an order up
    (CLAUDE.md 38).
    """

    zory_base_url: str = Field(min_length=1)
    """The Zory API host, e.g. https://stageapi.zory.ai. No default: no
    environment's host belongs in the codebase (CLAUDE.md 31)."""

    timeout_s: float = Field(default=20.0, gt=0)
    """The platform reads the store's own API on each call, so a lookup can
    take a few seconds; the shopper is waiting."""


class SpeechToTextSettings(BaseModel):
    """Voice input: a recording becomes text the customer can check and send.

    Absent when not configured: the microphone route refuses and nothing else
    changes. ElevenLabs Scribe answers it. The key may also be given as
    `ELEVENLABS_API_KEY`, the name ElevenLabs' own tooling uses.
    """

    api_key: SecretStr
    base_url: str = Field(default="https://api.elevenlabs.io", min_length=1)
    """ElevenLabs' API host. The same in every environment, like Salla's."""

    model_id: str = Field(default="scribe_v3", min_length=1, max_length=64)
    timeout_s: float = Field(default=60.0, gt=0, le=300)
    max_upload_bytes: int = Field(default=25 * 1024 * 1024, gt=0)
    """A memory ceiling for one recording: over an hour of browser audio.
    Recording itself has no time limit; the words come back whole at stop."""

    numbers_format: Literal["digits", "words"] = "digits"
    """"under 3000 riyals", not "under three thousand riyals": a budget the
    agent reads as a number."""


class FloorPlanSettings(BaseModel):
    """Reading a floor plan sent in the chat. Absent when not configured: a
    plan is then kept as an ordinary photo that is not a room.

    A vision model on the language-model provider's key (`llm.api_key`), asked
    only about a photo the room check said is not a room."""

    model: str = Field(min_length=1)
    """Reads small written sizes, so a capable vision model, not the room check's."""
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    """Set for a reasoning model, unset for one that rejects it."""
    timeout_s: float = Field(default=60.0, gt=0)
    """One reading. The customer is waiting on the message they sent it with."""


class VisualizationSettings(BaseModel):
    """Rendering a room package as an image. Absent when not configured.

    Two image models, each named here and nowhere in code (CLAUDE.md 31): the
    primary renders, and the other - when configured - is tried once if the
    primary fails. OpenAI uses the language-model provider's key
    (`llm.api_key`); Gemini has its own.

    Renders are not stored anywhere. The picture travels in the reply as a
    data URL and lives only on the customer's screen, like the rest of the
    conversation they are looking at.
    """

    primary: Literal["openai", "gemini"] = "openai"

    openai_model: str | None = Field(default=None, min_length=1)
    openai_quality: Literal["low", "medium", "high", "xhigh", "max", "auto"] = "medium"
    openai_size: str = Field(default="1536x1024", pattern=r"^\d{3,4}x\d{3,4}$")

    gemini_model: str | None = Field(default=None, min_length=1)
    gemini_api_key: SecretStr | None = None
    gemini_image_size: Literal["1K", "2K", "4K"] = "2K"
    gemini_aspect_ratio: str = Field(default="3:2", pattern=r"^\d{1,2}:\d{1,2}$")

    timeout_s: float = Field(default=180.0, gt=0)
    """One render. The slowest observed was ~50 s; this bounds a stuck call."""

    max_references: int = Field(default=14, ge=1, le=14)
    """Product photos sent with one render. 14 is Gemini's ceiling, and the
    same cap keeps the two providers' renders comparable."""

    reference_timeout_s: float = Field(default=15.0, gt=0)
    reference_max_bytes: int = Field(default=8 * 1024 * 1024, gt=0)

    jpeg_quality: int = Field(default=88, ge=50, le=95)
    """Used only when a model answers in another format: the picture travels
    inside the reply, so a multi-megabyte PNG is re-encoded rather than sent."""

    # ── the customer's own room photo ───────────────────────────────────────

    allowed_without_gateway: bool | None = None
    """Whether a request that came without the backend gateway's answer on who
    may draw (`ChatRequest.visualization`) may have a room drawn: the internal
    console and direct calls send none. Unset, it follows the environment -
    allowed everywhere the console runs (local, test, stage), refused on prod,
    where every request comes through the gateway (`Settings.draws_without_gateway`).
    A request that carries the gateway's answer always follows the answer."""

    room_check_model: str | None = Field(default=None, min_length=1)
    """A vision model that says whether an upload is a photo of a room, before
    anything is emptied or paid for. None turns room photos off: the uploads
    are refused as not configured."""
    room_check_reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    """Set for a reasoning model, unset for one that rejects it."""
    room_check_timeout_s: float = Field(default=30.0, gt=0)

    empty_room_primary: Literal["openai", "gemini"] = "gemini"
    """Which image model empties a room photo; the other, when configured, is
    tried once if it fails. Gemini by default: it keeps the customer's walls,
    floor and windows closest to the photo."""
    photo_edit_temperature: float | None = Field(default=0.15, ge=0, le=2)
    """Gemini's temperature when it edits the customer's photo. Low, because
    the room must come back as itself, not a reinterpretation of it."""

    room_photo_max_bytes: int = Field(default=40 * 1024 * 1024, gt=0)
    """A memory ceiling, not a rule about photos: the console shrinks a photo
    before sending it, so a customer never meets it."""
    room_photo_min_side: int | None = Field(default=None, gt=0)
    """None accepts a room photo of any size; a small one is scaled up
    (`room_photo_upscale_to`) instead of refused."""
    room_photo_max_side: int = Field(default=2048, gt=0)
    """Longer sides are scaled down before anything is sent: the image models
    work at about 2K, so more pixels would only cost upload time."""
    room_photo_upscale_to: int = Field(default=1024, gt=0)
    """A smaller room photo is scaled up until its longer side reaches this, so
    the emptied room and every render placed in it come back at a usable size."""

    @property
    def room_photos_enabled(self) -> bool:
        return self.room_check_model is not None

    @model_validator(mode="after")
    def _providers_are_usable(self) -> VisualizationSettings:
        if self.gemini_model is not None and self.gemini_api_key is None:
            raise ValueError("visualization gemini_model requires gemini_api_key")
        configured = {
            "openai": self.openai_model is not None,
            "gemini": self.gemini_model is not None,
        }
        if not configured[self.primary]:
            raise ValueError(f"visualization primary provider '{self.primary}' is not configured")
        return self


class TypeProfileSettings(BaseModel):
    """Profiles of live product types no reviewed file names, written by a
    model at runtime (`app/services/type_profiles.py`, CLAUDE.md 14.1).

    Kept in Redis for `ttl_s`, renewed at every vocabulary check that still
    finds the type live - so a type's profile stays the same while it is sold
    and leaves on its own `ttl_s` after its last product goes. A type with no
    profile gets one at a later check, at most `per_refresh` a check, never at
    startup; until then it has only its own name and family."""

    enabled: bool = True
    model: str | None = Field(default=None, min_length=1)
    """Absent: the platform's own model (`llm.model`)."""
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = "low"
    timeout_s: float = Field(default=45.0, gt=0, le=180)
    """One profile's model call; past it the type is tried again later."""
    ttl_s: int = Field(default=30 * 24 * 3600, ge=3600)
    """How long a profile outlives the last check that found its type live."""
    per_refresh: int = Field(default=12, ge=0, le=100)
    """New profiles written at most in one check; 0 writes none and only keeps
    those already written."""
    concurrency: int = Field(default=4, ge=1, le=16)
    retry_after_s: int = Field(default=3600, ge=60)
    """A type whose profile could not be written - or that another process is
    writing - is not tried again before this."""


class VocabularySettings(BaseModel):
    """The vocabulary, read from the database (CLAUDE.md 14.1).

    Read at startup and again every `refresh_every_s` while the service runs; a
    change is built and swapped in whole, so a new product type is found
    within minutes of the pipeline adding it. Each good read is saved as the
    last good copy: a database that cannot be read at startup is answered from
    it at once. Only with no copy is the database waited for, retried every
    `retry_every_s` for at most `startup_wait_s`, before startup fails."""

    refresh_every_s: float = Field(default=300.0, gt=0)
    startup_wait_s: float = Field(default=120.0, gt=0)
    retry_every_s: float = Field(default=5.0, gt=0)
    observed_types_max: int = Field(default=300, ge=0)
    """Product types read from the products beyond the tables, at most - a
    family and type the pipeline filed a product under because none of the
    families could hold it (`ObservedRow`). The most stocked come first; 0 reads
    none, and the vocabulary is the tables alone."""
    type_profiles: TypeProfileSettings = TypeProfileSettings()


class RoomFormSettings(BaseModel):
    """The room form's fixed choices (docs/room-form-plan.md). The same in
    every store - never worked out from its prices or catalog."""

    budget_amounts: tuple[int, ...] = Field(default=(5000, 10000, 15000, 20000), min_length=1)
    """The budget chips, in the store's currency."""
    max_looks: int = Field(default=6, ge=1, le=12)
    """How many of the store's looks are offered as chips."""


class ProductFormSettings(BaseModel):
    """Sara's product form (docs/product-form-plan.md). Its options, sizes and
    budget come from the store's own data; only how many options a question
    shows is set here."""

    max_options: int = Field(default=10, ge=2, le=20)


class CatalogSettings(BaseModel):
    """Browsing the store's catalog and rendering a room from what was picked.

    Browsing reads only PostgreSQL, so it is always available. Rendering a
    selection also needs `visualization`, and refuses without it.
    """

    page_size: int = Field(default=24, ge=1)
    max_page_size: int = Field(default=60, ge=1)
    max_query_chars: int = Field(default=80, ge=1)
    """A name search is a few words; anything longer is not a search."""

    max_products: int = Field(default=14, ge=1)
    """Distinct products in one selection. Each needs a reference photo, so
    the effective cap is never above `visualization.max_references` (see
    `Settings.effective_catalog`)."""

    max_quantity: int = Field(default=10, ge=1)
    """Units of one product: eight dining chairs is a room, forty is a hall."""

    min_room_side_m: float = Field(default=1.5, gt=0)
    max_room_side_m: float = Field(default=20.0, gt=0)

    crowded_floor_ratio: float = Field(default=0.6, gt=0, le=1)
    """Share of the floor furniture may cover before the room reads as
    crowded. Advisory only: the customer is warned, never stopped."""

    overview_ttl_s: int = Field(default=300, ge=0, le=3600)
    """How long the store's shelf summary (what it stocks, price ranges,
    colours, styles, seats) is reused before it is read again. The catalog is
    Django's and changes are not signalled, so this is how stale the summary
    may be. 0 switches the cache off."""

    shelf_few_max: int = Field(default=3, ge=1)
    shelf_some_max: int = Field(default=15, ge=2)
    """A kind with at most `shelf_few_max` products offers "few" to choose
    from, at most `shelf_some_max` "some", more "many" - how wide a choice
    the store shelf shows a designer, never said as a count."""

    @model_validator(mode="after")
    def _bounds_are_ordered(self) -> CatalogSettings:
        if self.page_size > self.max_page_size:
            raise ValueError("catalog page_size cannot exceed max_page_size")
        if self.min_room_side_m >= self.max_room_side_m:
            raise ValueError("catalog min_room_side_m must be below max_room_side_m")
        if self.shelf_few_max >= self.shelf_some_max:
            raise ValueError("catalog shelf_few_max must be below shelf_some_max")
        return self


class RelaxationSettings(BaseModel):
    """Policy for broadening a search that returned too little.

    Product policy, not code: every bound below is configuration, and no
    service carries a literal copy of it.
    """

    target_candidates: int = Field(default=5, ge=1)
    """Unique candidates that count as enough. At or above this, stop."""

    # Fractions of the ORIGINAL bound, never compounded. Capped at 20%: beyond
    # that the result stops resembling what the customer asked for.
    price_steps: tuple[Decimal, ...] = (Decimal("0.10"), Decimal("0.20"))

    seating_delta: int = Field(default=1, ge=1, le=1)
    """Seats of flexibility. V1 allows exactly one."""

    # Fractions of the ORIGINAL measurement, never compounded. Capped at 10%,
    # which is where the store-50 evidence stopped showing smooth growth; which
    # measurements may use these at all is a separate allowlist
    # (app/services/dimension_policy.py).
    dimension_steps: tuple[Decimal, ...] = (Decimal("0.05"), Decimal("0.10"))

    @model_validator(mode="after")
    def _check_price_steps(self) -> RelaxationSettings:
        if not self.price_steps:
            raise ValueError("relaxation price_steps must not be empty")
        if any(step <= 0 for step in self.price_steps):
            raise ValueError("relaxation price_steps must be positive")
        if list(self.price_steps) != sorted(set(self.price_steps)):
            raise ValueError("relaxation price_steps must be strictly increasing")
        if max(self.price_steps) > Decimal("0.20"):
            raise ValueError("relaxation price_steps may not exceed 0.20")
        return self

    @model_validator(mode="after")
    def _check_dimension_steps(self) -> RelaxationSettings:
        if not self.dimension_steps:
            raise ValueError("relaxation dimension_steps must not be empty")
        if any(step <= 0 for step in self.dimension_steps):
            raise ValueError("relaxation dimension_steps must be positive")
        if list(self.dimension_steps) != sorted(set(self.dimension_steps)):
            raise ValueError("relaxation dimension_steps must be strictly increasing")
        if max(self.dimension_steps) > Decimal("0.10"):
            raise ValueError("relaxation dimension_steps may not exceed 0.10")
        return self

    closest_size_steps: tuple[Decimal, ...] = (Decimal("0.20"), Decimal("0.35"), Decimal("0.50"))
    """When a customer's size finds nothing at all, the sizes this far either
    side of theirs, nearest band first, before any size (CLAUDE.md 13.5). A
    share of their own figure, never compounded."""

    @model_validator(mode="after")
    def _check_closest_size_steps(self) -> RelaxationSettings:
        steps = self.closest_size_steps
        if not steps or any(not Decimal(0) < step < Decimal(1) for step in steps):
            raise ValueError("relaxation closest_size_steps must be shares between 0 and 1")
        if list(steps) != sorted(set(steps)):
            raise ValueError("relaxation closest_size_steps must be strictly increasing")
        return self


CHEAPER_BUDGET_STEPS = (Decimal("0.10"), Decimal("0.20"), Decimal("0.30"))
"""The default for `customer_agent.cheaper_budget_steps`."""


class CustomerAgentSettings(BaseModel):
    """Runtime behaviour of the customer-facing commerce capabilities.

    Limits and switches the agents' tools keep - the cart, comparisons, likes,
    mixed sofa searches, Arabic replies, store support. What the agents ask or
    show is theirs to decide (CLAUDE.md 10); no flag scripts it.
    """

    cheaper_budget_steps: tuple[Decimal, ...] = CHEAPER_BUDGET_STEPS
    """How far below a product's price the budgets Sara asks with lie, when the
    customer calls it too expensive and names no figure: shares of the price,
    each rounded down to a round figure and offered only when something like it
    costs no more (`app/agents/tools/cheaper_budget.py`, simulator scenario 13)."""

    @field_validator("cheaper_budget_steps")
    @classmethod
    def _check_cheaper_budget_steps(cls, steps: tuple[Decimal, ...]) -> tuple[Decimal, ...]:
        if not steps or any(not 0 < step < 1 for step in steps):
            raise ValueError("customer_agent cheaper_budget_steps must be shares between 0 and 1")
        if list(steps) != sorted(set(steps)):
            raise ValueError("customer_agent cheaper_budget_steps must be strictly increasing")
        return steps

    comparison_max_products: int = Field(default=10, ge=2, le=20)
    """How many products one comparison may cover.

    The schema's own ceiling is twenty (`MAX_COMPARED_PRODUCTS`); this may
    choose less. The default matches the cart, so "compare my picks" always
    fits. Beyond it the comparison is refused rather than the extras silently
    dropped, and typed and tapped comparisons share the limit.
    """

    arabic_replies: bool = False
    """Answer a customer who writes Arabic in Arabic - the agents' replies, the
    card words and the fixed sentences - while everything the application
    reasons with stays English (docs/arabic-replies-plan.md).
    Off means English replies, exactly as before. Defaulted on in local and
    stage by `Settings`; an explicit value always wins."""

    support_agent: bool = False
    """The store's support channels for Faysal's `contact_store`: shown beneath
    his reply. Needs the platform's support columns on `core_store` (checked
    at startup); his documents need `store_knowledge`. Off by default:
    `contact_store` is refused (`support_unavailable`) and no channels are
    drawn."""

    support_handover: bool = False
    """Whether the store's support buttons can take the shopper's request: a
    button marked `handover` asks for their number or email, and the platform
    sends the request to the store's own WhatsApp or email. Needs
    `support_agent`. Off by default: each button is a plain link to the store,
    as before."""

    support_owner_fallback: bool = True
    """Where a store saved no support email or WhatsApp, its owner's - the email
    and phone given when their account was created - are the store's support.
    Never a contact from the store's documents, which nobody checked. A phone
    without its country code is left out. Off: only the store's own."""

    designer_led_buttons: bool = True
    """The ♡ Like button on every card - a silent liked list, kept apart from the
    cart (CLAUDE.md 10.2). Off, a tapped like is refused by the picks endpoint;
    the agents' `like_product` and `more_like_this` tools are not affected."""

    fit_after_pick: bool = True
    """The scripted decision schema's fit-after-pick fields
    (`with_fit_after_pick`). Off, they are left out."""

    mixed_types: bool = True
    """A customer's search for a type also shows the types reviewed to stand
    beside it (`seating_v1.yaml`, `shown_with`) - sofa sets and sectional
    sofas mixed into a page of sofas; "just sofas" keeps to the one type, and
    so does a size, which those types' listings cannot answer. Each card's
    kind is in the facts, so the reply names each by its own type. Off, a sofa
    search shows sofas only."""

    max_picks: int = Field(default=100, ge=2, le=200)
    """How many products the cart keeps - the picks tray became the cart
    (CLAUDE.md 36); how many of each is `cart_max_quantity`. Past this, a tap
    asks them to remove one first, and an agent's add is refused (`cart_full`).
    A whole room or a seating combination is added whole, even past it."""

    cart_max_quantity: int = Field(default=20, ge=1, le=100)
    """How many of one product the cart takes - at most the schema's ceiling,
    `MAX_CART_QUANTITY`."""

    max_likes: int = Field(default=20, ge=2, le=50)
    """How many products the liked list keeps. Past this the oldest like is
    let go: a like is a taste signal, not a commitment to keep."""

    search_fetch: int = Field(default=9, ge=1, le=50)
    """How many products a list shown a few at a time finds (every
    agent's `search_products` and its pages, more like this, a kind's page after
    a pick, a room piece's options): shown `search_shown_first` at a time,
    Show more revealing the rest (docs/show-more-plan.md). Never filled up by
    widening: relaxation's target is its own (`relaxation.target_candidates`)."""

    search_shown_first: int = Field(default=3, ge=1, le=50)
    """How many of a chat search's cards show first, and how many more each
    Show more reveals. At most `search_fetch`."""

    presentation_limit: int | None = Field(default=None, ge=1)
    """How many products one turn shows, applied only after ranking.

    Absent means the search pipeline is not configured - the same way an
    absent `embedding_model` means semantic ranking is not. It is **not** a
    product default: no number has been approved, and one invented here would
    quietly decide how many options a customer gets to see.

    Deliberately unrelated to `discovery.max_candidate_limit`. The pool this
    selects from is unbounded, so that ceiling bounds nothing here.
    """

    @model_validator(mode="after")
    def _search_shows_what_it_finds(self) -> CustomerAgentSettings:
        """A chat search cannot show more first than it finds."""
        if self.search_shown_first > self.search_fetch:
            raise ValueError("customer_agent search_shown_first cannot exceed search_fetch")
        return self


class AgentRoleSettings(BaseModel):
    """One agent's own model, and its own reasoning effort when one is set.

    Absent means that agent is not configured; nothing falls back to another
    agent's model (CLAUDE.md 31).
    """

    model: str | None = Field(default=None, min_length=1)
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = None
    """Unset, it spends what `llm.reasoning_effort` does; "none" sends no
    effort at all, for a model that takes none."""
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    """Sent only when set here: `llm.temperature` is never inherited, because
    a reasoning model refuses one."""
    wording_reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = None
    """For the call that only says what was done, once a room built this turn
    has had its fixes: designing and checking it keep `reasoning_effort`.
    None (the default) spends the same effort on the wording as on the design:
    at low, the wording repeated the work behind the room to the customer."""


class AgentsSettings(BaseModel):
    """The supervisor and the four agents it delegates a turn to.

    Each is its own model with its own tools; the bounds keep one turn's cost
    known in advance whatever the agents decide.
    """

    supervisor: AgentRoleSettings = AgentRoleSettings()
    sara: AgentRoleSettings = AgentRoleSettings()
    nora: AgentRoleSettings = AgentRoleSettings()
    salman: AgentRoleSettings = AgentRoleSettings()
    faysal: AgentRoleSettings = AgentRoleSettings()

    max_hops: int = Field(default=3, ge=1, le=6)
    """How many agents the supervisor may hand one turn to."""

    max_model_calls: int = Field(default=12, ge=2, le=20)
    """Every model call in one turn - the supervisor's and every agent's."""

    max_tool_calls: int = Field(default=10, ge=1, le=20)
    """Tools one agent may run in one hop, `respond` and `hand_back` excepted."""

    share_upgrade_similarity_margin: float = Field(default=0.02, ge=0, le=1)
    """A room piece moves up to a dearer product of the same standing only when
    its look is this close to the best match's (similarity difference). 0 means
    only an equally close look; larger trades a little look for premium."""

    bargain_lift_quantile: float | None = Field(default=0.25, gt=0, lt=0.5)
    """A finishing piece whose product is among this cheapest share of its
    search's products (in this store) is a bargain-bin pick; with budget left
    it is lifted to a normal one. None switches the lift off."""

    bargain_lift_similarity_margin: float = Field(default=0.06, ge=0, le=1)
    """How far below the best look a lifted finishing piece's look may be."""

    cross_sell_plan_ttl_s: int = Field(default=604800, ge=0, le=2592000)
    """How long Nora's plan for what goes with a product is kept for reuse by
    the next shopper who picks it on its own (CLAUDE.md 10.3). 0 keeps none,
    so every cross-sell asks her again."""

    room_search_concurrency: int = Field(default=3, ge=1, le=8)
    """How many of a room's pieces are searched at once: one on the request's
    own session, the rest each on a session of its own. 1 searches them one
    after another. A room being built holds this many connections, so this
    times the rooms built at once, with every other request's one, must stay
    within the database pool (`db.pool_size` + `db.max_overflow`); past it a
    search waits `db.pool_timeout_s`, then the room is "catalog unavailable"."""

    turn_deadline_s: float = Field(default=40.0, gt=0)
    """The whole agent turn, reply included; past it the turn ends on the fixed
    fallback with nothing changed (CLAUDE.md 21.1)."""

    work_deadline_s: float = Field(default=28.0, gt=0)
    """The agents' working time within the turn. Past it the work stops where
    it stands - every finished tool's change kept - and the agent who was
    working says what was done and what was not, in the time left before
    `turn_deadline_s`."""

    room_work_deadline_s: float = Field(default=110.0, gt=0)
    room_turn_deadline_s: float = Field(default=140.0, gt=0)
    """The same two limits for a turn in which Nora designs a whole room - one
    long careful step, shown complete in one reply. Every other turn keeps the
    short ones. Clients and the gateway in front must wait longer than
    `room_turn_deadline_s`."""

    @model_validator(mode="after")
    def _work_leaves_time_to_reply(self) -> Self:
        if self.work_deadline_s >= self.turn_deadline_s:
            raise ValueError("work_deadline_s must leave time to reply before turn_deadline_s")
        if self.room_work_deadline_s >= self.room_turn_deadline_s:
            raise ValueError(
                "room_work_deadline_s must leave time to reply before room_turn_deadline_s"
            )
        if self.room_work_deadline_s < self.work_deadline_s:
            raise ValueError("a room's working time is never shorter than any turn's")
        return self

    history_messages: int = Field(default=40, ge=0, le=40)
    """How many earlier messages each agent reads, after the summary of
    those before them (`session.summary`)."""

    use_responses_api: bool = True
    """Whether the chat models call the Responses API rather than chat
    completions. On by default: a reasoning model (gpt-5 and later) takes
    function tools with a reasoning effort only there. Off suits a
    non-reasoning model on chat completions."""


DEFAULT_DISCOUNT_MAX_SHARE = 0.9
"""The default largest reduction believed - one definition, so a service built
without settings (a test, a renderer that shows no prices) agrees with the
configured default."""

DEFAULT_RATING_PRIOR_REVIEWS = 3
"""m in the weighted rating (R*v + C*m) / (v + m): the reviews a product is
treated as already having at the store's average, so one review cannot win."""


class ProductDataSettings(BaseModel):
    """How the store's product data reaches an agent: descriptions, reviews and
    a reduced price. One set for every store; each store's own data fills it."""

    description_max_chars: int = Field(default=1500, ge=100, le=4000)
    """A description is the store's long text, often shared boilerplate: cut at
    a word to this many characters before an agent reads it. Long enough for the
    specifications most stores list after their opening marketing text."""

    reviews_max_shown: int = Field(default=3, ge=1, le=10)
    """Reviews with text an agent is given for one product: verified buyers
    first, then the newest."""

    reviews_max_chars: int = Field(default=400, ge=50, le=2000)
    """Each review's text is cut at a word to this many characters."""

    discount_max_share: float = Field(default=DEFAULT_DISCOUNT_MAX_SHARE, gt=0, le=1)
    """A reduction larger than this share of the old price is not believed: an
    old price that far above the current one is a data error, not a sale."""

    rating_prior_reviews: int = Field(default=DEFAULT_RATING_PRIOR_REVIEWS, ge=1, le=50)
    """m in the weighted rating used to order "best rated": a product's own
    rating counts half once it has m reviews. The store's average rating is the
    other half, worked out from that store's own rated products."""

    best_sellers_enabled: bool = True
    """Whether "best sellers" can be asked for at all - a store may not want its
    sales to shape answers. Off: the sort and the tool both answer nothing."""

    best_sellers_min_sold: int = Field(default=5, ge=1)
    """Sold at least this many to be a best seller: one lucky sale never is."""

    best_sellers_top_share: float = Field(default=0.10, gt=0, le=1)
    """Within the top share of its kind's products that have sold, in its store
    (rounded up, so at least one)."""

    best_sellers_max_per_kind: int = Field(default=10, ge=1)
    """At most this many best sellers per kind, so the label stays special."""

    features_enabled: bool | None = None
    """Whether the features the product-data pipeline finds on products - a
    sofa's shape, a bed's headboard - are searched, asked about and said
    (CLAUDE.md 39). Unset: on by itself while the platform's tables hold any and
    this service may read them, checked at every vocabulary read - so either side
    can be deployed first and nothing needs switching. True: startup refuses
    without the tables. False: none of it is read, and everything runs as it
    did."""


class HealthSettings(BaseModel):
    """How the public health check (`GET /v1/health`) probes outside services.

    Their results are kept for `outside_cache_s`, so a monitor polling a public
    URL never becomes a stream of provider calls - but only for
    `outside_down_cache_s` once a service is down, so one slow first connection
    or a blip clears in seconds rather than reading as an outage for a minute.
    A probe that has not answered within `outside_timeout_s` counts as down.
    """

    outside_cache_s: float = Field(default=60.0, gt=0)
    outside_down_cache_s: float = Field(default=10.0, gt=0)
    # A fresh connection after idle measured 1-4 s to the model provider and
    # Pinecone, and above 5 s during a network slowdown (2026-11-12): 5 s
    # reported healthy services as down.
    outside_timeout_s: float = Field(default=10.0, gt=0)


class ObservabilitySettings(BaseModel):
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"
    trace_header: str = "X-Request-ID"


class LangSmithSettings(BaseModel):
    """LangSmith tracing (docs/langsmith.md): each turn as a tree of steps in
    LangSmith's web app. On only once a key is given; `enabled=false` turns it
    off with the key kept.

    What is sent is fixed in code (`app/observability/tracing.py`), whatever is
    set here: each step's name, timing, model and tokens, an error's type, and
    the turn's store, session, trace id, environment and prompt version - never
    a word of the conversation, a prompt, a tool's arguments or results, or an
    error's message (CLAUDE.md 22)."""

    enabled: bool = True
    api_key: SecretStr | None = None
    project: str | None = Field(default=None, min_length=1, max_length=100)
    """The LangSmith project the traces go to. Unset, `zory-agent-<environment>`,
    so each environment's turns are kept apart."""
    endpoint: str = Field(default="https://api.smith.langchain.com", pattern=r"^https://")
    """LangSmith's API in the region the account was made in. The EU's is
    `https://eu.api.smith.langchain.com`."""
    sampling_rate: float = Field(default=1.0, ge=0, le=1)
    """The share of turns traced: 1 is every turn."""
    flush_timeout_s: float = Field(default=5.0, gt=0, le=60)
    """At shutdown, how long traces not yet sent are waited for."""

    @property
    def active(self) -> bool:
        return self.enabled and self.api_key is not None


class AwsSettings(BaseModel):
    """Where stage/prod secret material is read from."""

    region: str = "me-south-1"
    secret_name: str = ""


class SallaSettings(BaseModel):
    """Salla's public storefront API, asked before a product goes in the cart
    of a store that sells on Salla (CLAUDE.md 36): is it this store's, is it in
    stock, and how many may one order take. Keyless - the store is named by
    its Salla id. A product Salla could not confirm is not put in the cart: the
    widget cannot take it back out when Salla's own cart refuses it."""

    check_cart: bool = True
    """Off, the cart takes any catalogue product, as before."""

    storefront_url: str = "https://api.salla.dev/store/v1"
    timeout_s: float = Field(default=4.0, gt=0, le=20)
    retries: int = Field(default=2, ge=0, le=3)
    """Asked again this many times after a timeout, a dropped connection, or
    Salla saying it is busy or failing (429, 5xx) - a passing hiccup must not
    decide what goes in a cart."""

    retry_backoff_s: float = Field(default=0.25, ge=0, le=2)
    """The pause before the first retry; each later one waits that much longer."""

    refuse_unconfirmed: bool = True
    """A product Salla could not confirm, even after the retries, stays out of
    the cart and the reply says it could not be checked. Off, it goes in as
    before - and may then be missing from the store's own cart."""
    cache_ttl_s: int = Field(default=60, ge=0, le=3600)
    """How long one product's answer is reused. Stock moves slowly; a turn
    adding a room asks once per piece."""

    mirror_store_cart: bool = True
    """When the widget sends the store's own cart with a message
    (`ChatRequest.store_cart`), our cart is made to match it before the turn:
    what the shopper removed or changed on Salla's own cart page is seen.
    Off, what the widget sends is ignored and our cart stays our own record."""


class ShopperPreferencesSettings(BaseModel):
    """A verified shopper's preferences, kept by Zory and carried across
    stores (`services/cross_store_preferences.py`, docs/cross-store-preferences.md).

    On by default, needing no setting of its own: it uses the platform host the
    finder uses. A new chat reads the shopper's preferences with their
    forwarded widget token; what a turn changes waits in Redis and is saved for
    many shoppers at once. Where the platform has no such routes yet, every call
    is refused, logged, and the chat goes on with this store's own memory.
    `enabled=false` switches it off.
    """

    enabled: bool = True
    zory_base_url: str | None = Field(default=None, min_length=1)
    """The Zory API host. None uses `furniture_finder.zory_base_url`: the
    same platform, so one setting is enough."""
    timeout_s: float = Field(default=3.0, gt=0, le=30)
    """A new chat waits for its read at most this long; past it the chat goes
    on with this store's own memory."""
    flush_every_s: int = Field(default=300, ge=10, le=3600)
    """How long a change waits in Redis at most before it is saved."""
    flush_at_pending: int = Field(default=500, ge=1, le=500)
    """Saved sooner once this many shoppers are waiting - and never more
    than this many in one request (the platform takes at most 500)."""
    check_every_s: float = Field(default=10.0, gt=0, le=300)
    """How often the waiting count is looked at."""
    pending_ttl_s: int = Field(default=7 * 24 * 3600, ge=3600)
    """A change the platform never took is given up after this long."""
    flush_timeout_s: float = Field(default=20.0, gt=0, le=120)
    """One save of many shoppers waits for the platform at most this long."""
    retry_read_after_s: int = Field(default=60, ge=0, le=3600)
    """A read or forget the platform did not answer is asked again on a later
    turn, at most this often - nothing is saved until it is answered."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="forbid",
        # A validation error never echoes its input: the input holds every
        # credential, and a startup error is printed and logged (CLAUDE.md 20.5).
        hide_input_in_errors=True,
    )

    environment: Environment = Environment.LOCAL
    service_name: str = "zory-agent"

    db: DatabaseSettings
    redis: RedisSettings
    api: ApiSettings = ApiSettings()
    session: SessionSettings = SessionSettings()
    llm: LLMSettings
    customer_agent: CustomerAgentSettings = CustomerAgentSettings()
    agents: AgentsSettings = AgentsSettings()
    discovery: DiscoverySettings = DiscoverySettings()
    size: SizeSettings = SizeSettings()
    relaxation: RelaxationSettings = RelaxationSettings()
    # Optional on purpose: semantic ranking is an enhancement, so the service
    # starts and serves deterministic results with no Pinecone configured at
    # all. Absence is the "semantic ranking off" state, not a startup failure.
    pinecone: PineconeSettings | None = None
    # Optional for the same reason: without it the finder routes refuse and
    # everything else is unaffected.
    furniture_finder: FurnitureFinderSettings | None = None
    # Off by default: a verified shopper's preferences carried across stores.
    shopper_preferences: ShopperPreferencesSettings = ShopperPreferencesSettings()
    # And again: without it the agent never looks in the store's documents.
    store_knowledge: StoreKnowledgeSettings | None = None
    # And again: without it Faysal has no order tools and says orders are not
    # available here.
    store_orders: StoreOrdersSettings | None = None
    # And again: without it the Visualize route refuses and nothing else changes.
    visualization: VisualizationSettings | None = None
    # And again: without it the microphone route refuses and nothing else changes.
    speech_to_text: SpeechToTextSettings | None = None
    # And again: without it a floor plan is kept as an ordinary photo.
    floor_plan: FloorPlanSettings | None = None
    catalog: CatalogSettings = CatalogSettings()
    room_form: RoomFormSettings = RoomFormSettings()
    product_form: ProductFormSettings = ProductFormSettings()
    vocabulary: VocabularySettings = VocabularySettings()
    products: ProductDataSettings = ProductDataSettings()
    salla: SallaSettings = SallaSettings()
    observability: ObservabilitySettings = ObservabilitySettings()
    langsmith: LangSmithSettings = LangSmithSettings()
    health: HealthSettings = HealthSettings()
    aws: AwsSettings = AwsSettings()

    azure_openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AZURE_KEY_VARIABLE
    )
    azure_openai_endpoint: str | None = Field(
        default=None, validation_alias=AZURE_ENDPOINT_VARIABLE
    )
    """Azure OpenAI, under the names Azure's own tooling uses. Both set: every
    model call goes to Azure (`_azure_openai`). Neither: OpenAI, as before."""

    elevenlabs_api_key: SecretStr | None = Field(
        default=None, validation_alias=ELEVENLABS_KEY_VARIABLE
    )
    """ElevenLabs' key under its own name. Set: voice input is on
    (`_elevenlabs_speech_to_text`) unless `speech_to_text` names its own key."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Environment variables outrank Secrets Manager so an operator can
        # break-glass override a single value without editing the secret.
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            AwsSecretsManagerSource(settings_cls),
            file_secret_settings,
        )

    @field_validator("azure_openai_api_key", "azure_openai_endpoint", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        """`AZURE_OPENAI_ENDPOINT=` as `.env.example` ships it means "not set",
        not "set to nothing"."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="before")
    @classmethod
    def _azure_openai(cls, data: Any) -> Any:
        """Azure's key and endpoint become the LLM's, when both are given.

        Done before validation so `llm.api_key` need not also be set. An
        explicit `llm.base_url` wins: it is the more specific instruction.
        Raises nothing here - an error raised before validation would echo
        the raw input, secrets included; `_azure_openai_complete` reports a
        half-configured pair afterwards.
        """
        if not isinstance(data, dict):
            return data
        values = {str(k).lower(): v for k, v in data.items()}
        key = values.get(AZURE_KEY_VARIABLE.lower()) or values.get("azure_openai_api_key")
        endpoint = values.get(AZURE_ENDPOINT_VARIABLE.lower()) or values.get(
            "azure_openai_endpoint"
        )
        if not key or not endpoint:
            return data
        llm = data.get("llm")
        llm = dict(llm) if isinstance(llm, dict) else {}
        if llm.get("base_url"):
            return data
        try:
            base = azure_v1_base(str(endpoint))
        except ValueError:
            return data  # reported by `_azure_openai_complete`, without the value
        llm["api_key"] = key
        llm["base_url"] = base
        return {**data, "llm": llm}

    @model_validator(mode="before")
    @classmethod
    def _elevenlabs_speech_to_text(cls, data: Any) -> Any:
        """`ELEVENLABS_API_KEY` alone turns voice input on with its defaults.

        Done before validation, like Azure's key, so `speech_to_text` need not
        also name it. A key given inside `speech_to_text` wins.
        """
        if not isinstance(data, dict):
            return data
        values = {str(k).lower(): v for k, v in data.items()}
        key = values.get(ELEVENLABS_KEY_VARIABLE.lower())
        if not key:
            return data
        group = data.get("speech_to_text")
        group = dict(group) if isinstance(group, dict) else {}
        if group.get("api_key"):
            return data
        return {**data, "speech_to_text": {**group, "api_key": key}}

    @model_validator(mode="after")
    def _azure_openai_complete(self) -> Settings:
        """Half an Azure configuration is a mistake, not a choice: fail at
        startup by variable name, never by value."""
        given = (self.azure_openai_api_key is not None, self.azure_openai_endpoint is not None)
        if any(given) and not all(given):
            raise ValueError(
                f"set both {AZURE_KEY_VARIABLE} and {AZURE_ENDPOINT_VARIABLE}, or neither"
            )
        if self.azure_openai_endpoint is not None:
            azure_v1_base(self.azure_openai_endpoint)
        return self

    @model_validator(mode="after")
    def _target_fits_discovery_limit(self) -> Settings:
        """A target discovery could never return would relax forever."""
        if self.relaxation.target_candidates > self.discovery.max_candidate_limit:
            raise ValueError(
                "relaxation target_candidates cannot exceed discovery max_candidate_limit"
            )
        return self

    @model_validator(mode="after")
    def _arabic_replies_by_environment(self) -> Settings:
        """Arabic replies are on by default in local and stage, off in test and
        prod until reviewed there; an explicit setting always wins."""
        if (
            self.environment in (Environment.LOCAL, Environment.STAGE)
            and "arabic_replies" not in self.customer_agent.model_fields_set
        ):
            self.customer_agent = self.customer_agent.model_copy(update={"arabic_replies": True})
        return self

    def effective_catalog(self) -> CatalogSettings:
        """Catalog settings with the selection capped at what one render can
        take a photo of. A piece beyond it would be drawn from words alone,
        and look it - so the cap follows `visualization.max_references`
        rather than failing startup when only one of the two is lowered."""
        if self.visualization is None:
            return self.catalog
        cap = min(self.catalog.max_products, self.visualization.max_references)
        return self.catalog.model_copy(update={"max_products": cap})

    @property
    def draws_without_gateway(self) -> bool:
        """Whether a request with no gateway answer on drawing may draw
        (`VisualizationSettings.allowed_without_gateway`)."""
        if self.visualization is None:
            return False
        if self.visualization.allowed_without_gateway is not None:
            return self.visualization.allowed_without_gateway
        # The console runs locally and on stage with no gateway in front of it;
        # prod is reached only through the gateway, which always answers.
        return self.environment is not Environment.PROD

    def redacted(self) -> dict[str, Any]:
        """A summary safe to emit at startup: no secret ever renders (22)."""
        return {
            "environment": str(self.environment),
            "semantic_ranking_configured": self.pinecone is not None,
            "pinecone_index": self.pinecone.index_name if self.pinecone else None,
            "store_knowledge_configured": self.store_knowledge is not None,
            "store_knowledge_index": (
                self.store_knowledge.index_name if self.store_knowledge else None
            ),
            "embedding_model": self.llm.embedding_model,
            "service_name": self.service_name,
            "api_prefix": self.api.prefix,
            "docs_enabled": self.api.enable_docs,
            "log_level": self.observability.log_level,
            "log_format": self.observability.log_format,
            "db_pool_size": self.db.pool_size,
            "db_max_overflow": self.db.max_overflow,
            "db_read_only": self.db.read_only,
            "discovery_default_limit": self.discovery.default_candidate_limit,
            "discovery_max_limit": self.discovery.max_candidate_limit,
            "llm_model": self.llm.model,
            # The host only: which provider every model call goes to.
            "llm_endpoint": urlsplit(self.llm.base_url).netloc if self.llm.base_url else "openai",
            "relaxation_target_candidates": self.relaxation.target_candidates,
            "comparison_max_products": self.customer_agent.comparison_max_products,
            "presentation_configured": self.customer_agent.presentation_limit is not None,
            # Booleans, never the identifiers: an operator needs to know
            # whether a capability is configured, not which model serves it.
            "agents_configured": all(
                getattr(self.agents, name).model is not None
                for name in ("supervisor", "sara", "nora", "salman", "faysal")
            ),
            "furniture_finder_configured": self.furniture_finder is not None,
            "furniture_finder_upstream": (
                self.furniture_finder.zory_base_url if self.furniture_finder else None
            ),
            "visualization_configured": self.visualization is not None,
            "store_orders_configured": self.store_orders is not None,
            "store_orders_upstream": (
                self.store_orders.zory_base_url if self.store_orders else None
            ),
            "langsmith_tracing": self.langsmith.active,
        }


class AwsSecretsManagerSource(PydanticBaseSettingsSource):
    """Hydrate secret material from AWS Secrets Manager in stage/prod.

    The secret holds JSON shaped like the settings tree, e.g.
    ``{"db": {"dsn": "..."}, "redis": {"url": "..."}}``. Returns an empty
    mapping (and imports nothing) in every other environment, so local and test
    runs have no AWS dependency at all.
    """

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        # Unused: this source supplies the whole mapping via __call__.
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        raw_env = os.environ.get(f"{ENV_PREFIX}ENVIRONMENT", Environment.LOCAL.value)
        try:
            environment = Environment(raw_env.strip().lower())
        except ValueError:
            return {}
        if not environment.uses_secrets_manager:
            return {}

        secret_name = os.environ.get(f"{ENV_PREFIX}AWS__SECRET_NAME", "")
        if not secret_name:
            return {}
        region = os.environ.get(f"{ENV_PREFIX}AWS__REGION", "me-south-1")

        import boto3  # type: ignore[import-untyped]  # lazy: never loaded outside stage/prod

        client = boto3.client("secretsmanager", region_name=region)
        payload = client.get_secret_value(SecretId=secret_name)["SecretString"]
        parsed: dict[str, Any] = json.loads(payload)
        return parsed


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """The process-wide settings singleton."""
    return Settings()
