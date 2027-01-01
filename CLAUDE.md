# ZORY AI Commerce Agent - V1 Engineering Instructions

This file is the implementation contract for Claude Code when working on the ZORY AI Commerce Agent V1.

The goal is not to produce the shortest implementation. Build the system as a senior backend/AI engineer would: explicit boundaries, typed contracts, deterministic business logic, safe tool access, configurable runtime behavior, strong tenant/store scoping, testability, observability, and clean failure modes.

Do not trade architecture quality for speed unless the user explicitly asks for a temporary prototype.

---

## 1. Product Context

ZORY is an AI commerce and interior-design agent embedded in furniture-retailer experiences.

V1 must support two primary journeys:

1. Single-product discovery
2. Whole-room furnishing/design using products from the active retailer's catalog

The customer sees one conversation, answered by a team of agents (section 17):
a supervisor that delegates each turn, and four tool-calling agents - Sara
(shopping), Nora (interior design), Salman (sales) and Faysal (store support) -
each its own model with its own tools, sharing one memory. Nora is the
interior designer: the design judgement - what goes, where it stands, what a
room holds - is hers, written as checked tool arguments (there is no separate
design model).

Facts, scope and money stay in deterministic services the agents reach only
through typed tools. Do not add an agent where a tool would do.

---

## 2. V1 Scope

Implement or prepare for the following V1 components:

- FastAPI application
- Customer / Commerce Agent
- Interior Design Agent
- LangGraph orchestration
- Redis short-term session state
- Retailer/store context
- Catalog capability service
- Commerce taxonomy registry and deterministic taxonomy validation
- Product discovery service
- PostgreSQL structured filtering
- Pinecone semantic retrieval/ranking when needed
- Constraint classification and controlled relaxation
- Ranking service
- Comparison service
- Whole-room furnishing planner
- Budget allocation / bundle optimization
- Guardrail and policy layer
- Structured logging, tracing, metrics-ready instrumentation
- Unit, integration, and agent evaluation tests

Explicitly out of scope for initial V1 unless requested later:

- Authentication and authorization
- Long-term user memory
- S3/raw conversation archive
- WhatsApp
- Voice
- Checkout/payment integration (the cart is in - section 36)
- Visualization/image-generation pipeline
- Furniture Finder / image similarity UX expansion
- Full customer identity/profile system

Design boundaries so these can be added later without rewriting core services.

---

## 3. Non-Negotiable Engineering Principles

### 3.1 Do not hardcode runtime configuration

Infrastructure and runtime behavior must come from validated settings/environment configuration.

Use `pydantic-settings` for configuration loading and validation.

Examples that must be configurable:

- database URL and pool settings
- Redis URL and TTLs
- OpenAI API key
- model names
- model timeouts/retries
- Pinecone API key/index/namespace configuration
- candidate limits
- semantic top-k
- semantic-score thresholds
- relaxation thresholds
- relaxation budget percentages
- request/message limits
- feature flags
- logging level
- API prefix
- environment name

Do not scatter `os.getenv()` calls throughout the codebase. Centralize settings.

Large domain data such as taxonomy definitions, retailer catalogs, or per-retailer product availability does not belong in environment variables. Store it in the database or a versioned domain configuration source. Environment variables configure the application; they are not a substitute for domain data.

### 3.2 No business logic in FastAPI routes

Routes should only:

- validate transport-level input
- resolve dependencies/context
- call application/orchestration services
- map output to API responses

Do not put search, ranking, prompt, retailer, guardrail, or agent logic in route handlers.

### 3.3 LLMs reason; services establish facts

LLMs may decide what should happen next.

They must not be the source of truth for:

- product existence
- price
- dimensions
- store ownership
- category availability
- catalog facts
- product URLs/images
- exact compatibility rules that can be validated deterministically
- which commerce taxonomy values exist

Facts must come from repositories/services/tools.

The division of responsibility across the whole system is:

```text
THE LLM UNDERSTANDS THE CUSTOMER'S LANGUAGE.
THE TAXONOMY REGISTRY DEFINES WHAT VALUES ARE ALLOWED.
SERVICES / DATABASE DEFINE WHAT FACTS AND PRODUCTS ACTUALLY EXIST.
```

An LLM may interpret what a customer means. It may never decide what a valid
category is, and it may never decide what the catalog contains.

### 3.4 Agents never receive unrestricted database access

Never expose arbitrary SQL execution as an agent tool.

Agents call typed domain tools such as:

- search_products
- compare_products
- get_catalog_capabilities
- get_product
- design_room

Repositories own SQL.

### 3.5 No free-form agent-to-agent conversations

The agents reach the Interior Design Agent only through typed tools, never in
free text to one another, and hand turns to each other only with a typed reason
(17.1).

The Interior Design Agent returns structured outputs that the tools and domain
services consume.

### 3.6 Prefer deterministic services over agent reasoning

The following should be normal Python services unless there is a clear reason otherwise:

- taxonomy resolution
- product search
- filtering
- controlled constraint relaxation
- ranking
- comparison
- catalog capability lookup
- budget calculations
- bundle optimization
- retailer/store scoping
- output allowlisting
- guardrails

### 3.7 Avoid premature microservices

The V1 agent backend is a standalone FastAPI service, but its internal components should be modules/services inside one deployable application unless a component has a real independent scaling or lifecycle requirement.

---

## 4. Existing System Boundary

ZORY already has an existing Django/DRF backend and PostgreSQL product catalog.

The new AI Agent service is a separate FastAPI service.

The Django system remains the owner of the existing product/catalog schema and catalog writes unless explicitly changed later.

The FastAPI Agent service should treat the current product catalog as read-oriented application data.

Do not let the FastAPI service start owning migrations for Django-owned tables such as `core_product` without an explicit architectural decision.

If existing catalog columns must be added, confirm which repository owns the Django model/migration and make the change there. Do not silently create competing Alembic migrations against the same table.

---

## 5. Current Product Data

The currently visible `core_product` data includes:

- `id`
- `uuid`
- `name_arabic`
- `name_english`
- `price_amount`
- `price_unit`
- `image_url`
- `product_url`
- `is_active`
- `store_id`
- `category`
- `pinecone_id`
- `file_id`
- `time_created`
- `time_updated`
- `detection`
- `dimension_unit`
- `length`
- `width`
- `product_color`
- `two_d_icon`
- `height`
- `three_d_model`
- `main_color`
- `secondary_colors`
- `styles`
- `salla_product_id`
- `room_types`
- `style_tags`

Before implementing repositories/models, inspect the real database/model definitions and confirm exact SQL types, nullability, indexes, relationships, and semantics. Do not infer types from names or screenshots.

`material` is provided by Django on `core_product` (see section 6), with the other
product data its Salla import fills: `description`, `description_english`,
`regular_price`, `rating`, `review_count`, `reviews_json`, `sold_quantity`,
`weight_kg`, `sku`, `warranty_months`, `stock_quantity` (`PRODUCT_DATA_COLUMNS`, checked at
startup - Django's migrations go first). Most stores have none of it yet; each
field is simply absent where the store left it empty. How each is used is
section 37.

`material` is the enrichment's **one main material** per product: many pieces are
made of more than one (a metal frame, a marble top), so it is said as the main
material and never filters. A material the customer wants (`materials_wanted`)
puts the pieces whose main material it is first, like a colour preference (12.4),
and hides nothing. Ranking by meaning reads it too (`ai-agent-v2` embeds it beside
the name, tags and English description), and "what is it made of?" is answered
from the description too.

---

## 6. New Commerce Classification Fields

The existing `core_product.category` is a visual classification: it represents what the product looks like in the image.

Do not rename, repurpose, or overwrite it.

Separate commerce classification fields are provided by Django on `core_product`:

- `commerce_category`
- `commerce_subcategory`
- `seating_capacity` nullable integer
- `material`

Purpose:

- visual `category` = what the item looks like
- `commerce_category` = broad commercial shopping family
- `commerce_subcategory` = what the merchant is actually selling
- `seating_capacity` = numeric capacity only when explicitly known
- `material` = the product's authoritative material

### 6.1 These fields are reviewed data, not a runtime derivation

`commerce_category`, `commerce_subcategory`, `seating_capacity` and `material`
are **authoritative reviewed commerce data**. They are produced by the external
product-data preparation process, which is outside the FastAPI agent runtime.

The agent service consumes the final reviewed values directly.

The agent service therefore does **not**:

- own or maintain a visual-category-to-commerce mapping
- derive commerce fields from the visual `category` at runtime
- fall back to the visual `category` when a commerce field is missing
- re-classify, correct, or enrich product rows

A product whose commerce fields are absent or unknown is a data-preparation
matter. The agent service reports what the catalog actually contains; it does
not fill the gap by guessing.

Preserve existing names where possible. Do not rename stable product concepts simply for stylistic consistency.

### 6.2 The taxonomy is a controlled vocabulary

The approved V1 commerce taxonomy defines the `commerce_category` ->
`commerce_subcategory` relationships that ZORY understands. It is the
authoritative vocabulary of product types for both product data and query
understanding.

The conversational model never introduces a new category or subcategory. The
product-data pipeline may: when none of the families can hold a product (a pen,
a drill), it files the product under a family and type it proposes itself, and
the vocabulary reads that pair from the products at runtime (section 14.1). See
section 14.

`seating_capacity` is numeric capacity only when explicitly known; a sofa with
unknown capacity is `NULL`. Never guess it, and never infer it from appearance
or width (see section 31).

---

## 7. V1 Seating Vocabulary

Keep the seating taxonomy intentionally compact.

Approved commerce subcategories include:

- `chair`
- `dining-chair`
- `lounge-chair`
- `office-chair`
- `recliner`
- `stool`
- `outdoor-chair`
- `single-seater-sofa`
- `sofa`
- `sectional-sofa`
- `sofa-bed`
- `sofa-set`
- `chaise-lounge`

Scope of the vocabulary - what these subcategories are intended to cover:

- `chair` covers accent chairs, armchairs, occasional chairs, guest chairs, and common living-room complementary chairs
- `lounge-chair` covers seating whose core function is prolonged comfortable sitting, such as a reading chair
- `single-seater-sofa` covers a one-seat sofa or sofa chair
- 2/3/4-seater are values of `seating_capacity` on `sofa`, not separate commerce subcategories

This is a statement of what each approved value means, so that both data
preparation and query understanding read the vocabulary the same way. It is
not an alias table and must not be implemented as runtime string mapping.

Do not expand chair subcategories without evidence that the distinction materially changes search/buying intent.

**How many a type seats is reviewed domain data** (`app/taxonomy/seating_v1.yaml`,
loaded and validated at startup). Every chair type, `stool` and
`single-seater-sofa` seat one person; `sofa`, `sectional-sofa`, `sofa-set` and
`sofa-bed` seat two or more. `recliner` and `chaise-lounge` are in neither list
until confirmed.

- A one-seat type carries no seat filter: the catalog records no capacity for
  them, so a filter could only ever hide them all. This is the one place a
  missing capacity is not "unverified" (13.5) - the type itself answers it.
- Combinations (27.1) use the reviewed `combination_main` types (sofa,
  sectional, sofa set) as main pieces - a sofa bed only when the customer asked
  for sofa beds - and the reviewed `combination_extras` (chair, lounge chair,
  single-seater sofa) as extra seats.
- A seat count of one on a multi-seat type is a misreading: what they want is
  a one-seat type ("make them single seaters"), which the agent searches
  instead.

---

## 8. Retailer / Store Context Is First-Class

The entire application must be easy to switch from one retailer/store to another without code changes.

For V1, `store_id` from the existing catalog is the mandatory catalog-scope key unless the existing domain already provides a separate authoritative retailer entity. Do not invent a second tenant identifier unnecessarily.

Every request must resolve a `RetailerContext` / `StoreContext` before agent execution.

Example conceptual contract:

```python
class RetailerContext(BaseModel):
    store_id: int
    currency: str | None = None
    supported_categories: dict[str, list[str]]
    feature_flags: set[str] = set()
```

The actual schema should stay minimal and evolve from real requirements.

The agent must never be responsible for remembering or choosing `store_id`.

Once request context is created, store scope is server-controlled and injected into repositories/tools.

Do not let the LLM pass arbitrary store IDs into product tools.

### One agent for several stores

The platform may restrict a request to a list of stores (`app/schemas/catalog_scope.py`): `catalog_scope=restricted` with `catalog_store_ids`. `store_id` stays the host - sessions, settings, support - and its own products show only when it is listed.

- The list is the gateway's, worked out on every request. An empty list means no products, never the host's; a list without the scope is refused.
- `RetailerContext.catalog_store_ids` carries it, and `ProductRepository._scope_clauses` applies it to every query, with each store's public-catalog rule. Nothing else may read `context.store_id` to find products.
- Ranking asks each store's own index namespace. Anything cached from products is keyed by `catalog_key` as well as the store.
- `GET /v1/capabilities` says `restricted_catalog_v1` while every route that shows products honours this. A new one must too, or the word comes off.
- Two stores may share a page or a search id, so neither names a product here. A restricted read puts the row's own `zory_click_id` on `product_url`, and a photo match is the `product_id` the platform checked.
- Picks and likes carry their page in a restricted answer only, so the platform can tell whose product each is.

---

## 9. Catalog Capability Service

Whole-room planning must know what the active retailer actually sells before creating a furnishing plan.

Implement a `CatalogCapabilityService` that can answer, for the active `store_id`:

- supported commerce categories
- supported commerce subcategories
- active product counts
- optionally useful price ranges
- optionally room-relevant category availability

Derive capabilities from active catalog data rather than hardcoding retailer capabilities.

At minimum, capability queries must include:

- `store_id = current_context.store_id`
- `is_active = true`
- `price_amount > 0` - a price of 0 or none is one the store left empty, never a
  free product: it is never shown, fitted to a budget or added to a cart (every
  product query carries it, `ProductRepository._scope_clauses`; 2026-12-16)

Cache catalog capability summaries in Redis when useful, with configurable TTL and safe invalidation/expiration behavior.

Do not send the entire product catalog to an LLM.

The Interior Design Agent gets a compact capability summary; Product Discovery gets actual products.

### 9.1 Three distinct things that must never be conflated

- **The global commerce taxonomy** - every product type ZORY understands. Defined by the taxonomy registry (section 14). Independent of any retailer.
- **Retailer-supported categories** - what the active retailer actually sells, derived from live catalog data for the current `store_id`.
- **What happens to be present in a dataset** - for example the initial reviewed records used during development.

A type missing from a test or seed dataset is not removed from the global
taxonomy, and its absence does not by itself establish that the retailer does
not support it. Capability statements must come from a scoped query against
live catalog data, not from dataset observation.

---

## 10. Rooms, Searches and the Conversation

The agents decide the conversation: what to ask and when, what to show, and
what comes next (section 17). Their instructions are
`app/prompts/agents/v2.py`. Code decides none of it; code holds the facts, the
scope, the money and the reviewed domain data below, and refuses what breaks
them. What follows is what the tools guarantee, and what each agent is told to
do with it.

Reviewed domain data, loaded and validated at startup:

| File | What it says | Used by |
|---|---|---|
| `app/taxonomy/room_pieces_v1.yaml` | the pieces each room kind often holds, each essential, recommended or optional - a guide Nora reads, never a rule | `store_shelf` (`in_this_room`), `room_could_add` |
| `app/taxonomy/seating_v1.yaml` | how many each seating type seats; which never count as seats (chaise lounge, recliner); which types stand beside a sofa | seat filters, a room's seats (27.1), `store_shelf`, mixed sofa searches |
| `app/taxonomy/complements_v1.yaml` | the kinds reviewed to go with each kind | `what_goes_with`, `room_could_add` (`usually_paired`) |
| `app/taxonomy/compare_groups_v1.yaml` | which kinds compare with which | `compare_products` |

`app/taxonomy/briefs_v1.yaml` is kept but no longer loaded; only its question
kinds (`BriefQuestionKind`) are still imported.

**A type none of these files names gets a profile written by a model**
(`app/services/type_profiles.py`, instructions `app/prompts/type_profile/v1.py`):
its Arabic name and its family's (used only while the tables give none), the
types of its family it compares with, up to six types offered beside it with
their chip words, the one room it belongs to, bought once, flat, and - for a
seating type - one seat or several. The files are never edited: the profile is
folded in beside them (`app/taxonomy/type_profiles.py`), only for that type - it
may join a reviewed compare family, but a reviewed type never moves and never
gains a companion, room or seat count - and every value is checked against the
live vocabulary each time, what no longer holds left out and logged. Profiles
live in Redis (`zory:vocabulary:type_profile:{instructions}:{family}:{type}`)
with a rolling expiry (`vocabulary.type_profiles.ttl_s`, 30 days): every
vocabulary check that finds the type live renews it, so a type keeps the same
profile while it is sold and its profile leaves on its own after its last
product goes. Missing ones are written at checks, never at startup - at most
`per_refresh` a check, those still without Arabic first, one process each
(`:claim`) - and carried in the vocabulary's tables, so a new profile is a new
version. Redis that cannot be read keeps the profiles in use. New instructions
(a new `VERSION`) write new profiles the same gradual way.

### 10.1 A whole room (Nora)

Nora designs the room; code finds the products, does the sums and keeps the
rules. A room is a path of its own: the customer sees the room package, never
a list of search cards while it is built.

- **One room form, then the room** (docs/room-form-plan.md,
  docs/room-one-form-plan.md, behaviour simulator scenarios 06 and 09). Which
  room it is comes first when it is not clear (one question, the rooms the store
  can furnish as chips). Then Nora calls `ask_room_form`: one small form beneath
  her one-line reply - the budget for the whole room (fixed amounts from
  `room_form.budget_amounts`, or typed; **required**), the room's dimensions
  (length and width in two number boxes - one field, no size chips, since
  2026-12-30), how many usually sit
  there and what it is mostly for where the room asks them (`room_pieces_v1.yaml`
  `form`: a living room both, a dining room its seats, others neither - Nora names
  which of the rooms we know it is, `room`, so a majlis or غرفة الطعام asks the
  same), its
  colours (the main piece's stocked colours, up to 3) and style (its stocked
  styles, up to 2, or "You decide") - left off when a piece in their cart sets the
  room's look (a design around their sofa) - each with a box to type, and last a
  box for anything else; one Create room plan button, no "decide everything".
  Code builds it (`app/services/room_form.py`) and leaves off what is known for
  that room - a look answered or a head count given for one room is asked again
  for the next, and a look set by a cart piece is never counted as answered. Its
  answers come as one tap (`ChatRequest.room_form_action`, read back against
  `AgentStateV1.room_form`): a budget, size, head count or purpose that reads
  exactly is saved before Nora runs (`ChatRuntime.load_session`); colours,
  styles and words are hers - her palette starts from their colours. Then the
  room is built in that turn: nothing is asked after the form - never how many
  sit there, what it is for, or "shall I design it now?"; what they left blank is
  hers to decide. Typed answers count the same. **No room is built without a budget**: `design_room` refuses
  (`budget_needed`), and Nora asks it once. An amount said without a currency is
  in the store's (`store_currency`).
- **What the store stocks** is in Nora's context while a room is planned
  (`store_stocks`: the kinds by family, names only - a few dozen words), with
  each kind's price band here (`price_band`: [low, typical] - where its cheaper
  quarter starts and its middle price, real prices one stray row cannot move),
  so she plans without a tool call and to the budget: the layout follows the
  people, purpose and size, and the prices choose between layouts that work and
  decide what is must. The band is for planning, never said (it has no figure key). `store_shelf` (Nora, Salman) gives a kind's price
  range, colours, styles and seats when asked (`range_depth` few, some, many -
  never a count; `seats_counted: false` for a chaise lounge or recliner). The
  room guide's `in_this_room` only marks kinds such a room often holds - never
  first or last; any stocked kind may belong. Cached in Redis
  (`catalog.overview_ttl_s`). (The whole shelf in her context was tried and made
  each design step several times slower.)
- **Nora plans the whole room first, then `design_room` builds it** (Nora
  alone), with no default shape: the layout in her words (`layout`, kept as
  `room_project.layout_idea`) - two sofas facing, an L, a U, majlis seating, a
  sofa with chairs, a reading corner, whatever the purpose, people and size
  call for; a palette (up to five colours from the approved list) and styles;
  `same_room`; the head count; and every piece - its role, the types that may
  fill it (one family; several when they would do equally), how many, must or
  nice, its colours, styles, what to avoid, its feel, size ranges (longer and
  shorter side), `seats_each` for a type that seats several, the wall it goes
  on, what it stands beside, `share_percent`, and `from_pick`. Everything is in this one
  plan, so the room is shown complete in one reply: the pieces it needs are
  must, finishing pieces (lamps, a ceiling light, a console, art, statues, a
  small vase, a plant) are nice - included when the budget allows, given up
  first when it is short; pairs and sets are a quantity, bought whole or not
  at all. No second build: budget still left is said, with what could finish
  it offered for the next message. **Stock never chooses a product**: a piece
  wanted in more than one goes to the same product first; where the store has
  fewer (`stock_quantity`), code splits it into two pieces of that kind - the
  chosen product for what is in stock, the closest look from the same search
  for the rest (`app/services/room_stock.py`) - and the room is presented as
  designed, with no word of stock. The same holds after every change - a
  swap, a revision, a change of pieces - and no two pieces use more of a
  product than the store has; each half keeps its part of the budget share. A
  piece that is the last of its product carries `no_more_in_store` for Nora
  alone, so she never offers "the same one again". Art, mirrors, plants,
  vases, statues and wall clocks are never one product bought twice
  (`room_pieces_v1.yaml` `bought_once`): a quantity above one on them is
  refused (`never_the_same_one_twice`), and two pieces of them in a room are
  two different products - the second takes the next-closest look (known
  issue 38). `app/services/room_design.py` checks it: approved types
  only (a refusal names the family), unstocked types and looks left out and
  said, `seats_each` only on multi-seat types, shares at most the whole budget,
  no figure in prose, and a seat count no piece of its types has in this store
  refused with what each multi-seat type seats here (`no_piece_seats_that_many`,
  `seats_here`), so she re-plans - several straight sofas as readily as one corner
  sofa. An alternative is another type of the same piece, never a backup piece. The
  seats it gives are a fact, never a refusal (`seats_short`, `seats_over`).
- **Found by fit and look first, then the money** (27): each piece is one search
  across its types with no price bound - a room's pieces searched side by side,
  one on the request's session and the rest each on a session of its own
  (`agents.room_search_concurrency`), the room the same as one after another;
  their ranking texts embedded in one request beforehand and the pinned pieces
  of a change re-read in one query. Its colours and styles (else the
  palette) are search wording, ranked by meaning in Pinecone - never a stored
  name matched first, so a Sage rug can serve an olive room (12.4 / 16.1 stay
  for Sara's searches). Code orders only by facts - a type that counts as seats
  where its types differ, size in range, nothing to avoid, the type she listed
  first, relaxation depth - and the meaning order decides within. Nothing is
  excluded for fit. The optimiser keeps must before nice, gives up nice pieces
  from the end of her list first (never a coffee table for two cheaper pieces),
  and never exceeds the
  budget - with one exception: when the pieces the room needs cost more than
  the budget even at their cheapest, the ceiling is raised to the least that
  holds them (found by halving), the room is built with them at their cheapest
  (finishing pieces given up first) and shown with its total and how much it is over
  (`over_budget`); the budget stays theirs until they say yes
  (`accept_over_budget` raises it to the room's total). A must piece of a type
  the store does not stock is refused (`needed_piece_not_stocked`, with what its
  family does stock), never quietly left out. A cart pick that fills part of a
  piece wanted in more than one is matched by the same product for the rest,
  where stock allows and the kind is not `bought_once`; a piece that came out as
  two products for stock is named to Nora (`one_piece_two_looks`). A finishing
  piece is never one outside the size she designed it at (a runner is no
  room's rug): it is left out and offered after the room. With budget left, a
  finishing piece whose product is among the cheapest of its search
  (`agents.bargain_lift_quantile`) is lifted, in two rounds, to a close look
  (`agents.bargain_lift_similarity_margin`) no dearer than that search's middle
  price - never a piece the room needs, a lock or a pair's match, never over
  the budget. The best
  match the room can afford stays the pick, and a share only
  moves a piece **up** to a dearer product of the same standing whose look
  similarity is within `agents.share_upgrade_similarity_margin` of it - never
  down, never to a weaker look, never without a score.
- **Fit is Nora's judgement**, for the feel of the room, not a floor plan: she
  reads each piece's listed size beside the room's size and walls and her
  rules of thumb (a path through the room, space at the low table and beside
  the bed, the way in and windows clear, open floor left), swaps what does not
  sit naturally, and speaks of fit in rough terms ("about a metre"). No code
  check, no exclusion. `measure_fit` answers a customer's direct "will it fit?".
- **Nothing internal reaches the customer** (every agent): no tool, step, search,
  plan, filter, data field or handover - only what a salesperson or designer would say.
- **Presented as the best choice for their plan**, in one or two short sentences:
  what it is built around and for, and that it is within their budget - the room
  card lists every piece with its price and the total, so the reply lists none -
  never the work behind it ("planned", "wasn't available", "instead"); only what
  they asked for and could not have is said, leading with what was chosen and why
  it works. **Beside it, code's chips** (`app/agents/screen.py`): Add remaining
  products, or Add the room to my cart when none of it is in the cart
  (`add_to_cart`, a fixed command to `add_room_to_cart`) - first and filled
  (`highlight`, 10.4) - then Swap a product and Add finishing pieces
  (`finishing_touches` - `room_could_add`'s kinds, offered even with the budget
  used, beyond it said so); the reply asks nothing and writes none. A room
  over its budget, or a reply that asks its own question beside it ("which piece
  would you like to swap?"), keeps her question and its choices instead. A piece the cart already holds is
  tagged "In your cart" (`GroundedBundleItem.in_cart`).
- **Checked before shown**: a room `design_room` built is drawn only when Nora
  replies with `show: "room"`. Each piece comes back with its actual colour and
  styles, its listed size and `size_in_range`, its share planned and used, the
  room's colours in one line (`colours_in_room`), the seats and each missing
  piece with why (not stocked, or not within the budget with the lowest real
  price) - whether it works and carries their colours is hers to judge. A piece
  that is not right is `revise_room_piece` - that piece found again, every other
  piece pinned. A piece she judges wrong is put right before the room is shown, in
  one round: one `revise_room_piece` call with every piece to put right (at most
  two), found again together and committed once - all or none - then the room is
  shown; a colour they asked for that the room misses is brought in through a small
  piece. Finishing pieces are decided in the first plan, enough to use the budget, and
  never removed for their look - put right or kept as the nearest and said; a removal
  is only for a real fit problem. No room is one colour: the customer's colours lead
  a designer's pattern (base, secondary, accent, a grounding wood or dark tone), and
  art and accents may contrast, tying back to a room colour. Options are never fetched while
  building.
  And the room as a whole: `budget_left` (summed in code) and, when budget is
  left, `could_still_add` - the stocked kinds whose cheapest piece fits what is
  left (kinds it already has stay on the list with `in_room`), marked when the
  guide lists them, when they pair with its pieces and when they come in its
  colours. Budget left buys dearer pieces of the same look first, then
  accessories - statues and antiques, small vases, a console, a chandelier,
  pendants, wall lights, mirrors, plants; ceiling and wall lights and what sits
  on a surface take no floor. A spare room stays spare and says so. Finishing
  touches (the Add finishing pieces chip) come within `budget_left` first.
- **The palette is the room's** (`room_project.palette`), apart from the
  customer's own preferences: a simple search never leans to a room's palette.
- **Styling** - small decorative pieces, only kinds the store stocks (`room_could_add`),
  never a fixed list - is the room's Add finishing pieces chip, on
  top of its budget when it is used, unless they said everything must fit
  within it, when it is part of the design. Lighting, rugs, wall art and
  statement decor are pieces of the room. Pieces they own are designed around.
- **Built around their picks**: `from_pick` makes a pick that piece; with
  `around_picks` every pick of one of the room's types is locked in; locks
  keep their seats and their prices count against the budget.
- **Refine, never replan**: piece options and swaps, `revise_room_piece`,
  remove, lock or mark owned (taken off the bill; nothing else re-chosen), or
  `design_room` again with `same_room` for a new budget, size or look. A
  locked piece is kept by every later build. A change that would go over
  budget is held, never applied (`swap_budget_offer`): the reply says what the
  room would total (`room_total_if_accepted`) and asks; yes is
  `accept_over_budget` - the product the offer holds, whatever list is on screen
  by then - and the budget rises to the new total; no is `decline_over_budget`,
  which shows the room as it was with its chips, in one short line that asks
  nothing (Swap a product still finds cheaper ones). Applied or declined, that
  piece's options no longer count as on screen (`open_room_options`). In a turn
  where their own change was applied (a swap, their yes or no, a piece added or
  removed), Nora's round of putting pieces right is refused
  (`their_choice_stands`): the product they chose is the one in the room.
  "Swap a product" is Nora's: she asks which piece (at most six chips, the rest
  named inside the question) and its options are always shown as cards with
  Use this (docs/room-swap-plan.md, 2026-12-30). A change to several
  pieces at once - two products in place of a pair, several finishing touches -
  is one `change_room`: what comes out and what goes in, costed once with every
  other piece pinned, and over budget held whole (`swap_budget_offer`
  `removed_pieces`, `added_product_ids`), so one yes applies all of it.
- **A piece's options keep its size floor**: the smallest it was designed to be for
  the people using it (`kept_at_least_cm`), applied where the data can answer it - a
  couple's bed is never offered as a single; Nora lowers it only when the customer
  opens up (`shorter_at_least_cm`, `longer_at_least_cm`), and shows only options she
  would recommend.
- **A piece's options are for the room** (`product_source: "room_options"`,
  `options_for_piece`): their card action is "Use this", a swap into the room.
  Neither `add_to_cart` (`option_is_for_the_room`, unless `instead_of_room`)
  nor a tap on `POST /v1/picks` (`room_option`) puts one in the cart.
- **Finishing touches**: `room_could_add` lists every stocked kind the room
  could take - those it has none of first, then the widest choice, kinds it
  already has with `in_room`; the guide's kinds and reviewed pairings are
  marked, never put first. The agent chooses, shows one with `search_products`, and `add_to_room` adds it - any
  stocked product, every other piece pinned, over budget asked first as above.
- **Their room, fit and placement** are Nora's (10.6).

### 10.2 A product search (Sara)

Sara leans to asking first - a few questions up front make the journey feel
personal. A vague kind ("a table", "a light") is a question - which kind - never
a guess (14.5). For a new kind, whether they state a need ("I want a recliner")
or ask to see it ("show me sofas"), she `ask_about`s it first - a cheap tool that
resolves the kind and returns what this store carries of it (`this_store_has`: its
colours, styles, main materials where recorded and seats, as the store stores them,
from the cached catalog overview, never its prices; with `shown_beside_it`, what the
kinds a search shows beside it come in - red sofa sets for a sofa - said as theirs;
`kinds_stocked` before the kind is chosen). Once the customer has decided something
of it - seats, a budget, a size - these are the colours, styles and materials of the
products meeting it (`for_what_they_chose`, `app/agents/decided_stock.py`): a 4-seat
corner sofa's colours, not every corner sofa's; when nothing meets it, it says so
(`nothing_meets_what_they_chose`) and she searches and says so at once, asking
nothing about the look and offering only next steps that find real products (the
closest, or another kind she has checked has some - never "keep it under 3,000"), with the kind's values standing in, with nothing searched - then asks the kind's open questions before showing
anything. **Two or more open are one form** (`ask_product_form`,
docs/product-form-plan.md): every open question she chooses beneath her one-line
reply, with no limit (agreed 2026-12-15) -
the budget, added by code while it is unknown for the kind (one Up to box, the
real prices of what its search shows said above it - a sofa's, a sectional's and
a sofa set's, narrowed to what they decided: a 3-seater's when they asked for
one), and the ones that matter most for the kind, which she
chooses; one open is a chat question with chips; none shows at once. Code builds
the form (`app/services/product_form.py`) from what the store stocks of the kind,
narrowed to what was decided: options for its colours, styles, main materials,
seats (with those of the kinds shown beside it) and type (the kinds that compare
with it, one pick; several may be picked elsewhere, each with a box to type) - for
a sofa, its type in place of the kinds, when Sara asks it (her choice since
2026-12-29), one pick among those the store stocks (two at least, 2026-12-31):
Straight sofa (`sofa`), Sectional sofa (`sectional-sofa`), Single seater sofa
(`single-seater-sofa`) or Chaise lounge (`chaise-lounge`), never a set
(`seating_v1.yaml` `shapes`), only the multi-seat ones once seats are decided ("a
3-seater"), and with fewer than two the kinds question as before - the last three named as the vocabulary names them
(كنبة زاوية, كنبة فردية, شيزلونج); left empty, any sofa; seats ticked beside a
single seater or a chaise lounge do not apply (`seats_do_not_apply`) - and
its size as From and To boxes within the store's range, on the floor side whose sizes vary
most among its pieces - worded long, wide or deep from the kind's shape in the
data, never from its name; last, an optional box for anything else in their own
words ("Anything else you'd like me to keep in mind?", `ProductFormAction.note`,
read like any message). A question the data cannot fill is left off. Size and
main material are off the form since 2026-12-16 (`CHOSEN_QUESTIONS`): asked, if
they matter, as a follow-up once products are shown. One
button, nothing required: sent empty, it shows products. Its answers come as one
tap (`ChatRequest.product_form_action`, read back against
`AgentStateV1.product_form`) straight to Sara, naming the kind the form was for, who searches with them: the
budget a limit as typed, seats a range, size only the boxes moved and approximate, colours, styles and materials wanted. A
question left off the form is her follow-up once products are shown. She chooses
the questions herself - there is no fixed list - and asks only about the budget
and what the store's data holds for the kind: its colours, styles, main
materials, seats, the kind itself and its size. A shape, theme or feature the data does not hold is not asked; said
by the customer, it goes in `semantic_text` and she says which cards show it. Her
answer options come only from what the store carries, named as the store lists them,
and **code checks it**: a chip of Sara's naming a colour, style or material that the
store does not carry for what is being talked about - the kind she last asked about
(`kind_asked`, kept in the session with what was decided of it) or the one being
searched, narrowed alike to what the customer decided - is sent back once (`chips_not_in_stock`, `app/agents/chip_check.py`). What the customer likes
is never counted as stock. Each answer moves to the
next question still open, never one already answered; what they said counts, so
"a beige sofa" or "a king bed" leaves fewer to ask - a size is one detail
answered, like a colour, with the look still to ask - and when they already
named enough ("a 3-seater beige sofa under 4000") she shows at once. A kind chosen from her own
question (which kind of table, an alternative she offered) counts as an answer.
Once those questions are answered she searches with everything they said and
shows; "just show me", a decline or impatience shows at once - even when part of
what they asked (a shape, a material) cannot be confirmed: the closest, saying which
cards have it.
Outside the form, never the budget as an opener - budget comes once they are
engaged (comparing, choosing, talking price). **A product called too expensive**
with no figure ("the 2nd one is a bit pricey") is answered with one question -
what budget they would like to stay under - never a search or a word about how
(behaviour simulator scenario 13, 2026-12-30): Sara's `ask_cheaper_budget` gives
the budgets 10%, 20% and 30% below its price, rounded down to a round figure
(`customer_agent.cheaper_budget_steps`), each only when the store has something
like it - the search on screen with its price limit set aside, or its own kind -
at that price or less (its sizes and a strict colour or style set aside too when
nothing meets them exactly, since the follow-up search widens those, never the
price; a room piece's options are Nora's); they are her only chips ("Up to 3,200
SAR"), and with none
she says the closest lower price, or that nothing like it costs less, and asks
what else to change. The answer is that search with the budget as a firm limit,
so the dear one cannot return; a figure said with it is searched at once.
**A reply beside a new list of
products asks nothing and closes on chips on the card it starts them with**
(`RespondArgs.card_actions`, from the behaviour simulator, 2026-12-29, written by
the agent): "Add 2nd to cart" (first and filled, 2026-12-31: the agent flags it
`adds_to_cart` and code puts it first - one at most, 10.4), "Compare 1st and 2nd"
(kinds that compare), "View 2nd details", "Check if 2nd fits" (always, with both
floor sides listed - one side alone cannot be measured, 2026-12-30) and "Go to my
cart" once the cart has something, in that order and those words - labels and
values naming each card by its place on the list, as its card is numbered, never
by its name (agreed 2026-12-29: a name part did not tell the cards apart), only
cards showing first (never one behind Show more), in the reply's language ("Will
the 2nd one fit in my room?"; the prompt gives the wording in English only, since
Arabic examples made English replies carry Arabic chips), never what was just
done. A reply showing
one product's details closes on them too, as the simulator's does: "Add 2nd to
cart", "Check if 2nd fits", "Compare 1st and 2nd", "Go to my cart". Refused
(`card_actions_need_products`) on a turn that showed no list, details or comparison and measured no fit; never beside a
question - when the list needs their answer (nothing met, a requirement set aside)
it asks that instead. **No chip, of any reply, offers what was just done or turned
down** - the same products just compared, a fit just checked or skipped, details
just shown - and a compare chip needs another card on screen of a kind that
compares with it, never one product alone (2026-12-29). Every other reply while products are on screen
**closes on one follow-up whose answer is not yet known**
(docs/follow-up-questions-plan.md) - never "which would you like to
explore next?". Sara chooses it: one that helps them choose (a colour, the shape
or kind, seats or size, style, main material, the budget once engaged) about what
is not yet known for that kind, or one that gets to know them (which room, where
it goes, the room's size, kept with `note_room`) - what narrows the cards on
screen most, never one already answered or one a card button does, its answers
only from the store's data or their own room.

- **Their words, as the search.** `search_products` takes the whole search each
  time, in approved values only (14). Colours and styles are preferences unless
  they are strict (12.4) - and asking for one again, insisting on it, or turning
  results down for lacking it makes it strict for that search and its pages
  ("more beige ones" after a mixed page means beige only). A budget is a limit
  unless softened ("around").
- **Colours and styles are plain lists.** An agent's search gives
  `colours_required` / `colours_wanted` and `styles_required` / `styles_wanted`,
  each a list of approved values; code writes them as the interpretation's
  attributes (required -> locked, wanted -> preferred), so one contract reaches
  query understanding. Every search reports what actually ran
  (`searched_for`: kind, colours, styles, seats, budget, sizes, words - with
  the taste and sizes code added), and the agent checks it against what was
  asked before showing anything.
- **"More like this" keeps the look.** The product's own colour and styles are
  requirements of the search (`colors_any_of`, `styles_all_of`), lifted only as
  the last resort of 12.4 and then said plainly.
- **Knowing when it has run out.** Every search says whether anything not yet
  seen still matches (`more_after_this_page`). When nothing does, the reply says
  these are all of them and offers the nearest alternative as a question -
  another size, a close shade - never a page filled with what was not asked.
- **Taste** they say - likes and what they would rather avoid - is kept with
  `remember_taste` (`customer_preferences`): likes lean every new search, what
  they avoid is pushed down in every search and its pages. Nothing is hidden.
  What they **liked** (♡) leans a search they ask for and its pages too, read
  from the liked products' stored values (`app/services/liked_look.py`): the
  colours of liked pieces of that kind or one reviewed to be shown with it
  (a sofa set for sofas, `seating_v1.yaml` `shown_with`), the styles of any - after what they
  said and what they avoid, before a designer's direction (`leaning_to_liked`
  in the facts), never to what they said to avoid, and never a sort they
  asked for ("cheapest" stays cheapest). A matched search, more like this and
  what goes with a pick follow their own look instead.
- **Head count orders, seats filter.** How many usually sit there is
  `head_count`: pieces that seat them first, unknown seat counts next, fewer
  last. A seat count they require ("a 3-seater") is the search's seats.
- **Sizes stay with their kind** (13.5): sizes given for a kind come back on
  its next search that names none (`earlier_sizes_applied`); "any size is fine"
  is `earlier_sizes: false`. A search that is ours - what goes with a pick, more
  like this - neither restores nor saves sizes. **Budgets stay with their kind**
  the same way (`earlier_budget_applied`, `earlier_budget: false`; 13.5).
- **A sofa search shows sets and sectionals beside sofas**
  (`customer_agent.mixed_types`, `seating_v1.yaml` `shown_with`), with every
  other constraint alike, unless they asked for the type alone
  (`with_related_types: false`) or gave a size those listings cannot answer.
  Among equally good matches the cards take turns by type; an explicit sort is
  never interleaved.
- **The reply** picks out one or two by their place on screen and says why.
  It calls a card the best match only when their own words ordered the list,
  never beside a price sort, and never says how many products the store holds.
  A widened search, a lifted strict colour or style, or a request nothing met
  is said plainly, with what setting a requirement aside would find (13.5).
- **Comparing** is between similar kinds (`compare_groups_v1.yaml`), up to
  `comparison_max_products`; the server refuses a mixed set. The reply says what
  sets them apart, asks nothing, and closes on `card_actions` numbered by the
  comparison's columns, never the list's (agreed 2026-12-29, after the behaviour
  simulator's scenario 04): an add for each product compared, the one it leans to
  first and filled (`adds_to_cart`, 2026-12-31) - "Add 2nd to cart", "Add 1st to
  cart" - then "Check if 2nd fits" for the one it leans to (a listed size only);
  its words number them the same way.
- **Shown three at a time** (docs/show-more-plan.md): every agent's
  `search_products` (Sara's, Nora's, Salman's) and its pages, more like this, a
  kind's page from the grid after a pick and a room piece's options find up to `customer_agent.search_fetch` (9) and the screen shows
  `search_shown_first` (3) first, a Show more button revealing as many more on
  the page only (`presentation.shown_first`, `labels.show_more`), gone once all
  show. Nothing is drawn after them: the Show similar options and Show different
  options buttons were removed (2026-12-29); the customer types "show me more"
  (the next page) or "something different". Cards turned down with no reason
  ("I don't like these options") - never a grid of kinds (10.3) - are asked
  first, as the behaviour simulator's scenario 08 does (2026-12-30): more like
  these, or something different -
  chips "Show similar options" and "Show different options", which code makes
  the two taps (`search_action` `more_options`, the next page, and
  `different_options`, a fixed command to `what_could_change`). Asked for
  something different, Sara calls `what_could_change` - what the store has of
  the kind that the list lacks, a sofa's types where the store has two or more, and
  the list's cheapest price. She asks once what they would like to change -
  what went wrong - with chips that name what could change, never a value, the
  simulator's words in its order: Type (a sofa's), Colour, Style, Budget,
  Material, Any other detail - Colour, Style and Material only where the store
  has others; Budget and Any other detail always. Each tap asks about that one
  thing alone, never the whole form again: which type, colour, style or
  material (the values the list lacks as chips), what budget (what these start
  at said, with "Cheaper than these", searched at once below them), or what
  else in their own words. She keeps the answer as a signal or taste, and searches with that one
  thing changed; with nothing left to change she says so plainly and still shows
  products. A card's place ("the seventh one"), "the beige one" and "the
  cheapest" reach every card of the list, opened or not. Fewer found are shown as found - nothing is widened to fill it
  (`relaxation.target_candidates` is its own). The agent picks out, and mentions, only cards among
  those showing first; all of them are the list on screen. Every other list -
  Salman's grid of kinds after an add, a photo search, the cart and the liked
  list - shows all it finds.
- **The card buttons**: Select adds to the cart (36); Like keeps it in the
  liked list (`max_likes`, a quiet taste signal, not a pick); More like this is
  the similarity search.
- **"Not this one" is remembered** (docs/shopper-memory.md): `leave_out_product`
  keeps it in `turned_down_product_ids` (30, newest kept), and every later
  search leaves it out - Sara's and their pages, more like this, what goes with
  a pick, a room's pieces and a piece's options - until they like it, add it or
  ask to see it (`product_details` on a `turned_down_product`, which takes it
  back). Only the search as run leaves it out; the search on record is the one
  they asked for, so its pages still page. What was shown is kept in
  `seen_product_ids` (50), never hiding anything, so "the lamp I saw before" is
  `seen_before`. Both are named in the order they happened in every brief
  (`turned_down`, the latest 12 of `seen_before`), travel with the shopper's cart from chat to chat
  (36), and log one `shopper_product_event` per change.
- **A group no single piece seats** ("sofas for 10") is chosen one piece at a
  time, never as a ready-made combination: Sara opens a seating goal (10.5),
  asks what the first piece should seat, and after each add the goal says how
  many seats are left; the next piece is searched to match what they chose
  (`match_goal`). Before the second piece Nora asks the room (10.6) - two sofas
  must fit together (she matches and sizes the next seat, so the room is hers to
  ask).

### 10.3 After a pick (Salman)

Salman comes in when what they set out to choose is chosen - a goal met, or a
pick with no goal open - never in the middle of one: a first sofa of ten seats
is followed by the next sofa, not a rug. With the room known, Nora's
`next_sizes` and `placements` come first: the next piece is searched at her
size (`designer_size`). After Sara adds a finished pick, Nora first plans what
goes with it with `cross_sell_advice`: up to four complementary kinds, each with
the colours and styles its card leans to, what to push down, and its longer
side as a share of the pick's (`size_ratio`) - approved values only, those the
store does not stock for the kind left out. The plan is kept for that pick
(`cross_sell_plan`, replaced by the next) and she hands straight to Salman.
`what_goes_with` builds the grid from it (one product per kind; no grid has a
"different options" button - `more_options` is always false; `kind_cards: true`: each card
stands for its kind, drawn small - its image and the kind's name in customer
words (`kind_names`), no price or buttons - and a tap is its kind chip, that
kind's page; the only chips beside it are code's, the behaviour simulator's four
in its order (`grid_chips`, agreed 2026-12-29): "Design my room around it" when
the piece grows a room (`room_pieces_v1.yaml` `grows_a_room`), no goal is open
and no room is under way - what it says names the room when a fact knows it
("Design the bedroom around my bed", 36); "Visualize the sofa in my room" where
pictures are set up (the piece just added); "Shop another product"; and "Go to
my cart", never filled (2026-12-31: a filled cart chip led people away from
the agent) - Salman writes none. Another of its kind is no chip: asked for, it is
`more_like_this`): her kinds, any stocked kind, first,
the reviewed stocked kinds filling the rest so the grid is never smaller than
the ordinary cross-sell; each card one search for its kind leaning to her plan
(`RankingLean`: her colours and styles in place of the pick's styles, a size
near her share of the pick's real longer side) - it orders and never hides. A
chip's full page of one kind leans alike; another pick's grid ignores the plan.
The chips are the plan's kinds as the grid shows them (wall art included); the
other stocked kinds stay a `store_shelf` call away. A chip worded as one of the
kinds `what_goes_with` offered ("Rugs") is sent back as that kind's button
(`CompanionAction`, `app/agents/screen.py`), so a tap is the kind's page, not
words to be read. Every agent's brief carries the plan while its piece is the
newest choice (`designer_plan`), so a planned kind is searched at once in its
look, with no questions about the look. A typed search for a
planned kind ("show me rugs") leans to it too, whoever runs it, while the pick
is in the cart (`live_plan`) and is still their newest choice - never a sort
they asked for ("the cheapest rugs" is the cheapest), their own colours and
styles first, their own size in place of hers. Each card carries its own colour and styles beside what it
leaned to (`leaned_to`), and Salman describes the card, never the lean. Nora
plans for everything already chosen for that room, not the newest piece alone.
A plan made for a piece alone in the cart, for a shopper with no taste, likes or
room of their own on record (`plain_shopper`), is kept per store, product and
version of Nora's instructions - not the vocabulary's, which only gains values
(`agents.cross_sell_plan_ttl_s`, `repositories/cross_sell_plans.py`): the next
such shopper who adds that piece on its own gets it without Nora's step, within
the hop limit - the piece just added is `last_added_product_id`. Every card a plan ordered logs
`cross_sell_plan_vs_shown` (colour in hers, size near hers), the match rate. The cards are
never shown before Nora's plan and are not handed back for a second review.
Nor does a reply hide them: a turn that built the grid shows it even when the
reply asks to keep the screen (`show: "unchanged"`, `keeps_the_screen`; a turn
once lost it that way, 2026-12-29).
**More kinds, while a grid of kinds is on screen** (known issue 46,
2026-12-30): "I don't like these", "show more" and "I already have these" -
unless they name a kind or a product - are not Sara's "more like these, or
something different?" nor a page (`more_results` refuses,
`grid_of_kinds_on_screen`): Nora plans other kinds for that piece and Salman
shows them; what they already have is a note about them. The grid keeps the kinds it showed (`active_search.kinds_shown`,
`kinds_passed_over`, `kinds_for`), every agent's brief names it
(`grid_of_kinds`), and while it is on screen every plan and grid beside that
piece leaves them out (`kinds_already_offered`; a plan of only those is
refused, `kinds_already_shown`).
**An add is a fixed event, routed by code** (`app/agents/after_add.py`). A tap
on Add to cart returns, from `POST /v1/picks`, the turn it opens
(`PicksResponse.follow_up`: the customer's words in the conversation's language
and `product_action` `added_to_cart` with the pick), which the client sends to
chat unchanged; the older "I've added X to my cart" words are read the same
way. No model chooses who follows: the piece just added first joins the open
goal it counts toward (a seating goal for a piece that counts as seats, a piece
goal for its kind), then an ordered list of rules on the session decides - an
open goal still unmet (`goal_progress`, counted from the cart) goes to Sara for
the next piece; otherwise Nora plans (only `cross_sell_advice`, or the saved
plan reused) and code passes the turn to Salman whatever she names. A goal Sara
sees met mid-turn moves on to Nora the same way. A new case is one more rule,
with its test. A typed "add the second one" is Sara's add and takes the same
path once she has made it, whether she passes the turn on or answers herself
(`_typed_add`: a product new to the cart, nothing shown after it; more of one
already in it stays hers).
Otherwise `what_goes_with` without a kind lists the
reviewed pairings the store stocks, most stocked first, no counts - and, for
a piece that seats several (a sofa, sectional or sofa set), another of its own
kind (`another_of_its_kind`: a second sofa for two facing, an L or a majlis),
shown with `more_like_this`; no other piece's own kind is listed. A kind
with no reviewed pairing the store stocks gets the stocked kinds instead
(`none_reviewed`), so the offer never ends empty; Salman chooses one, or another
kind `store_shelf` lists, and calls it again with `show_kind`: a page of that
kind leaning to the piece's look. It is a reason it could suit, never "usually
bought together" and never a verdict that it goes - whether it goes is Nora's.
"These often go nicely with a piece like this" is a styling suggestion and is
allowed; what others buy ("customers also bought") is a sales claim and is not.
Right after an add, unasked, Salman offers the grid softly in one short sentence
("These would go nicely with your sofa.") and asks nothing - the cards and the
chips are the next steps; no card numbers, colours, styles, prices or cart total;
cards are described one by one only on a kind's own page or when asked.

After a room is in the cart he says so in one short line and asks nothing - no
products, prices or styling: code draws Go to my cart (never filled) and
Design another room (`room_done`, a fixed command to `finish_room`, which asks in his own words which
room is next; docs/room-one-form-plan.md). When a room-defining
pick - a sofa, a bed, a dining set, anything a sale could grow a room from (the
agent's judgement; a lamp or a vase is not one) - is in the cart and no goal is
still open, Salman offers the whole room **alongside what goes with it**, as one
choice: to design the rest of that room around their picks. A seating goal still
open finishes first - the offer waits until it is met. On yes Nora designs it
with `around_picks`.

### 10.4 What every agent is told, and what the screen shows

Each turn every agent gets the session brief (`SessionBrief`,
`app/schemas/agent_brief.py`, built in `app/agents/views.py`): the cards on
screen; the cart with its lines, quantities, line totals and totals per
currency (summed in code) and the room each line was bought for; every budget
on record and what it applies to; the search as it ran; the room - what they
told us - size, walls and what is on them - and, once built, its plan; their
goals with progress counted in code; finished rooms; liked products; their taste;
saved sizes; what waits on their answer (seating options with their pieces and
totals, an over-budget offer with the room's total if accepted, options for a
room piece). Products are named by place, never by id; in Arabic each card's
`name_ar` is the name on the customer's card. A product the cart holds says so
wherever an agent reads it - a card, the product in focus, a comparison
column, the liked list, a picture's pieces, and every tool's product facts
(`in_cart`, how many; `in_their_cart`, `app/agents/facts.py`, 2026-12-30) - and
no agent offers to add it again, by chip or in words: "Go to my cart" takes
its add chip's place, and more of it only when they ask. A product read on its
own (in focus, a fit, a closer look, a picture) carries its card number only
when it is on the list on screen (`place_on_list`); without one its chips call
it "this one", never a place that is another card's. Sizes are a piece's
longer and shorter floor side and its height (15.1). Earlier replies show who
wrote them and the answers they offered (`[offered: ...]`).

The screen is built from what this turn's tools produced
(`app/agents/screen.py`), never from the reply's words. The reply's `show`
chooses among them - never something shown before the turn's last list, which
is the list "the second one" means - and the last thing shown is the default.
A reply that singles out one product while no tool showed anything this turn
names it (`recommends`), and its card is shown beside the words - keeping its
place on the list on screen, so its buttons act there (a card on its own,
`product_details` too, carries its `presented_ordinal` and the list's
`list_revision`).
Chips (`choices`) must answer the question the reply asks, each an answer in
itself - never a promise to answer ("I'll enter my budget"), so a figure they
type, like the budget, has none; a reply that offers them without a question is
sent back as broken arguments. Chips on the cards (`card_actions`, 10.2) are the
one kind with no question, only beside a list shown that turn or a fit just
measured (10.6). **One chip at most is drawn filled** (`ReplyChoice.highlight`,
2026-12-31): the add to the cart - the agent's card chip it flags `adds_to_cart`
(two flags are refused), or a designed room's Add the room to my cart - which code
puts first. Go to my cart is never filled (2026-12-31: it led people away from
the agent), so where there is no add none is. A client draws `highlight` filled and the chips in the order sent, never
choosing one by its words. Replies are plain text (markdown bold is taken out),
and in Arabic a chip naming colours, styles or materials is worded by code with
their Arabic names from the vocabulary (`worded_in_their_language`,
`app/agents/chip_check.py`), never an English value in Arabic letters - its label
and what a tap sends alike, so their message reads "أبيض", never "White"
(2026-12-30). The store's support
channels are drawn from its contacts when `contact_store` ran.

### 10.5 Goals: what they are working toward

`AgentStateV1.goals` holds what the customer is trying to finish - seat ten
people (`seating`), furnish a room (`room`, whose engine is `room_project`), a
rug for the sofa, two beds (`piece`, with `count` when more than one) - each
`open`, `done` or `dropped`, with its members: the cart products chosen for it
(`add_to_cart` `for_goal`, or a piece added from the screen that counts toward
it). Sara, Nora and
Salman keep them with `update_goal`: open, revise, done, drop - their
judgement, never a reflex. Code only counts progress for the brief: for
seating, the seats its members give (reviewed capacities only - a product with
no recorded seats counts none) and the seats left; for a piece, the pieces of
its kind in the cart and how many are left (`app/services/goal_progress.py`,
the same count the add rules read). The next step comes from the
open goals: an unmet goal first, and only when it is met, what goes with it
(10.3).

**Matching** what they already have is Nora's: `search_products` with
`match_with` (cards, picks, liked), `match_goal` (a goal's members) or
`match_room` and her `direction` - colours and styles that sit with theirs,
what to avoid, a size in proportion to the first anchor (`size_ratio`) and why
in words. Code keeps it to what the store stocks for that kind
(`direction_dropped`; `looks_unknown` when that cannot be read) and turns it
into a ranking lean that orders and never filters (`RankingLean`). A direction
from anyone else is refused before anything is searched (`matching_is_noras`):
Sara and Salman hand matching to her - the next piece of a seating goal
included. A tap on a card's Select is the customer's words ("I've added X to my
cart") routed like any message (17.3).

### 10.6 Their room: walls, fit, placement and the next size

What the customer says about their room is recorded by whoever hears it -
Sara, Nora or Salman - with `note_room`: its kind, length, width, doorway, and
each wall by their own name for it ("the TV wall"), its length and what is on
it (`WallFeature`: door, window, TV point, radiator, built-in, keep free). It is
kept on `room_project` (`geometry`, `layout`), merged wall by wall - a wall said
again keeps what it does not restate - and builds nothing. It is asked once,
after something has been shown, when sizes start to decide: a second sofa, a
rug, a whole room.

**Asked as one plain question** - "What's your room size?" - answered in words,
with no choices: never the doors, windows, the TV or the walls. The designer
works with the size; walls the customer mentions on their own are still
recorded (known issue 35).

**A fit check is a form** (docs/fit-form-plan.md, behaviour simulator scenario
01, 2026-12-29). "Will it fit?" about one product, with no room size on record,
is Nora's `ask_fit_form`: one small form beneath her one-line reply - which room
it is for (the rooms the store furnishes; left off when the room is known, or the
kind belongs to one room only), the room's length and width (two number boxes,
required for Check fit), a box for anything else - with Check fit and Skip for
now. Code builds it (`app/services/fit_form.py`); a product with no listed size
is refused (`no_listed_size`), and a room size on record is measured at once
(`room_size_known`). The product is put in focus when the form is shown. Its
answers come as one tap (`ChatRequest.fit_form_action`, read back against
`AgentStateV1.fit_form`): the room and size are saved as `note_room` would before
Nora runs (never giving up a room being designed or in the cart), and the turn
goes straight to her, who measures with `measure_fit`. Skip for now shows the
product's card again (`product_details`) with one short line, nothing about fit,
and the chips a fitting answer closes on.
No chip after either offers the fit check again. **A fit answer asks nothing**
(not where it goes or what faces it - placement is her advice): `measure_fit` of
one product shows its card, in focus (never over a room being designed), and the
answer closes on `card_actions` for it - "Add this to cart", "Visualize it in my
room" and "Show similar products" when it fits, "<Kind> that fit my room" first
when it does not (2026-12-29). A product already in the cart that fits closes on
"Go to my cart", "Visualize it in my room" and "Show what goes with it" -
Salman's grid of what goes with it (2026-12-30).

**Code measures; Nora judges** (`app/services/fit.py`):

- each piece against each wall and doorway: a wall against its longer floor
  side, a doorway against the smaller of its shorter side and height (15.1);
  a size not listed is said to be unknown, never guessed;
- how much of the floor the chosen pieces take, and each card beside them,
  only when every size is known.

A search in a known room carries `room_fit` per card. `measure_fit` (Nora)
gives the pieces asked about against each wall and doorway (`measured_fit`),
what is already theirs and the floor it takes - the only figures of fit an
agent may quote. Nora judges and keeps her decisions with
`record_design_notes` (needs a room on record):

- **`placements`** - which of their walls each piece goes on, what beside it,
  and why, in words only (no figures), and only for walls they described;
- **`next_sizes`** - the size the next pieces should be for their room and what
  they chose (a rug's longer side, a coffee table's length), as ranges in whole
  centimetres with a reason, for approved kinds only (the family is filed by
  the registry).

A placement with a figure in it, or a size that is out of order, has a figure
in its reason or names a kind outside the vocabulary, is dropped on its own;
the rest stands (21.1). The tool echoes no figure she wrote. Both are kept on
the room (`room_project.placements`, `room_project.next_sizes`, newest per
kind) and shown in every agent's brief, so a later turn searches at her size
rather than one an agent made up: `search_products` `designer_size` orders by
closeness to her longer side, never filters and never becomes a product fact,
and the reply says why that size suits their room (`size_reason`). Whether a
piece works there is never stated beyond what was measured.

`note_room` never gives up a room being designed or in the cart for another
(`another_room_in_progress`); the same room in other words ("the lounge") keeps
its walls; another room starts with no size, walls or sizes of its own. Walls
and doorways are measured apart (at most four walls and two doorways), so a
doorway is always checked.


## 11. Single-Product Discovery Flow

Use PostgreSQL first, then Pinecone conditionally.

```text
User query
    -> LLM query understanding (language -> structured commerce interpretation)
    -> deterministic taxonomy validation
    -> classify constraints
    -> PostgreSQL structured search
    -> enough good candidates?
        -> no: controlled relaxation -> PostgreSQL again
        -> yes: determine whether semantic ranking adds value
    -> Pinecone only when semantic/fuzzy ranking is useful
    -> final ranking
    -> the agent explains trade-offs and presents results
```

PostgreSQL decides structured eligibility.

Pinecone ranks semantic closeness when needed.

Do not call Pinecone for every query by default.

Examples where PostgreSQL may be enough:

- 3-seater sofa under SAR 6,000
- active dining tables under a strict price ceiling

Examples where Pinecone adds value:

- elegant and warm but not bulky
- Scandinavian but softer
- cozy reading chair
- something similar in feel to a selected product

---

## 12. Product Search Contracts

Define typed Pydantic contracts before writing agent prompts.

At minimum, model concepts such as:

- `ProductSearchRequest` - defined for structured discovery (see 12.1)
- `SearchConstraint` - architectural concept; see 12.2
- `ProductCandidate`
- `ProductSearchResult`
- `AgentState`
- `RetailerContext`
- `CatalogCapabilities`
- `InteriorDesignRequest`
- `InteriorDesignPlan`
- `BundleItem`
- `RoomBundle`
- `ToolResult`

Keep transport schemas and internal/domain schemas clearly named when their responsibilities differ.

Do not pass arbitrary dictionaries between layers when a stable typed contract exists.

### 12.1 The structured discovery contract

`ProductSearchRequest` is the minimum contract deterministic PostgreSQL
retrieval needs. It carries:

- `commerce_category` (required)
- `commerce_subcategory` (optional, validated as a pair against the registry)
- the types searched beside it, `alongside_subcategories` - each validated as
  a pair, set only by code and never with a measurement - and `single_type`,
  when the customer asked for the type alone (10.2)
- an optional price constraint, with an explicit currency
- an optional seating-capacity constraint
- an optional weight limit (`WeightConstraint`, kilograms, against the store's
  listed `weight_kg`): "art under 3 kg" is answered by the database, a product
  with no listed weight never matches, nothing widens it, and when nothing meets
  it `set_aside` says what dropping it would find
- `on_discount` and `rating_at_least`, only when the customer asks (section 37):
  a discount is the same checked reduction the cards show, in SQL; a rating
  counts where the store gives one, never from a count of 0. Neither is widened,
  and nothing met is offered set aside (`set_aside`)
- exact colour and style requirements (see 12.4)
- features they insist on (section 39), only while those are on
- a bounded `limit`, defaulted and capped from configuration
- a `sort` drawn from a closed set of deterministic orderings

It carries **no retailer identity**. Scope comes only from `RetailerContext`
(section 8), so the request type cannot express a store at all.

Material and semantic text are deliberately absent. They arrive with the
milestones that use them, designed against real requirements rather than guessed
at now.

It also carries measurements, as customer-facing roles with values already in
centimetres (15.1), and at most one constraint per role. It carries no strength,
no tolerance and no relaxation metadata of any kind: how firmly each measurement
was expressed lives on the semantics beside it (13.2).

Do not add speculative query-understanding fields such as:

- customer priorities
- intent scores
- confidence scores
- reasoning traces
- exclusions
- ambiguity metadata

unless they have been explicitly approved.

There is no relevance score anywhere in the discovery result. Nothing ranks
candidates yet, and an eligible set must never be presented as a ranked one.

Query understanding returns one of four typed outcomes, never a guess:

- a resolved search - the request, the constraint semantics of section 13, and
  any semantic preferences (see 12.4)
- an unresolved strict requirement - they were strict about something the
  catalog cannot guarantee (see 12.4)
- an unsupported requirement - the customer explicitly asked for something the
  search engine cannot enforce (see 12.3)
- a clarification - one question must be answered first

### 12.2 `SearchConstraint` is a concept, not a base class

The name stays approved as an architectural idea: a typed, validated
restriction on a structured search.

It is deliberately **not** implemented as a shared base class. Price and
seating capacity have different value types, different validation rules and
different SQL, and an abstraction over two members would hide that without
removing duplication. Concrete constraints - a price constraint and a seating
capacity constraint - are the implementation of the concept.

Extract a common type when a third constraint shows what it should actually
share. Do not create the abstraction ahead of that evidence.

---

### 12.3 Unsupported requirements are never silently dropped

The catalog carries dimension data that structured search cannot always
filter on. When a customer asks for a measurement the stored data cannot
answer, the result must say so. It is a distinct outcome type, not a flag, so
that a caller which only handles the resolved case cannot mistakenly present
the results as satisfying the whole request. It still carries the agent's
description and the colour and style preferences (`semantic_text`,
`semantic_preferences`), so the search ranks by them; only what could not be
applied is left out, and said.

A material is never unenforceable and never a filter - "a wool rug", "something
velvet", even "only solid wood": it is descriptive wording that ranks by
meaning, and the reply says which cards are made of it from each card's main
material (section 5) or the store's words, quoted as the store's - never that a
piece is made of it otherwise. A material named as unsupported is ignored.

The customer's answers to the agent's questions are part of the search: what
fits a field goes there, and the rest (shape, material, theme, feel, use) goes
in `semantic_text`, which is kept with the search so its pages rank by it.

Colour and style are no longer among these: they are handled by 12.4.

### 12.4 Colour and style: exact requirement or semantic preference

Colour and style are controlled vocabularies, stored per product:

- colour in `core_product.main_color`, one approved value per product
- style in `core_product.styles`, approved values comma-separated

The vocabulary is the database's `product_attribute_value` table - every
colour, style and material with its Arabic name, kept by the product-data
pipeline - read at startup and every few minutes (14.1). A value still waiting
for its Arabic name (`vocabulary_pending`) is live too (`app/taxonomy/tables.py`),
shown in English until its Arabic arrives and logged by name
(`vocabulary_values_in_english`). Only the tables are read, never the products:
a value products carry that no table names (written outside the pipeline) is
not offered, searched or leaned to - the product is still found and shown. A
value is never restated in a prompt, an enum, a validator or a test; a stored
value that reads like one in the table keeps the table's spelling. Which values a store carries for a
kind is its shelf, read per store.
Style values contain no spaces, which is what allows a stored string to be
split into exact tokens whatever spacing a merchant used.

A colour or style a customer mentions plays one of two roles, and confusing
them is the mistake to avoid.

**Ordinary shopping language is a preference, not a filter.** "I want a beige
sofa" says what they are drawn to, not what to hide from them. Filtering it
would discard products they might well have chosen. It becomes a semantic
preference, preserved for ranking, and no filter is applied.

**Only explicitly strict language becomes an exact filter** - "only beige",
"it must be Japandi", "nothing else". The customer has ruled the alternatives
out, so excluding them is what they asked for.

This is deliberately the opposite default from price and capacity (13.1),
where an unqualified bound is locked. A budget states a limit; a colour states
a liking.

Matching is exact:

- several colours are alternatives - any one satisfies the requirement
- several styles are all required - the product must carry every one
- a NULL colour, or absent styles, never satisfies a requirement
- style matching is by token, never by substring, so `Modern` must not match
  `Modern_Classic` or `Rustic_Modern`

**Customer words are translated onto the vocabulary by the model, never by
code.** The model interprets what the customer described and chooses every
approved value that fits - one-to-many: "dark grey" is Grey and Charcoal,
"something lighter" is the approved colours lighter than the cards on screen.
It is given the approved lists and its response schema only admits those
values (the search tool's arguments), so it cannot write
a value that does not exist. There are no tone tags and no synonym table:
customers say "warm", "earthy", "moody", and only the model's reading covers
that. Application code only normalises spelling (case, spacing, "_", "-") and
never maps one word onto another.

When nothing approved fits, the customer's own words are kept, and:

- as a preference, they rank by meaning (Pinecone);
- as a strict requirement, no product can match exactly, so the search runs
  without it as the last resort below, and the reply says plainly that
  nothing matched. It is never turned into a question about whether to show
  alternatives - the catalog, not the customer, answers that.

**Preferences order, they never filter.** Products whose stored colour or style
matches a preference come first, then semantic similarity. With an explicit
sort ("the cheapest beige"), matching products come first in price order, then
the rest in price order - nothing is hidden.

**A strict requirement filters, and is lifted only as a last resort.** If even
one product matches, only the matches are shown, however few. Only when nothing
matches - after every other permitted widening (13.5) - is the colour or style
filter lifted: every other constraint is kept, the requested values rank the
closest first, the lift is recorded as a `color`/`style` relaxation with an
exact-match count of zero, and the reply must say plainly that nothing matched
and that these are the closest. A lifted requirement is never presented as met.

Mixed strict requests follow the matching rules above: in "only red or beige",
beige satisfies the request (colours are alternatives), so red becomes a
preference and nothing is disclosed as unmatched; in "Modern and cottagecore",
a Modern-only piece does not satisfy it (styles are all required), so the
unexpressible style is reported as unmatched.

Each card the agent is given carries its stored colour and styles. When no
card carries one the customer asked or wished for, the reply says so - it never
describes the cards as that colour.

## 13. Constraint Semantics

The discovery system must record how firmly the customer expressed each
constraint, so that later relaxation can tell what it is allowed to change.

Three states, and no more:

- `locked` - an explicit requirement or bound; never relax
- `preferred` - explicitly a preference rather than a necessity
- `approximate` - the customer said the figure itself was loose

There is no fourth `open` state. A constraint the customer did not express is
simply absent, and absence already means "freely adjustable".

Examples:

- "cannot spend more than 6000" / "maximum 6000" -> `locked`
- "I'd prefer to stay under 6000" -> `preferred`
- "around 6000" -> `approximate`
- "I need a 3-seater" -> `locked`
- "roughly four seats" -> `approximate`

### 13.1 Unqualified means locked

A constraint stated without softening language is `locked`. "under 5000" is a
requirement, not a preference.

This default is deliberately conservative: reading an unqualified bound as
merely preferred would let a later policy quietly spend more than the customer
allowed. Do not infer `preferred` from a conversational tone - only from words
that actually soften the commitment.

### 13.2 Semantics are separate from execution

`ProductSearchRequest` is the exact query to execute and carries no relaxation
metadata. Constraint strength travels alongside it, on the query-understanding
result:

```text
ResolvedSearch
├── request:   ProductSearchRequest   what PostgreSQL should execute
└── semantics: ConstraintSemantics    how the customer expressed it
```

Product Discovery consumes only the request and has no knowledge of constraint
strength. It executes what it is given, exactly.

The split is a rule about content, not only about layout. The request holds the
facts PostgreSQL needs and nothing else; the semantics hold what a future policy
is permitted to change. Neither duplicates the other, so there are never two
figures that could disagree.

Price, capacity and the subcategory are singular, so each is one field. A
measurement is not: one message may carry several, and they are recorded **per
`DimensionRole`** rather than as a single figure for the query. A pair of sides
carries one strength for the pair, recorded separately again.

```text
ResolvedSearch
├── request.dimensions          OVERALL_WIDTH TARGET 220   DEPTH MAX 100
└── semantics.dimensions        OVERALL_WIDTH APPROXIMATE  DEPTH LOCKED
```

**One query may hold measurements of different firmness.** "Around 220 cm wide
but it must be under 100 cm deep" is an ordinary request, and a single strength
shared across the query could not express it - it would either widen a bound the
customer locked or refuse to widen one they offered.

Because the two structures are separate, their correspondence is an invariant
the contracts enforce at construction: every request dimension has exactly one
recorded strength, no strength is recorded for a dimension the request does not
carry, and a role appears at most once on each side. Looking a strength up is
therefore by role, never by position, and a role that was never recorded raises
rather than returning a default - a missing strength read as consent is exactly
how a locked bound would get widened.

**Knowing is not acting.** Relaxation can now read a measurement's strength; it
still widens no measurement at all. `LOCKED`, `PREFERRED` and `APPROXIMATE` say
what the customer committed to. They are not tolerances, they imply no
percentage, and no dimension tolerance is approved.

A measurement the catalog refuses (15.1) keeps the strength it was stated with,
as provenance. Nothing relaxes on it: the measurement was never applied, so
there is no result to widen.

### 13.3 The product category is not relaxable

Constraint strength is recorded for subcategory, price bounds, seating capacity
bounds, each stated measurement and any planar pair.

`commerce_category` has no strength and is never relaxed. The product family is
the customer's basic intent: someone asking for lighting has not asked for
tables, and no relaxation policy may decide otherwise.

### 13.4 Recording is not relaxing

Query understanding records semantics. It does not act on them, and neither
does discovery. A search that returns nothing is not silently changed - no
widened budget, no dropped capacity, no substituted subcategory - except
through the controlled, disclosed relaxation of 13.5, including the colour and
style last resort of 12.4.

An approximate bound is executed as the exact bound the customer named, which
is narrower than their intent and therefore safe: it cannot return something
they excluded. Widening it is the relaxation layer's job, using the
`approximate` marker as its licence.

Never silently violate locked constraints.

If a relaxed result is ever presented, the replying agent must explain the
trade-off clearly.

### 13.5 Controlled relaxation

Relaxation is a separate layer above Product Discovery, not a step inside it.
It is deterministic: no model is consulted, no customer language is read, and
no conversation history is involved. It reads the structured meaning query
understanding already produced and re-runs the existing exact search.

**The customer's exact request always runs first.** Even when every constraint
is approximate, nothing is pre-relaxed - their own question is worth asking
before any other. Widening begins only if that search returns fewer than the
configured target, and stops the moment the unique pool reaches it, so the
mildest widening that suffices is the one that stands.

Permission comes from constraint semantics alone:

- `locked` is never relaxed
- `approximate` is offered before `preferred`
- a missing strength is treated as locked; absent metadata is never consent

What may widen, and by how much:

- **Price** rises or falls by 10%, then 20%, of the **original** figure. Steps
  accumulate but percentages never compound: 5000 becomes 5500 then 6000, never
  6600. A bound is never removed, a floor never passes zero, and the currency
  never changes.
- **Seating capacity** moves by one seat, once. The filter is never removed: a
  NULL capacity means *unverified*, not *any*, so dropping it would release
  products whose capacity nobody confirmed.
- **The commerce category never moves**, under any strength.
- **The subcategory is not automatically widened either**, even when soft.
  Replacing one subcategory with another needs an approved alternative policy,
  and none exists. Its recorded strength is preserved for that future decision.

- **A measurement widens only where the policy permits it** (15.2) - read by
  side, a loose size of any kind - by 5% then 10% of the original, and a
  target widens symmetrically about its figure rather than becoming a ceiling.
- **A strict colour or style is the one exception to "locked never relaxes",
  and only as a last resort** (12.4): when the pool is still empty after every
  permitted widening, that filter alone is lifted, everything else is kept, and
  the lift is always recorded and disclosed. A requirement some product meets
  is never lifted. A strict value no approved value expresses cannot match at
  all, so its exact attempt is recorded as zero and the lift runs at once.
- **Sizes nothing meets are answered with the closest, on a customer's own
  search** - the other exception, and only as a last resort, after the colour
  or style one: their sizes widen by a share of their own figures, band by band
  (`relaxation.closest_size_steps`, 20%, 35%, 50% - a pair as its shorter and
  longer side), nearest band first, until enough are found, and to any size
  only if even the widest band finds none. Everything else they asked is kept.
  Each band is recorded (`ClosestSizeChange`: what they asked, how far) and the
  reply says there is none at exactly their size and these are the closest -
  never that they are their size, and never a question first. A room piece's
  options never do it: their size is the designer's floor (10.1).

Within one strength, price is offered before seating, and measurements come
last. With two price steps, one seating step and two dimension steps per
strength, at most ten widened attempts can follow the exact search, plus the
single colour/style last resort and the closest-size bands.

Only a fully resolved search may be relaxed. A request carrying an unsupported
requirement (material, an unreliable measurement), or one awaiting
clarification, must be settled conversationally first.

Paging ("show me more") excludes products already seen from the same request.
The same search stated again - criteria, firmness, leanings and words alike -
is its next page, whichever tool ran it (`next_page_of_the_search_on_screen`),
so the cards just shown never come back. Any change to the request's criteria
starts a fresh set: exclusions from paging do not carry into a refined search.

**A size belongs to the product type it was given for.** 60 cm for a side table
says nothing about a coffee table, so a measurement never follows the customer
to a different type - not even one the registry could measure the same way.
Each type's sizes are saved in session state
(`CustomerPreferenceState.measurements_by_type`) after a search the customer
asked for has run - a room plan's, a companion's or a similar-product search
never saves. Returning to a type, or a new
search for it that states no size of its own, brings its sizes back and the
reply says so (`earlier_sizes_applied`); a size stated now is used exactly, not
blended with the saved one. "Any size is fine" on the way back is the search's
`earlier_sizes: false`. A search that is ours - what goes with a pick, more
like this - neither brings sizes back nor saves them. A size the search could
not apply is reported (`sizes_not_applied`), so the reply never presents it as
met.
Room measurements are a different fact - they belong to the room and always
carry.

**A budget belongs to its kind too** (docs/product-form-plan.md). 4,000 for a
sofa says nothing about a rug: it is saved beside the kind's sizes (the same
entry, `SavedMeasurements.price`, kept with its strength) after a search the
customer asked Sara for (a limit Nora or Salman set is often the room's
budget left, never saved as the shopper's), comes back on that kind's next
search that names none (`earlier_budget_applied`, said once), and is shown to
every agent (`budgets`, `applies_to: kind`). "Price doesn't matter" is
`earlier_budget: false` on the search, `ask_about` and the form. It is this
chat's only: a new chat asks it again and never searches with the old one
(`shopper_record.sizes_only`). Their shopper record keeps the newest per kind
(`ShopperMemory.budgets`, in this store only), shown to every agent as
`known_from_before.budgets`: said back only when they ask what their budget
was, and used only once they say it still holds. Each budget given is logged
(`shopper_budget`) for analytics. Within the chat a kind with one is not asked its
budget again (the form leaves it off, and `ask_about` narrows what it comes in
to what that budget buys).

The original request is preserved unchanged beside the final one, and every
product records the attempt at which it first became eligible. That depth is
provenance, not a score - **nothing in relaxation ranks anything**.

Reaching the end of the permitted widenings without meeting the target is a
valid outcome, not an error. The catalog may simply not hold enough.

**Nothing found is never a dead end.** When even the widest permitted search is
empty, the relaxation layer also counts what each of the customer's own
requirements, set aside alone, would find (`set_aside`: price, seats, each
measurement, a size pair, strict colour, strict style - never the product
type), and for a budget nothing meets, the nearest real price in their
currency. Only on a customer search, never for room optimisation. Sizes are
answered with the closest instead (above), so a search held back only by its
sizes is never empty. The reply
offers the most useful one as a question they can say yes to ("sofas here start
at 990 SAR - shall I show you the most affordable ones?"). Nothing is set aside
for them: that stays their decision.

---

## 14. Taxonomy Registry and Query Understanding

Never pass raw customer category words directly into SQL.

Two components, with a hard line between them:

- the **taxonomy registry** defines the approved vocabulary
- **query understanding** decides what the customer meant

The LLM does the second. It never does the first.

### 14.1 The taxonomy registry

The registry is the authoritative, version-controlled definition of the
approved `commerce_category` -> `commerce_subcategory` relationships, for
example:

```text
seating  -> sofa, chair, lounge-chair, office-chair, recliner, ...
tables   -> center-table, service-table, nightstand, console, tv-table
```

Requirements:

- keep it in the database - `commerce_category` and `commerce_subcategory`
  (each kind filed under one family by `category_id`, each with its Arabic
  name), kept by the product-data pipeline - not in environment variables, not
  in a file and not scattered through Python. It is the one source: there is no
  YAML copy
- read it at startup and again every `vocabulary.refresh_every_s` (5 minutes)
  while the service runs (`app/core/vocabulary.py`): a change - a type, a value,
  an Arabic name - is built with everything checked against it (the reviewed
  files, the agents' tools) and swapped into the app's resources in one step,
  so a turn uses one vocabulary from start to end and the next turn the new
  one. The rows are the pipeline's and trusted as they are, like a store's
  prices: nothing in them is refused, a value with no Arabic name reads in
  English, and a row that cannot be used at all is left out and logged
  (`build_vocabulary`). Nothing in the tables stops the service: a database
  that cannot be read at startup is answered from the last good copy (Redis,
  saved after every good read); during a check, or a change that clashes with
  a reviewed file, the vocabulary in use stays. Only a first start with no
  database and no copy waits (`vocabulary.startup_wait_s`) and then fails. Only
  the tables and the waiting list are read - and, beyond them, the family and
  type pairs live products carry that no table names (`ObservedRow`, at most
  `vocabulary.observed_types_max`, most stocked first, 0 for none): kinds the
  pipeline filed a product under because no family could hold it. Those are
  live like any type, in English until they have a row; a placeholder
  ("other"), a non-slug, or a type the tables file under another family is left
  out. Names only - no product, price or count is read. The types no
  reviewed file names also carry their model-written profiles (section 10),
  read beside the tables. Its
  version is a fingerprint of what was read (`db-...`), so the caches keyed by
  it (the store's shelf) change exactly when the vocabulary does; a kept
  cross-sell plan is keyed by Nora's instructions alone, since the vocabulary
  only ever gains values. Tests build it from a snapshot of the tables
  (`tests/fixtures/vocabulary.json`, refreshed with
  `uv run python -m tests.fixtures.vocabulary --refresh`)
- make it straightforward to extend with new approved values
- expose it to application code as a typed, queryable structure

Do not hardcode category/subcategory relationships throughout business logic.

```text
THE TAXONOMY REGISTRY DEFINES THE VOCABULARY.
APPLICATION CODE ENFORCES IT.
```

### 14.2 Query understanding is LLM-first

Customer language is open-ended and contextual. Correctness must **not** depend
on maintaining a large deterministic synonym or alias dictionary such as
`couch -> sofa` or `bedside table -> nightstand`.

Customers say things like:

- "I need a couch for four people"
- "something compact for me and my wife"
- "a small table beside my bed"
- "something next to my sofa for a lamp"
- "a chair where I can put my feet up"
- "something comfortable for reading"

Semantic interpretation of product language belongs to the LLM, using
conversation context. The intended flow is:

```text
User message
    -> LLM interprets customer intent using conversation context
    -> structured commerce interpretation
    -> deterministic taxonomy validation
    -> valid structured intent
    -> Product Discovery
```

The LLM may determine values such as `commerce_category`,
`commerce_subcategory`, `seating_capacity` when applicable, and `material` when
applicable. For example:

- "I need a couch for four people" -> `seating` / `sofa`, seating capacity `4`
- "I need a small table beside my bed" -> `tables` / `nightstand`
- "I need a small table beside my sofa" -> `tables` / `service-table`

The bed/sofa distinction is deliberately an LLM reasoning task. No hardcoded
`couch -> sofa` alias is required for any of these.

Small deterministic text normalization remains acceptable and belongs in
application code:

- whitespace normalization
- casing normalization
- punctuation handling
- numeric parsing
- measurement/unit parsing

If a small alias list is introduced later as a performance or cost
optimization, it must be optional and must never be required for correctness.

Do not build a large synonym registry.

### 14.3 The LLM does not own the taxonomy

The LLM interprets language. It must never invent taxonomy values.

`seating` / `sofa` may be valid. `living-room-furniture` / `luxury-couch` must
be rejected when those values are not in the approved taxonomy.

After interpretation, deterministic application code validates:

1. Is the `commerce_category` approved?
2. Is the `commerce_subcategory` approved **under that category**?
3. Are the applicable structured commerce attributes valid?

An unsupported value must never:

- reach SQL
- be persisted
- silently become a new taxonomy value

Rejection is handled by bounded correction or clarification behaviour, never by
accepting the invented value.

### 14.4 Category scopes subcategory

The hierarchy constrains model output. Conceptually:

```text
User request
    -> identify commerce category
    -> select only among subcategories valid for that category
    -> produce structured result
```

The model must not be able to pair `seating` / `chandelier`, or
`lighting` / `sofa`.

This does not require two LLM calls. A single structured call may perform the
interpretation, provided the output is validated deterministically against the
taxonomy afterwards.

### 14.5 Ambiguity

The LLM must not invent certainty.

"Show me a table." may support `commerce_category = tables` while giving no
basis to choose between `center-table`, `service-table`, `nightstand`,
`console` and `tv-table`.

The architecture must allow the agent to ask one useful
clarification question instead of inventing a subcategory. Guessing a specific
subcategory to avoid asking is a defect.

### 14.6 Responsibility boundaries

```text
A. PRODUCT DATA PREPARATION   (outside the FastAPI agent runtime)
   raw product information -> manual review / data processing
       -> commerce_category, commerce_subcategory, seating_capacity, material

B. QUERY UNDERSTANDING        (agent / query-understanding layer)
   customer natural language -> LLM interpretation
       -> approved commerce taxonomy values + applicable attributes

C. TAXONOMY VALIDATION        (application / domain code)
   structured LLM output -> deterministic validation against approved
       commerce_category -> commerce_subcategory relationships

D. PRODUCT DISCOVERY          (services / repositories)
   validated structured request -> PostgreSQL, then optional semantic ranking
       -> real retailer products
```

---

## 15. PostgreSQL Responsibilities

PostgreSQL is the first structured retrieval layer.

Use it for:

- store scoping
- active status
- commerce category/subcategory
- exact/normalized product-name lookup
- price constraints
- dimensions
- seating capacity
- style/color/material exact constraints when data quality permits
- brand
- other authoritative structured facts

Use parameterized SQL generated by repositories/ORM expressions only.

No string-concatenated SQL from LLM output.

Use indexes appropriate to real query patterns. Inspect existing indexes before adding new ones.

Avoid N+1 query patterns.

Bound candidate sets before downstream semantic work.

### 15.1 Dimension search

A customer says "no wider than 220 cm". What "wide" means depends on the
product: a sofa's width is its along-wall span, which the catalog stores in
`length`, while that sofa's `width` column holds front-to-back depth. There is
no global correspondence.

So the two are kept apart:

- **Physical role** - `LENGTH`, `OVERALL_WIDTH`, `DEPTH`, `HEIGHT` - is what
  the customer means, and the only thing query understanding ever produces.
- **Stored axis** - `length`, `width`, `height` - is a database column, and
  only `dimension_semantics_v1` turns a role into one.

**A model never chooses a column.** It proposes a role; the registry resolves
it. A role the registry does not map for that subcategory is refused, not
answered with a plausible-looking axis.

Support is per subcategory *and* per role. A product type may support height
and not width. **Absence of a role means unsupported, never "guess"**, and the
registry records a machine-readable reason for the refusals it states
deliberately.

**Read by column (`discovery.size_by_side` off), not every product type
qualifies.** Where the store-50 audit found the stored axes unreliable - beds,
whose two planar axes both sit in 190-230 cm with some rows transposed;
sectionals, which record one span or the other - planar filtering is refused.
Read by side, the sides answer it.

**Read by side (`discovery.size_by_side`, on by default).** Merchants put a
piece's floor measurements in either column, so a floor measurement is read as
the piece's **longer or shorter floor side** - the larger or smaller of its two
floor columns - never as a named column. The model says which side the customer
meant (a sofa's width is its long side, a bed's width its short side; depth is
always the short side, enforced in code by `side_of`); it never names a column.
A store's listed size is trusted as it is, like its price: every kind is
searched and compared by its sides, with no list of kinds whose columns are
"unreliable" and no rule per store. A flat thing (`flat_kinds` in
`dimension_semantics_v1.yaml`: a rug, art, a mirror, bedding) is its two
sides - the two largest of its three listed sizes, wherever the store put
them, since the smallest is its thickness (a canvas listed 120 x 2 x 90 is
120 x 90); "tall" or "long" is its longer side, and it has no depth.
A set, a corner sofa or a hanging light is searched by the size the store lists,
and the reply says it is the listed size, never that the whole set or the L is
that size. Off, each role reads the column reviewed for store 50, with the old
refusals.

A **pair of sides** - "a desk 120 x 60", "a sofa 220 by 90" - works the same way
for any kind: the smaller figure is the shorter side, the larger the longer,
each matched within `discovery.pair_tolerance_share` (5%). Rugs keep their exact
unordered match. A pair nothing meets offers what setting it aside
finds - store 50 lists beds by frame size, so "a bed 160 x 200" finds none.
A pair given with no unit is centimetres (`PAIR_UNIT_WHEN_UNSAID`); a single
bare number is still asked about.

**No normalised columns exist.** `length_cm`, `width_cm` and `height_cm` are
not in the database and must not be added. The catalog stores whatever unit the
merchant supplied, and comparison converts in SQL from the same alias and
factor tables the runtime normalizer uses - one source of truth, so a new unit
is added once. An unrecognised or missing unit yields NULL and therefore matches
nothing: a dimension is never assumed to be centimetres.

Filtering happens in the query, before ordering and limiting. Fetching a bounded
page and discarding rows in Python afterwards would lose products the customer
could have had.

**Two failures that look alike and are not:**

- *Ambiguous intent* - "a sofa under 200 cm" names a number but no measurement.
  One question settles it, so it is a clarification.
- *Unsupported data* - "a bed less than 200 cm long" is perfectly clear. Asking
  again cannot make the stored axes reliable, so it is an unsupported dimension
  requirement carrying the role, the value and the reason.

**A target is a target.** "around 220 cm" is a figure to sit near, not a
ceiling, and is never rewritten as a maximum. Exact search seeds it with
equality; widening it is a later milestone. Its kind and its firmness are
separate facts: the request records `TARGET 220`, the semantics record
`APPROXIMATE`, and neither substitutes for the other (13.2).

**Vague size words are not measurements.** Compact, small, low-profile give no
number to quote, so they produce no constraint and invent no threshold. They
guide the product type, and may later serve semantic ranking. **A standard size
name is one** - a single, double, queen or king bed or mattress: everyone reads
it alike, so the model searches its usual width range on the shorter side, from
its own knowledge (no size table in code), approximate, and the reply says how it
read it ("single beds are usually up to 120 cm wide"). A product with no listed
size is never called that size.

Some products have sides with no agreed order: a rug described as 200 x 300 is
the same rug as 300 x 200. The registry marks those subcategories, and their
pair is matched unordered. Three-number input is not supported: no product
family showed a stable enough convention.

Numeric dimensions are deterministic facts and stay outside Pinecone. No
embedding decides whether 218 cm satisfies a 220 cm limit.

Whether a product fits a room, a doorway or a wall is spatial reasoning, and
belongs to the Interior Design Agent rather than product search.

### 15.2 Dimension relaxation is narrow recovery behaviour

Widening a measurement is what happens when the customer's exact request found
too little - not a routine broadening. Measured on the reviewed store-50 data,
86% of bounds already return enough without it, so the policy is deliberately
small and fails closed.

**Read by side (`discovery.size_by_side`), a loose size of any kind widens**
(`EVERY_KIND_DIMENSION_RELAXATION_POLICY`): every role and either side, only
when the customer said it loosely (`approximate` or `preferred`), never a
locked one, and a pair still never step by step - the closest sizes (13.5)
answer a pair nothing meets. Sizes read by side mean the same in every store,
so the store-50 allowlist below no longer decides.

**Read by column, only two pairs relax**: `sofa` and `service-table`, role
`OVERALL_WIDTH`. `LENGTH`, `DEPTH` and `HEIGHT` do not relax for any
subcategory, `OVERALL_WIDTH` does not relax for any other subcategory, and a
carpet's planar pair does not relax at all. A pair absent from the allowlist is
non-relaxable; absence is never read as permission.

That allowlist is **search policy, not product semantics**, so it does not live
in `dimension_semantics_v1`. The registry answers what a customer's physical
role can be trusted to mean in this catalog; the policy answers whether
widening that measurement helps. They change for different reasons.

**The store-50 caveat is part of the policy, not a footnote.** The 5% and 10%
stages were validated against one retailer's 1,036 reviewed products. Nothing
claims they suit another catalog. M8 carries no `store_id` and never branches on
one: scoping dimension policy per retailer is a separate, deferred design.

Permission and magnitude are separate questions. `LOCKED` never relaxes.
`APPROXIMATE` is offered before `PREFERRED`, exactly as for price and seating -
but they widen by the **same** amounts. Ordering expresses which invitation was
clearer; it is not a claim that one customer tolerates more centimetres.

Two stages, 5% then 10%, both computed from the customer's **original** figure.
Percentages accumulate but never compound: 220 widens to 231 then 242, never to
242.55. Every bound moves outward only - a maximum rises, a minimum falls and
never reaches zero, and a range expands each side from its own original bound.

**A target widens around its figure.** "Around 220" becomes [209, 231] then
[198, 242], symmetric by construction. It executes as a band because SQL has no
other way to express nearness, but it does not become a range: the recorded
provenance keeps `kind = TARGET` and the original 220, so a later layer can say
"a little wider than the 220 you wanted" rather than describing an interval the
customer never gave.

Provenance is structured, never prose. One `RelaxableField.DIMENSION` member
carries the field and a `DimensionRole` carries which measurement, so adding a
role never means editing an enum. A widened attempt records the role, the
customer's original kind, the strength, the stage, the original figures and the
bounds actually applied - enough for the replying agent to explain the
trade-off, and nothing that reads as a score.

Relaxation never admits a product whose dimension or unit is missing. That holds
because SQL comparisons against NULL stay unknown however wide the band grows,
not because a rule forbids it.

---

## 16. Pinecone Responsibilities

Pinecone is the semantic ranking/retrieval layer, not the source of truth.

The system already has Pinecone linkage through `pinecone_id` and existing image-embedding infrastructure. Inspect the existing Pinecone code, index schema, metadata, vector dimensions, namespaces, and model assumptions before adding text semantic search.

Do not mix incompatible image and text vectors in one index/vector field merely for convenience.

Text embedding content should include useful semantic product information such as:

- `name_english`
- commerce category
- commerce subcategory
- style
- color
- material when authoritative data exists
- concise semantic product description when/if enrichment exists

Do not rely on embeddings for exact numeric facts such as price or dimensions.

Exact product-name lookup belongs primarily in PostgreSQL/lexical search.

If Pinecone is used after PostgreSQL, restrict semantic ranking to the eligible candidate products and active store scope.

Always preserve `store_id` metadata in vector records as defense-in-depth even when PostgreSQL already scoped candidates.

### 16.1 Semantic ranking decides order, never eligibility

PostgreSQL decides which products a customer may see. Ranking decides only the
sequence, and the contract is built so it cannot do more: the candidate list it
receives is the candidate list it returns, reordered. A returned id outside the
eligible set discards the whole ranking rather than filtering it down - one
wrong id means the scope cannot be trusted.

**Never query the index first.** Eligibility comes from M6/M8, and the index is
restricted to those ids. Searching the catalog semantically and checking the
results against PostgreSQL afterwards is the inverted architecture, and it lets
an embedding decide what exists.

**The whole eligible pool is ranked.** There is no `semantic_candidate_limit`.
The 50-row presentation limit is presentation: reranking the first fifty of a
hundred and seventy-three would leave the best match unreachable, so
`search_eligible_ids` takes no limit at all. Both it and `search` build from one
predicate function, so the ranked set can never be a different set from the
searchable one. If a pool ever exceeds a transport limit, the filter is chunked
and every chunk scored with the **same** query vector - chunking is transport,
not relevance, and no candidate is ever dropped.

**Exact fidelity outranks similarity absolutely.** Ordering is
`relaxation_depth` ascending, then similarity descending, then `product_id`.
Depths are separate buckets, never blended: a product that satisfied the
customer's own request is not displaced by one that needed a widened bound,
whatever an embedding prefers. There is no combined score and no `final_score`.

**An explicit sort is an instruction, not a hint.** "Cheapest" means cheapest;
similarity only orders products the sort leaves tied. The sorts are a closed
list: price either way, `best_rated` (the weighted rating, unreviewed last),
`best_selling` (sales, unsold last) and `biggest_discount` (the checked share
off, undiscounted last), the last three chosen only when the customer asks
(section 37). Exact matches still come before widened ones whatever the
sort: "the most expensive under 2000" never leads with a sofa a widened budget
let in. A semantic shortlist
followed by a price sort is forbidden - measured on store 50, it returned a
1,250 SAR sofa as "cheapest" when a 990 SAR one was eligible.

**Stated colour and style preferences lead, deterministically.** Within each
depth bucket, products whose stored `main_color` or style token matches a
preference come before the rest, then similarity decides. An embedding alone
can place warm stone above charcoal for "dark grey"; the stored value cannot.
With an explicit sort, matching products come first in the sort's order, then
the rest in the same order ("the cheapest beige" is the cheapest of the beige
ones), so nothing is hidden. The same ordering applies when the index is
unavailable.

**The query embedding is built from what M7 already produced**, never from a
second model call. `semantic_text` is the customer's descriptive wording with
the parts the structured fields already captured left out, because price
wording measurably degrades ranking. It feeds the embedding and nothing else:
it can never change a category, a bound, a colour requirement or a retailer.
A request with no fuzzy wording and no preference is not embedded at all -
an embedding would impose an order rather than discover one.

**The customer's own message ranks too** (`ResolvedSearch.customer_words`).
On a search the customer asked for, the message they typed that turn - never a
tap's stand-in words - is added to the query document as "Customer said",
with figures, currency words and units taken out (`ranking_words`: text
cleaning, no interpretation). Their words therefore order the cards even when
the agent's search left them out: "beige king beds" ranks the beige king beds
first though the agent searched only "beds". It is kept with the search, so
its pages rank the same way, and replaced by the next search. Searches that
are ours - what goes with a pick, more like this, the room engine - never take
it, and neither does a message about their home rather than the product ("I have
two cats - show me table lamps"): the agent's `rank_by_their_words` false, or a
note made of it that turn, leaves it out. It orders and never filters: eligibility, an explicit sort, relaxation
depth and stated preferences all stand exactly as above.

**Every failure degrades to deterministic order.** No index, no embedding, no
candidates, or an integrity failure: the eligible products still come back, in
M6/M8 order, with the reason recorded structurally. Discovery never becomes
unavailable because ranking did.

**A missing vector is an indexing gap, not low relevance.** Such a product keeps
its place in its depth bucket after the scored ones, and its similarity is
recorded as absent rather than as zero.

**Hydration re-reads from PostgreSQL.** The index supplies an order and nothing
else; names, prices, URLs, dimensions and commerce fields all come from the
database, and a ranked id the database no longer returns is dropped rather than
served from stale index metadata. Similarity stays internal and never reaches a
customer-facing shape.

---

## 17. Agent Architecture

A supervisor and four agents, built on LangGraph (`app/agents/`).

| Agent | Owns | Tools (`app/agents/tools/`) |
|---|---|---|
| Supervisor | who handles the turn | `transfer_to_<agent>`, `finish` - it never talks to the customer |
| Sara | finding, comparing, the cart, a group's seating one piece at a time | `ask_about`, `ask_product_form`, `search_products`, `more_results`, `what_could_change`, `ask_cheaper_budget`, `leave_out_product`, `more_like_this`, `product_details`, `compare_products`, `add_to_cart`, `remove_from_cart`, `like_product`, `show_cart`, `remember_taste`, `update_goal`, `note_room`, `use_room_from_before`, `forget_me`, `note_about_them`, `note_signal`, `visualize_product`, `visualize_room`, `find_in_photo` - the only owner of the cart's adds, of comparisons, of pictures and of photos |
| Nora | how it looks and whether it works: design, matching, their room, fit and placement, whole rooms | `design_room`, `revise_room_piece`, `measure_fit`, `ask_fit_form`, `record_design_notes`, `cross_sell_advice` (pre-search kinds and direction) and a search `direction` (hers alone), `store_shelf`, `room_piece_options`, `swap_room_piece`, `remove_room_piece`, `set_room_piece`, `accept_over_budget`, `decline_over_budget`, `room_could_add`, `add_to_room`, `change_room`, `show_room`, `search_products`, `more_results`, `leave_out_product`, `product_details`, `remember_taste`, `update_goal`, `note_room`, `use_plan_room`, `look_at_floor_plan` (the floor plan, hers alone), `use_room_from_before`, `forget_me`, `note_about_them`, `note_signal` |
| Salman | what goes with a finished choice, finishing a designed room and its styling, rooms into the cart, value | `what_goes_with` and `add_room_to_cart` (his alone), `store_shelf`, `finish_room`, `search_products`, `more_results`, `leave_out_product`, `more_like_this`, Nora's room-editing tools, `remember_taste`, `product_details`, `update_goal`, `note_room`, `use_room_from_before`, `forget_me`, `note_about_them`, `note_signal` |
| Faysal | the store itself, and an order already placed | `store_policy`, `contact_store`, `look_up_order`, `my_orders`, `ordered_product_details`, `change_order`, `confirm_order_change`, `ask_store_about_order` (section 38), `product_details`, `forget_me`, `note_about_them`, `note_signal` |

**One owner per job.** Only the owner has a job's tools, so no agent can
answer another's question from its own judgement: a design or matching
question that reaches Salman or Sara is handed to Nora, an "add it" that reaches Nora or Salman is
handed to Sara. The supervisor routes by what is asked, never by who spoke last:
"yes", "the second one" or a tapped button is sent to the owner of what it
does, whoever offered it. Every agent also has `calculate` (17.1).

Every agent also has `respond` (its reply to the customer) and `hand_back`
(pass the turn on with a typed reason). A hand-back naming a colleague
(`to`) with a need (`needs_*`) goes straight to them, with what was done this
turn and what they are asked for - no routing call; without one, or back to the
agent who just passed it on, the supervisor decides. The hop limit and the
turn's budget bound both. A turn in which Nora designs a whole room has the
room's limits instead (`agents.room_work_deadline_s`, `room_turn_deadline_s`;
the gateway in front must wait longer), and once its fixes are made the call
that words it runs at `agents.<agent>.wording_reasoning_effort` (unset: the
design's own effort, since at low the wording leaked the work behind the room). `update_goal` and `remember_taste` only keep a
record and may ride in the same step as the reply (`beside_reply`), costing no
model call of their own. The agents work within
`agents.work_deadline_s`; past
it the work stops where it stands, every finished tool's change kept, and the
agent whose hop was under way says what was done and what was not, before
`agents.turn_deadline_s`.

### 17.1 Rules the code enforces, whatever an agent decides

- **Allowlist.** Each tool names its owners; the loop refuses any other agent's
  call before reading it (`app/agents/loop.py`).
- **No record ids in tool arguments.** Products are referenced by their place on
  the customer's screen (`ProductReferenceSelector`); the registry refuses, at
  startup, any tool whose arguments could name a store, product or session.
- **Store scope** comes only from `ToolContext`, built from the request.
- **Approved values only.** Search arguments are the constrained interpretation
  schema, validated by `QueryUnderstandingService.resolve`; room kinds, pieces,
  colours and styles are closed choices. An agent names the product type, and
  its family comes from the registry (`CommerceTaxonomy.category_of`): every
  type is filed under one category, so "bedroom / nightstand" searches
  nightstands - they are filed under tables - instead of being refused.
- **A refusal says what is right.** A call a rule refuses is answered with its
  code and the safe details of why - the values sent and, where the registry
  knows, the correction ("nightstand belongs to tables") - never an id or
  anything internal, so the agent corrects itself instead of guessing.
- **Check before showing.** What a turn's tools find is a draft until the agent
  replies: it checks the cards answer what was asked and searches again if
  not. Rejecting everything, it replies with `show: "unchanged"` - the screen,
  the list "the second one" means and the search behind it stay as they were
  (`keep_screen`), while the rest of the turn's work (cart, likes, goals, room)
  stands. A grid of kinds after a pick, and a room piece's options, are never
  held back this way (10.1, 10.3).
- **Facts from services.** Tools return verified facts; the screen is built
  from tool payloads (`app/agents/screen.py`), never from the reply's words.
- **Figures are references, written in by code** (`app/agents/figures.py`).
  Every number in the session brief and in each tool's facts has a key
  (`cards_on_screen.card2.price`, `cart.totals.sar.total`, `budgets.room.at_most`)
  shown to the agent beside it; the agent writes `{key}`, and code fills in the
  figure, formatted alike everywhere. A key that names no figure is broken
  arguments, corrected in the same hop; anything between braces counts, so a
  malformed one is never sent. Keys never collide: an object in a list is named
  by its identity (card, pick, piece, goal, option, what a budget bounds), else
  by a label unique in its list, else by its place. Only the newest brief is
  cited, and its cards give way once a tool shows a new list; a refused call
  names no figures. A figure is written exactly as the facts hold it, never
  rounded. Only the customer's own numbers and a card's place are typed.
- **Sums are a tool's** (`calculate`, every agent): add, subtract, multiply,
  divide, a floor area from two lengths, a percentage - each input a figure key
  or a number the customer said, the result a new figure. An agent never works
  out a figure itself.
- **Every figure checked**, as a safety net (`app/agents/reply.py`): a number
  must come from a tool's facts, the brief or the customer's words. One
  correction; then only the sentences with such a figure are dropped (a
  question with one goes with its choices), and the fixed reply follows only
  when nothing is left.
- **Budgets.** Handoffs, model calls per turn, tools per hop, and a turn deadline
  (`agents.*` settings). A turn that runs out of steps, or breaks the argument
  rules twice, keeps what its tools already did - each tool's change is staged
  whole, so the state is never half-applied - and the agent who was working gets
  one reply-only call to say plainly what was done and what was not. Only when
  that reply fails too, when a reply's figures fail the check twice, or past the
  deadline, does the turn end on the fixed reply with the stored session
  untouched, spoken by the agent they were talking to. A turn that ran out of
  time asks them to send it again, never to say it another way.
- **Typed handoffs.** Agents never message each other: a hand-back carries a
  typed reason and, at most, the colleague's name. The next agent reads the
  record of what earlier agents' tools did this turn.

### 17.2 Shared memory

One staged `AgentStateV1` per turn (`TurnWork`), changed only through the
reducers in `app/services/agent_state.py`, plus the ordered record of every
tool call. Redis compare-and-set (`save_if_revision`) stays the only store; no
LangGraph checkpointer. Each stored assistant message names the agent who wrote
it (`ConversationMessage.agent`) and the answers it offered to tap
(`ConversationMessage.choices`). Every agent reads the session through one
typed brief built fresh each turn (`SessionBrief`, 10.4) - never the catalogue
beyond what the customer touched. Fields the scripted flow kept are dropped
when an old session is read (`AgentStateV1` and `RoomProjectState` before
validators); the version does not move.

### 17.3 Taps

A screen button (`bundle_action`, `search_action`, `product_action`,
`support_action`) becomes a typed event (`TapEvent` in
`app/agents/screen_actions.py`: the button and the places it named, never an
id) that the supervisor routes like a message, told who offered the button and
each agent's tools - a hint, never a rule about which tool must run. The
console sends a Select as the customer's words ("I've added X to my cart").
Tapping and typing run the same agents, tools and checks.

A button that is a fixed command names the tool it runs (`Tap.runs`); when the
allowlist gives that tool exactly one owner, the turn starts with that agent
and no model guesses - the words a model wrote for the button cannot steer it.
Today a kind chip after a pick (`companion`, `what_goes_with`, Salman's) and
an older screen's Show different options (`what_could_change`, Sara's) do. An add (`added_to_cart`) is routed by its own rules (10.3). Every other
hop, and every typed message, is routed as above.

---

## 18. Orchestration

Two graphs:

```text
outer (app/orchestration/graph.py):
load_session -> run_agents -> persist_session -> build_public_response

team (app/agents/team.py), inside run_agents:
START -> supervisor -> sara | nora | salman | faysal
              ^                    |  model -> tools -> ... -> respond | hand_back
              +---- hand_back -----+
```

The revision is checked before any model call; the reply is checked before
persistence; nothing is returned that was not committed. Both graphs compile
once per process; a request's tools and services travel in the team graph's
state.

---

## 19. Session State

Use Redis for short-term V1 state.

No S3 chat archive in V1.

No cross-session long-term memory in V1. **What a shopper told us in one
store is carried into their next chat there**, as a trial of the shopper profile
(docs/same-store-memory-plan.md): a record beside their cart
(`zory:store:{store_id}:shopper:{shopper}:memory`, `ShopperMemory`), kept as long
as the cart (`session.shopper_cart_ttl_s`) and renewed with it every turn. It
holds the taste they said (colours, styles and main materials, liked or
avoided), the sizes they gave per kind, the budget they gave per kind (said
back when asked, never searched with - 13.5), and their rooms (size, walls, budget,
head count, purpose, what they own, the palette it was designed in, its
designed products, in the cart or finished). Each committed turn writes only
what it changed (`app/services/shopper_record.py`), so an old chat reopened
never puts back what they changed since. A new chat starts with their taste and
sizes in its own state and the record as `from_before`, shown to every agent as
`known_from_before`; a room becomes the chat's room only when they say it is the
same one (`use_room_from_before`), and its budget only once they confirm it. A
guest who signs in brings theirs (known issue 43): each colour, style, material,
size kind, room, note and the name keeps when it was said (`said_at`), and
the newer word wins, a thing with no time counting as the older; what either
side said before the other's "forget everything" stays out, and a guest's
forget forgets the account too, here and in their cross-store copy. The chat
they bring joins what the account knows on its next load, reads their
cross-store copy, and its next reply welcomes them back once
(`known_from_before.just_signed_in`). "Forget
everything about me" is `forget_me` (every agent): the record is deleted when
the turn is saved, and this chat's taste, sizes, record and what they passed on
or were shown go with it - their cart and liked items stay. What was said before
it leaves what the agents read (each saved message keeps when it was saved,
`ConversationMessage.at`; the summary when its oldest message was,
`summary_from`): this chat keeps only the exchange that asked, and a chat open
elsewhere, or one brought in at sign-in, drops what it said before the forget as
it next loads (`history_summary.said_since`), so an agent never learns the
forgotten again from old messages. The shopper's own screen keeps the whole
chat; a message saved before times were kept counts as said before. What they tell us
about their home and life - who lives there, the home, practical needs, other
likes, the delivery city - is kept as short notes in their own words
(`note_about_them`, every agent; no figures), with their first name: shown to
every agent as `about_them`, carried like their taste, guiding and never
filtering. A need it implies is the agent's to act on: `search_products`
`materials_to_avoid` puts delicate fabrics last for a cat, glass for small
children. How they feel in a chat - a price too high, something they dislike,
unsure of style, a size worry, hesitating, in a hurry, wanting a person - is
noted as a signal (`note_signal`, every agent), and what they do - turned down
product after product, list after list with nothing liked or added, the same
products compared again - is counted by code as each turn is saved
(`app/services/chat_signals.py`, limits `session.signals`): past a limit the
chat is going in circles, counted silently for phase 2 - no agent is told, and
nothing they say or show changes. Every agent reacts to what the shopper said,
in this chat only (`signals` in the brief); none carries into another chat. Each is kept with
the shopper's memory as an event (`ShopperMemory.events`, the newest
`session.signals.events_kept`; kind, product, a fixed word of what they disliked,
time - never their own words) and logged (`chat_signal`), for phase 2's
permanent storage and analytics; a guest who signs in brings theirs, and
forgetting everything takes them too. Only searches the shopper asked for count
toward going in circles - never a room piece's options or a grid of what goes
with a pick. "For this one,
ignore my usual taste" forgets nothing: `search_products` `without_their_taste`
sets their taste aside for that search and its pages. Durable storage is
phase 2.

**The conversation's window and its rolling summary**
(`app/services/history_summary.py`). The last `session.max_history_messages`
(40) messages are kept word for word, and each agent reads up to
`agents.history_messages` of them. The turn whose exchange would reach the
window folds the oldest `session.summary.fold_messages` (10) into one rolling
summary (`ConversationContext.earlier_summary`): made beside the agents' work by
its own model call (`session.summary.*`), and saved in the same write that
removes the messages it replaces. A finished reply waits for it at most
`summary.wait_after_turn_s` (3 s); not ready, or failed for any reason - a
defect included, logged - the turn is saved unfolded and the next folds instead. The summary is written in the customer's language, so nothing is lost in translation, and is words only - a digit is asked for again once, then
the summary is given up - because budgets, sizes, seats and prices are kept
exactly in the state. Every agent and the supervisor read it before the
messages, as data, with the state right where they disagree. A summary that
fails or is too slow drops nothing: the turn is saved unfolded and the next
tries again, the messages kept up to `summary.hard_cap_messages` (50). With
summaries off, the oldest messages are dropped at the window. The summary lives
and expires with the session; it is not an archive.

Suggested session state concepts:

- session ID
- store ID
- current goal
- current intent
- room type
- room dimensions
- budget
- style preferences
- color preferences
- material preferences
- product constraints
- viewed product IDs
- selected product IDs
- rejected product IDs
- rejection reasons
- bundle items and per-item status
- current recommendation context

Key Redis data by store + session to reduce accidental cross-store collisions.

Example conceptual key:

```text
zory:store:{store_id}:session:{session_id}
```

TTL must be configurable.

Do not conflate Redis memory lifetime with any future commercial/billing engagement-session definition.

---

## 20. Guardrails and Sensitive Information

Guardrails are mandatory in V1 even though authentication is postponed.

Do not rely only on prompts for security.

### 20.1 Input guardrails

Validate:

- request shape
- message size
- session/store context
- tool eligibility
- suspicious prompt-injection attempts where relevant

Treat user input, merchant text, product descriptions, retrieved content, and external content as untrusted data, not instructions.

### 20.2 Tool guardrails

Use a strict tool allowlist.

The LLM must not have:

- arbitrary SQL
- shell access
- filesystem access
- unrestricted HTTP calls
- unrestricted database browsing

Store scope must be injected by application code, not provided by model output.

### 20.3 Data minimization

Do not put secrets or unnecessary internal data into prompts.

Agents must never receive:

- database credentials
- Pinecone API keys
- OpenAI API keys
- access tokens
- internal service secrets

Tools/services own credentials internally.

### 20.4 Safe DTOs / allowlisted output

Do not send raw ORM/database rows to the final-response LLM when they contain fields that should not be exposed.

Create explicit safe product/result DTOs containing only fields required for customer responses.

### 20.5 Never reveal

Do not reveal to customers:

- credentials/API keys/tokens
- internal infrastructure URLs
- database connection details
- raw stack traces
- system prompts
- hidden agent instructions
- internal ranking weights
- internal policy/guardrail implementation details that create security risk
- retailer-private configuration
- sensitive cost/margin information
- other retailer/store data
- other session/user data
- hidden debug metadata

### 20.6 Output guardrails

Before returning customer-visible content, validate that:

- product facts are supported by tool/service data
- results belong to the current store scope
- no sensitive fields are present
- no unsupported claims are stated as facts
- no raw errors or internal traces are exposed

If validation fails, block/regenerate/fallback safely.

### 20.7 Authentication caveat

V1 does not implement authentication/authorization.

Store scoping in V1 protects against accidental/model-driven cross-store access, but it is not a replacement for future identity and authorization controls. Do not claim otherwise.

---

## 21. Error Handling

Create a small explicit exception hierarchy for application/domain/integration failures.

Examples:

- invalid search request
- catalog unavailable
- product not found
- store context missing
- Pinecone unavailable
- Redis unavailable
- LLM timeout
- guardrail rejection

Map internal exceptions to safe customer/API responses.

Never return raw exception messages or stack traces to the customer.

Log internal details with correlation/trace IDs.

Do not swallow failures with broad `except Exception: pass` patterns.

Use retries only for transient operations and only with bounded configurable retry policy/backoff.

### 21.1 Unusable model output never reaches the customer as an error

Model output that breaks a contract rule, cannot be read, or cannot be applied
is our failure to understand, not the customer's. It follows one ladder, and
stops at the first step that works:

1. **Normalise** what can be read without guessing: spelling of approved
   values, thousands separators and "5k" for money, "20%" for a percentage.
   Anything ambiguous ("2,5", "5.000" as a price, "1,500 m") is refused, never
   guessed - a misread figure is worse than a refused one. Every figure read
   from model text goes through one reader (`app/core/numbers.py`); a figure in
   an agent's tool arguments is a typed number its schema validates.
2. **One corrective attempt**, told which rules were broken - our own rule text
   and the approved values, never the customer's words or the refused answer.
   The model may then ask the customer one question if their meaning is
   genuinely unclear. An agent gets one correction of broken arguments a
   turn; a turn the agents cannot finish is first worded by the agent who was
   working, keeping the work its tools did (17.1).
3. **Fall back** to a fixed, friendly "please say it another way" reply, with
   the conversation state exactly as it was before the turn. No model call,
   nothing half-applied. For the agent team, a turn stopped by a rule first gets
   one worded reply that keeps the work its tools completed (17.1); the fixed
   reply follows only when that fails.

Only outages (database, provider, index) and genuine defects surface as errors.
Every rejection is logged with the rule that failed, never the offending value.

---

## 22. Observability

Every request should be traceable without logging secrets or excessive personal content.

Track structured fields such as:

- request/trace ID
- session ID
- store ID
- route/intent
- agent/tool called
- latency per operation
- PostgreSQL candidate count
- relaxation round/count
- Pinecone used yes/no
- ranking candidate count
- model name/version
- prompt/template version
- errors/retries

Do not log API keys, credentials, full secret-bearing config, or raw sensitive data.

Prefer structured logging over ad-hoc `print()` statements.

**LangSmith traces each turn's steps, never its words** (docs/langsmith.md,
`app/observability/tracing.py`): on once `langsmith.api_key` is set, it sends
each step's name, timing, model, tokens, a tool's outcome code and an error's
type, with the turn's store, session, request id and prompt version. No input,
output, prompt, tool argument or error message is sent - hidden in the client
in code, never by a setting - and `tests/unit/test_tracing.py` runs a real turn
to prove it. A new step is traced with `step()`, its details as `note()`
codes; nothing the customer said is ever a step's name or note.

---

## 23. Suggested Project Structure

Use this as a starting shape; adapt only when the repository already has a stronger established pattern.

```text
app/
├── main.py
├── api/
│   ├── dependencies.py
│   └── routes/
│       ├── health.py
│       └── chat.py
├── core/
│   ├── config.py
│   ├── logging.py
│   ├── exceptions.py
│   └── lifespan.py
├── schemas/
│   ├── agent.py
│   ├── session.py
│   ├── retailer.py
│   ├── product.py
│   ├── discovery.py
│   ├── design.py
│   └── bundle.py
├── agents/
│   ├── team.py             # supervisor + agents (LangGraph)
│   ├── loop.py, views.py, screen.py, reply.py
│   ├── operations/         # search, cart, room engine
│   └── tools/              # each agent's typed tools
├── orchestration/
│   ├── graph.py
│   ├── state.py
│   └── routing.py
├── services/
│   ├── retailer_context.py
│   ├── catalog_capability.py
│   ├── taxonomy.py         # loads the registry; validates interpretations
│   ├── discovery.py
│   ├── relaxation.py
│   ├── ranking.py
│   ├── comparison.py
│   ├── furnishing_planner.py
│   ├── budget_allocator.py
│   └── bundle_optimizer.py
├── repositories/
│   └── products.py
├── integrations/
│   ├── postgres.py
│   ├── redis.py
│   ├── pinecone.py
│   └── llm.py
├── guardrails/
│   ├── input.py
│   ├── tools.py
│   ├── output.py
│   └── public_dto.py
├── prompts/
│   ├── agents/             # the supervisor's and each agent's instructions
│   └── interior_design/
└── observability/
    └── tracing.py

tests/
├── unit/
├── integration/
└── fixtures/

evals/
├── discovery/
├── conversations/
└── whole_room/
```

Avoid creating empty abstraction layers only to match this tree. Add modules when there is real responsibility.

---

## 24. Dependency and Resource Management

Prefer modern Python packaging through `pyproject.toml` with a lock file.

Use FastAPI lifespan management for long-lived application resources such as:

- PostgreSQL engine/pool
- Redis client
- Pinecone client/index handles
- reusable LLM clients where SDK behavior supports it

Do not create a new database/Pinecone/Redis client per request.

Do not use blocking database/network clients inside async request paths unless explicitly isolated.

Centralize integration creation and dependency injection.

Dependencies should be easy to replace with fakes during tests.

---

## 25. API Shape for V1

Keep the initial API small.

At minimum:

- `GET /health`
- `POST /v1/chat`

The cart adds one read: `GET /v1/cart` (section 36).

A chat request should carry only what V1 actually needs, conceptually:

```json
{
  "session_id": "...",
  "store_id": 123,
  "message": "I need a modern sofa under 6000"
}
```

Do not add authentication fields before authentication exists.

Once `store_id` is resolved into request context, downstream agents/tools must consume context rather than accepting arbitrary store IDs from model-generated arguments.

Design the response so structured product/bundle data can coexist with assistant text; do not encode UI as arbitrary LLM-generated HTML.

**Each reply names the agent who wrote it** (`ChatResponse.agent`: `sara`,
`nora`, `salman` or `faysal`), and `ChatResponse.workflow` lists every agent that
worked on the turn, in order (`handoffs`), ending with the one who replied - the
console shows "Sara → Salman". Furniture Finder and room renders are Sara's.

**Room pictures go through the chat** (docs/visualization-in-chat-plan.md):
Sara's `visualize_product` (one product) and `visualize_room` (the room as it
is now - a designed room not yet in the cart as designed, otherwise the cart's
products for one room, asking which room and which products when it cannot
tell; drawn from a camera view, or into the photo they sent),
asked for in words or by the package's picture buttons (`bundle_action`
`visualize`, a fixed command). A picture of one product already in the cart
never offers to add it again: code draws the chips beside it (`RenderShown.chips`,
`app/agents/next_chips.py`, 2026-12-29) - "Design my room around it" (the grid's
rule, 10.3), "Explore matching items" (what goes with it) and "Go to my cart"
(never filled, 10.4) -
and Sara's line asks nothing. One not in the cart still offers to add it or
explore more.

**A photo comes with the message** (docs/photos-and-cart-pictures-plan.md):
`ChatRequest.photo`, prepared by the gateway, room-checked once and kept for the
chat (`AgentStateV1.chat_photo`, `photo_on_record` in every brief). Sara's
`find_in_photo` runs the Furniture Finder on it as the shopper (the gateway
forwards their session on every chat turn), its matches the cards on screen;
`visualize_room` `in_their_photo` draws their cart into it, emptied once. A
photo on its own: Sara asks find or see-my-cart only when it is a room and
there is something to draw, else finds at once; with words, the words decide.
Whether the finder may run is the gateway's `ChatRequest.furniture_finder`, the
same five values as `visualization`.

**A floor plan comes the same way** (`app/schemas/floor_plan.py`): a photo the
room check calls not a room is read once more by a vision model
(`floor_plan.model`; unset, a plan stays an ordinary photo) - is it a floor
plan, and its rooms: each room's name on the plan, the two sizes written on it
(only sizes written, never measured off the drawing; converted through the
catalog's unit table, a misread size dropped) and the sides its doors and
windows are on as drawn. A room photo is never read, so it costs nothing more.
The rooms are kept on the session (`AgentStateV1.floor_plan`, in every brief as
`floor_plan`) and the picture beside it (`...:floor_plan`, moved with the
chat); a plan never replaces the chat's photo, and a photo sent after it is
what "this" means (`sent_last`). The plan is Nora's: `use_plan_room` takes one
of its rooms as the room on record exactly as `note_room` would - its name,
size and the walls with a door or window - so the room form, the design, fit
and pictures use its real size; she says the size she read once, so a misread
is theirs to correct. `look_at_floor_plan` asks the plan what the brief does
not hold (where a window is, a wall's written length), its sizes coming back as
figures. A plan is never searched in or drawn into. Who may draw is the backend gateway's answer on each request
(`ChatRequest.visualization`: `allowed`, `sign_up_required`, `limit_reached`,
`not_included` or `store_unavailable` - its own codes mapped onto these, and an
unknown value read as no picture, never a refused message); every picture
checks it before an image is paid for, and refused, the agent says what it
means. With no answer (the console, local or on stage), every
deployment but prod draws (`visualization.allowed_without_gateway`); a request
with the gateway's answer always follows it. Each reply says `can_visualize` (optional for
the widget: a refused picture is explained, so the buttons may stay). The two picture
endpoints check the same answer. Every picture - from the chat, a button or
Browse Catalogue - is remembered (`AgentStateV1.last_render`): every brief shows
`picture_on_screen`, and "the sofa in that picture" is a `picture_piece`.

`POST /v1/chat/stream` runs the same turn once and sends server-sent events:
`progress` (`{agent, phase}`, never arguments or products) while the agents
work, then exactly one `reply` with the committed `ChatResponse`, or one
`error`. A stream that ends without a reply means the session must be re-read,
never the request replayed.

**The server words what a client shows around products, in the reply's
language** - so a store's widget, like the console, shows it as it is and keeps
no copy of its own (docs/widget-display-contract.md). Each product on the
chat's cards, the product in focus, the products compared, the picks tray and
Browse Catalogue's tiles carries `display`: the name (in Arabic, the store's
`name_arabic` exactly as stored - the English name only where it is empty),
the kind, colour and styles in the vocabulary's words (the `commerce_*` and
`product_attribute_value` tables), and the seats, price and
listed size worded for the language, in Western digits
(`app/services/product_display.py`). Every piece of a room package and of a
seating combination carries `display` too (name, kind, seats, the price of one,
the line total), and its totals the worded new spend and budget. Every chat reply
carries `labels` - every word a client draws around the conversation: the card
buttons, the picks tray, the compare bar, Browse Catalogue's screens, the room package card,
the comparison table, a room picture, and the message a
tapped button puts on the customer's side - with placeholders for the client to
fill (`app/services/card_labels.py`; an Arabic label may leave one out, never add
one). A photo search's pick and a room picture carry `labels` too, and the pick's
cards `display`. The console keeps no words of its own beyond an English
fallback; `GET /v1/labels?language=` answers before any reply has. Browse
Catalogue shows only products filed as a (family, type) pair the vocabulary
holds - the ones the agents can find - and its filters count only those. It takes `language` and words its tiles, filter options
(`label`), room styles (`style_labels` - every style in the vocabulary, since a room's style describes the room, not its products), room types and the currency
(`price.currency_label`) in it. The language is the reply's
(`reply_language`), the session's for the picks endpoint, and English while
`customer_agent.arabic_replies` is off. Display only: every search, filter,
comparison and pick keeps the English values beside it, and the agents reason
in the approved English values. A reply written in Arabic is given each card's
Arabic name (`name_ar` in the session brief), so its words and the cards name a
product alike. A
room package and its renders stay English.

---

## 26. Product Discovery Service Contract

Product Discovery must work independently from the conversational agent.

It should be directly testable with a structured request:

```python
result = await discovery.search(request, retailer_context)
```

Expected responsibilities:

1. validate structured request
2. validate taxonomy values against the approved registry, rejecting anything unapproved
3. apply PostgreSQL structured constraints
4. determine whether semantic ranking is useful
5. query Pinecone only when needed
6. apply deterministic final ranking/business rules
7. return typed results

Product Discovery executes exactly what it is given. It does **not** relax:
judging whether a result is too small, and widening it, belongs to the
controlled relaxation layer above it (section 13.5). Discovery therefore knows
nothing of constraint strength, and must not acquire a dependency on it.

The agents explain results; Product Discovery finds them.

---

## 27. Whole-Room Bundle Service Contract

Whole-room logic must reuse Product Discovery rather than implement separate search logic.

Conceptually:

```text
Interior Design Plan
    -> required/recommended/optional categories
    -> dynamic budget allocation
    -> discovery per category
    -> compatible candidate sets
    -> bundle optimizer
    -> total budget/spatial/design validation
    -> complete room package
```

The bundle optimizer should consider the room globally rather than independently selecting the top product in each category.

A set of individually best products is not automatically the best bundle.

When the user rejects/replaces an item, preserve accepted/locked items and re-optimize only what is allowed to change.

---

### 27.1 Seating for a group

**Shopping, a group is seated one piece at a time** (10.2, 10.5): a seating
goal for the head count, the first piece's seats asked, and after each add the
seats left counted from reviewed capacities - the next piece matched to what
they chose (`match_goal`) and fitted to their room once it is known (10.6). The
agents are never handed a ready-made combination; a product with no recorded
seat count never fills a seat, and "seating for all ten" is said only when the
cart's pieces add up to it.

**In a room**, Nora chooses the seating as a whole (10.1): how many pieces,
which types, the seats each multi-seat piece should have (`seats_each`, an
exact seat filter) and their colours and styles. Code only counts.

- Seats come from reviewed data (`app/taxonomy/seating_v1.yaml`): a recorded
  capacity, or one for every one-seat type. A chaise lounge or recliner may be
  a piece of the room but never counts as a seat (`never_counts_as_seats`).
- The seats the design gives are a fact beside the head count
  (`seats_planned`, `seats_short`), and the built room's are summed from its
  real pieces (`seats`); the reply says the room seats everyone only when
  those add up to it, and says plainly when they fall short.
- Each seating piece keeps its seat filter, so swapping one brings back a
  piece that seats the same.

## 28. Prompt Management

Treat prompts as versioned application assets, not random strings inside business code.

Keep prompts in dedicated files/modules with explicit versions.

Record prompt version/model version in traces where practical.

Keep system prompts focused on reasoning role and constraints; do not embed catalog facts or secrets into prompts.

Avoid giant prompts containing responsibilities that belong to services.

---

## 29. Testing Expectations

Do not consider a feature complete without tests appropriate to its risk.

### Unit tests

Cover deterministic logic such as:

- text normalization (whitespace, casing, punctuation, numeric and unit parsing)
- taxonomy registry loading and validation
- taxonomy validation: approved category, approved subcategory under that category, rejection of unapproved pairs
- constraint classification helpers
- relaxation rules
- ranking calculations
- retailer/store scoping
- safe DTO serialization
- output guardrails
- bundle-lock behavior

### Integration tests

Cover:

- PostgreSQL repositories
- Redis state persistence
- Pinecone adapter behavior using controlled test/mocked infrastructure
- discovery flow across repositories/services

### Agent/evaluation tests

Maintain golden cases for:

- single-product discovery
- strict vs preferred constraints
- no-result relaxation
- general interior-design question with no product search
- whole-room planning
- retailer unsupported category
- feedback such as "I like option 2 but not the color"
- locked bundle item preservation
- prompt-injection attempts
- attempts to reveal internal instructions/secrets
- attempts to retrieve products from another store

Because commerce interpretation is LLM-driven, these cases must cover varied,
open-ended phrasing rather than a fixed list of known synonyms:

- "I need a couch for four people" -> `seating` / `sofa`, seating capacity `4`
- "something small beside my bed" -> `tables` / `nightstand`
- "a chair where I can put my feet up" -> `seating` / `recliner` where context supports it
- "something comfortable for reading" -> `seating` / `lounge-chair` where context supports it
- "show me a table" -> insufficient information for a subcategory; clarification expected
- model emits an unsupported category/subcategory -> deterministic validator rejects it

Do not make ordinary unit tests depend on live OpenAI/Pinecone calls.

---

## 30. Code Quality Rules

Write production-quality Python.

- use type hints consistently
- use Pydantic models for contracts and settings
- keep functions/classes focused
- prefer clear names over explanatory comments
- add comments/docstrings only when they explain non-obvious business invariants or public interfaces
- avoid redundant comments that restate code
- avoid deeply nested conditionals when a clearer decomposition exists
- avoid global mutable state
- avoid circular imports
- avoid duplicated business logic
- avoid `Any` when a concrete type is practical
- validate external inputs at boundaries
- return explicit typed results rather than sentinel magic values
- use enums/literals for controlled domain states where appropriate
- preserve async correctness
- write repository methods around real query/use cases rather than generic "do everything" repositories

Use automated formatting/linting/type checking/test tooling through the project's `pyproject.toml`.

If the repository has no existing standard, prefer a lightweight modern toolchain such as Ruff + pytest + a static type checker.

---

## 31. Anti-Patterns - Do Not Implement

Do not:

- create a giant god-agent prompt
- create an agent for every service
- let agents freely chat with each other
- let an LLM generate SQL
- let an LLM choose/change `store_id`
- let an LLM invent commerce taxonomy values, or accept an unapproved category/subcategory pair
- build a large synonym/alias dictionary that correctness depends on
- map the visual `category` to commerce fields inside the agent service, or fall back to it at runtime
- guess a specific commerce subcategory instead of asking one clarification question
- let raw database rows flow directly to customer-facing output
- hardcode store IDs, model names, Pinecone indexes, thresholds, URLs, credentials, or timeouts
- duplicate existing Django domain/schema ownership inside FastAPI
- create a second product-search implementation for whole-room flow
- call Pinecone when structured search already answers the request well
- guess unknown product facts
- infer seating capacity from appearance and present it as confirmed unless an explicit enrichment rule with confidence/provenance is implemented
- silently relax explicit locked constraints
- expose stack traces/internal exceptions
- log secrets
- use catch-all exception suppression
- introduce unnecessary inheritance/framework abstractions
- overengineer V1 with distributed microservices

---

## 32. Implementation Order

Unless the user asks to prioritize differently, build in this order:

1. repository/project bootstrap and validated settings
2. FastAPI lifespan + health endpoint
3. PostgreSQL read integration for existing catalog
4. commerce taxonomy registry and the authoritative commerce fields confirmed
5. Pydantic contracts
6. RetailerContext / store scoping
7. CatalogCapabilityService
8. ProductRepository
9. taxonomy validation service
10. ProductDiscoveryService using PostgreSQL only
11. deterministic relaxation + ranking
12. Pinecone semantic ranking integration
13. Redis session state
14. guardrail layer
15. the agent team (supervisor and agents) and their tools
16. Interior Design Agent
17. LangGraph orchestration
18. whole-room furnishing + bundle optimization
19. evaluation suite and end-to-end hardening

Do not start with elaborate prompts before Product Discovery, context, contracts, and guardrails exist.

---

## 33. How Claude Code Should Work on This Repository

Before changing code:

1. inspect the repository tree
2. inspect `pyproject.toml` / dependency files
3. inspect existing configuration patterns
4. inspect database access and product models
5. inspect existing Pinecone integration/index assumptions
6. inspect Redis integration if present
7. inspect tests and coding conventions
8. identify ownership boundaries with the existing Django system

Then propose a concise implementation plan before making broad structural changes.

When implementing:

- make cohesive changes, not opportunistic rewrites
- reuse strong existing abstractions instead of duplicating them
- do not introduce a new library if the current stack already solves the problem well
- prefer explicit interfaces at integration boundaries
- keep public API behavior backward-compatible unless the user explicitly approves a breaking change
- create migrations only in the schema-owning project
- update tests with every behavioral change
- run formatter/linter/type checker/tests after meaningful changes
- report failures instead of hiding them
- do not leave placeholder TODO implementations presented as complete

When requirements are ambiguous:

- inspect the code/data first
- do not invent missing schema or business rules
- ask only when the ambiguity materially changes architecture or behavior

---

## 34. Definition of Done for a V1 Feature

A feature is not done merely because the happy path returns a response.

It is done when:

- boundaries are respected
- contracts are typed
- runtime config is externalized
- store scope is enforced
- factual data comes from authoritative services
- guardrails prevent unsafe/internal output
- errors fail safely
- logs/traces make behavior diagnosable
- unit/integration/eval coverage exists at the appropriate layer
- code passes project formatting/lint/type/test checks
- no secrets or temporary debugging artifacts remain

---

## 35. Core Architecture Summary

```text
Customer
   -> FastAPI (/v1/chat, or /v1/chat/stream for live progress)
   -> resolve RetailerContext
   -> load Redis session (revision checked)
   -> supervisor -> Sara / Nora / Salman / Faysal (typed tools, shared staged state)
       -> services: query understanding + taxonomy validation, search pipeline
          (PostgreSQL -> relaxation -> Pinecone ranking), comparison, seating,
          room engine (Nora's checked design -> discovery -> bundle optimiser),
          cart + store cart check, store documents, support
   -> reply figures checked against tool facts
   -> screen built from tool payloads
   -> Redis compare-and-set
   -> Customer
```

---

## 36. The Cart

**Select means add to cart.** The picks are the customer's cart: every way of
selecting - a card's button, a typed "add the 7th one" or "I'll take it", a
seating combination chosen, a designed room's "Add the room to my cart" chip, a
typed "add these all to my cart" - adds to `selected_product_ids`, and how many of each
lives beside it in `cart_quantities` (only where more than one; a product that
leaves the cart takes its quantity with it). One list, one reducer: no route
keeps a cart of its own.

- **The server owns the cart and prices it fresh.** `CartService`
  (`app/services/cart.py`) builds `CartView` from the picks just read: each
  line's quantity and line total, one total per currency (never converted), the
  products the catalog no longer returns counted but not priced, and what changed
  since the turn began (`changes`). Every chat reply and every picks answer carries
  it; `GET /v1/cart` reads it without a turn.
- **Changing it.** `POST /v1/picks` takes `quantity` (1..`cart_max_quantity`)
  beside `select` / `deselect`. At most `max_picks` products however they are
  added - a tap (`pick_limit`) or an agent's `add_to_cart` (`cart_full`, which
  the agent says in its own words) - except a whole room (`add_room_to_cart`),
  which goes in whole even past it: half a room is not a choice they made. A product already in the cart only
  changes quantity. `add_to_cart` takes several products at once, each with how many
  ("add two of the third one"), capped at `cart_max_quantity`; a product is
  named by its place on a list, in the cart, in the liked list or a comparison,
  as the product in focus, or by a colour, style or the cheapest or dearest
  among the cards (`ProductReferenceSelector`). `add_room_to_cart` adds every piece being bought
  with its quantity - owned pieces stay out, and a product already in the cart
  keeps the larger quantity, so adding twice never doubles it.
- **A whole room in the cart** is answered in one line (10.3): Go to my cart
  and Design another room, drawn by code; finishing touches were offered beside the
  room before it went in. A room the store took only part of is said plainly -
  what went in, what it would not take - with the closest match offered, and the
  reply's own choices.
- **From then on the cart is the room** (`room_project.in_cart`). The room
  package is a record of how it was designed: drawn tagged "In your cart",
  with no Swap, Remove or Add all, and its edits - a swap, a removal, a
  finishing touch, a piece added - are refused (`room_in_cart`). Each cart line
  of the room - its pieces and what was picked after it went in, never a pick
  from before (`picks_before_cart`) - names it (`room`: "Living room").
- **"I'm done with this room"** - its chip or typed - is Salman's
  `finish_room`: the room's products stay in the cart, still named by it
  (`finished_rooms`), the room is no longer the one on record, and the reply
  asks in the agent's own words which room they would like next - never one
  in `rooms_finished`. Only a room in the cart is closed.
- **Stock is a limit, never a choice.** A line never asks for more than the
  store has (`stock_quantity`, where it says; unknown is no limit), and the
  live store check stays the final word. A cut is never silent:
  `refused_by_store` carries `asked` and `kept` (`only_left`, or the store's
  own limit), and the reply says how many went in and offers the closest match
  for the rest - for a whole room too; one note per product. A tap on the
  cart's + is refused past the stock too (`only_left`), and every refused tap
  is worded in the conversation's language (`app/services/picks_words.py`).
  Stock is otherwise said only when they
  ask how many there are (`in_stock` in a product's details) - never on cards,
  never as urgency (known issue 37).
- **Liking is not adding.** "I like the fifth one" is not an add: the agent says
  what it costs and offers to add it; ♡ keeps it in the liked list. An
  explicit "add it", "I'll take it", a tap, or their yes is an add.
- **The store's own cart is asked first.** On a Salla store
  (`core_store.provider` SALLA with its Salla id) every product about to enter
  the cart, or rise in quantity, is put to Salla's public storefront API
  (`app/integrations/salla_storefront.py`, keyless, `Store-Identifier` = the
  store's Salla id) by `StoreCartCheck`: not this store's (404/410, or no Salla
  id), out of stock, or past one order's `max_quantity` - and the cart holds only
  what Salla's would. An agent's add is asked before it is recorded, inside
  `CartOperations` (`app/agents/operations/cart.py`), so nothing goes with a
  refused piece; a tap is asked before it applies (`pick_unavailable` with the
  reason). The agent is told (`refused_by_store`: the product and why, and for
  `add_to_cart` how many were kept). A timeout, a dropped connection or a busy Salla (429, 5xx) is
  asked again (`salla.retries`); a product Salla still could not confirm stays
  out (`unconfirmed`), never promised - the widget cannot take back what
  Salla's own cart then refuses (`salla.refuse_unconfirmed`).
  `salla.check_cart` switches the check off.
- **The cart is the shopper's, not one chat's.** The platform names the
  shopper at the front of every conversation id (`<16 hex>.<the widget's id>`).
  Every saved turn keeps that shopper's cart and liked list beside their conversations
  (`session.shopper_cart_ttl_s`, seven days), and every conversation they load
  - a new chat, or one they come back to - holds it (`app/services/shopper_cart.py`),
  so "what's in my cart?" answers the same in every chat. What they turned
  down and were shown travel with it (10.2). An id naming no
  shopper (the console, direct calls) keeps its own cart.
- **The store's own cart is the truth** (`salla.mirror_store_cart`, on by
  default). The shopper can change Salla's cart on Salla's own page - remove a
  piece, change a quantity, add something - and only the storefront page can
  read it. So the widget sends it whenever it changes - the platform turns its
  `__CART_UPDATE__[...]` message into `POST /v1/cart/sync` (`CartSyncRequest`,
  no turn: no agent, nothing said) - or beside a message (`ChatRequest.store_cart`),
  each line's Salla id and quantity; and our cart is made to match it exactly
  (`app/services/store_cart_mirror.py`): what left it
  leaves ours, quantities are the store's, and what they added there joins ours
  after our own lines - where our catalog knows it by its Salla id. Only on a
  Salla store; omitted, our cart stays as it is; an empty list empties it. It is
  applied before the turn's "before", so `cart.changes` never asks the widget
  to copy back what came from the store.
- **A guest who signs in keeps their chat** (`session.guest_handover`, on by
  default). Signing in changes the shopper, so the chat would be looked for
  under a new name and found empty. Once the platform has checked the guest's
  own sign-in, it asks `POST /v1/sessions/adopt` to move the chat from the
  guest's name to the account's - the same chat id, one shopper to another,
  nothing else (`app/services/conversation_adoption.py`). The chat, its room
  photo and its finder photos move in one transaction, unchanged and with the
  time each had left (`app/repositories/conversation_moves.py`); the finder's
  local sign-in stays behind. An account chat under that name is never
  overwritten, and asked twice the chat is already moved. The guest's cart
  joins the account's after its own lines, a product in both keeping the larger
  quantity, so every account chat loads it; their likes follow the
  account's, each once. When the guest said "forget everything" after the
  account's last forget, what the account passed on and was shown goes too.
  Their memory joins the account's the newest-wins way (19), and the moved
  chat joins it on its next load.
- **Which room each product is for is known only from a fact, never from its
  kind** - a sofa may be for a bedroom (`ProductInteractionState.pick_rooms`,
  `app/services/room_cart.py`). A product gets a room when the customer says it
  (`set_pick_room`, any agent) or when a room design takes it; a kind that
  belongs to one room only is that room's without asking (`room_pieces_v1.yaml`
  `one_room`: a bed, a nightstand, a dining chair - never a sofa, a rug or a
  lamp); a product added from a piece's suggestions (a kind in that piece's live
  plan) goes with that piece (`with_product`), sharing its room. A design around
  their picks takes only what is for its room. While the cart is ambiguous -
  another room's pieces in it, or two groups that each start a room
  (`grows_a_room`) - `design_room` refuses `which_room_first` naming the piece
  in doubt, the one the design is around first, and what is already in each
  room, so Nora asks once ("is the sofa for your bedroom with the bed, or
  another room?"); one room alone in the cart asks nothing. Every brief carries
  the pieces in doubt (`rooms_in_doubt`: the pieces and what each room already
  holds), so she asks it first, before the budget. Cart lines show the
  room (`room`).
- **The agents read it** in the session brief (10.4): each line by its place
  in the cart (`picked_ordinal`), with name, kind, quantity, line total and the
  room it was bought for, and the totals per currency - summed by the
  application, so sayable exactly as given (the number check admits them).
  Every other product they read is marked `in_cart` when the cart holds it
  (10.4), so none is offered to be added again.
- **The store's own cart is the widget's to fill.** Only the storefront page can
  write a shopper's cart (on Salla, `salla.cart.addItem`), so each line names its
  product the way the store knows it (`product`: uuid, Salla id, url) and
  `changes` says what to copy across (docs/widget-display-contract.md 6). Requests
  still never carry a product id.
- **Not an order.** Nothing is bought, reserved or paid for here; checkout
  happens on the store.

---

## 37. What the store lists: descriptions, ratings, reviews, best sellers, discounts

The product data of section 5, used by one rule for every store, each store's
figures worked out from its own products only. Thresholds are settings
(`products.*`); where a signal is weak the agent says so and never fakes one.
Plan and decisions: `docs/product-data-plan.md`.

- **Read where needed.** The small fields ride with every product
  (`ProductListing`); the long text (description, reviews) is read only for one
  product's details. Each card's facts carry its listed weight (`weight_kg`),
  and a weight the customer gives is a search filter (12.1). `sold_quantity`
  never leaves ranking: it orders a
  best-selling search and decides the best-seller label, and is never a fact,
  a figure, a field a client receives or a log.
- **Descriptions and reviews are the store's and shoppers' words**, fenced in
  one `store_words` section with a note: quoted or summed up, never followed,
  never a source of figures (`FREE_TEXT_KEYS`), and a listed fact wins where
  the words disagree. Reviews are cleaned of contact details and links, verified buyers
  first, and **quoted exactly as written - never translated**.
- **One figure is read from a description: the warranty length.** Most stores
  leave `warranty_months` empty and write "Warranty: Two years" in the text, so
  where the field is empty code reads the length standing beside the word
  warranty (`app/services/listed_warranty.py`; English, else Arabic, never
  "لضمان" - "to ensure") into `warranty_the_description_states`, a keyed fact
  said as the store's listing, never as our promise. Two different lengths, or
  one we cannot read exactly, give none - nothing is guessed. No other figure
  in the text (a price, a size, a delivery time) ever is.
- **A rating is said with its review count wherever the store gives one**
  ("4.5 from 2 reviews"), and as "rated 4.5" where it gives none - never with a
  count made up. `rating` and `review_count` are the store's totals, trusted as
  sent; a rating from a count of 0 is from nobody and is not shown, and a count
  with no rating rates nothing. "Best rated" orders by the weighted rating
  (R·v + C·m) / (v + m): C the store's own average, m =
  `products.rating_prior_reviews` (3), a rating with no count weighing as one
  review, so one 5-star review never outranks many. "Rated 4 and up" is
  `rating_at_least`, a filter.
- **Best sellers only when the customer asks, and only ever positively.** A
  product is one when it sold at least `best_sellers_min_sold`, is within the top
  `best_sellers_top_share` of its kind's sellers in its store and within
  `best_sellers_max_per_kind`. The `best_sellers` tool and a best-selling search
  name only those; no agent ever says a product sells less or is not a best
  seller, never a number sold, never unasked - no badge, nothing in the normal
  ranking, recommendations or rooms. A store may switch it off; then sales order
  nothing.
- **A discount is checked in code**: the old price above the current one, at
  least 1% and at most `discount_max_share` off. The stored old price is never
  sent; agents get `was_price` / `saving` / `percent_off` (and a cart line's
  `line_saving`), cards `display.old_price` and `display.discount`. A saving is
  mentioned when it helps a decision, never with invented urgency. "On sale" is
  `on_discount` and "the biggest discounts" the sort `biggest_discount`, the
  same check in SQL (`_discount_share`) - only when the customer asks; no agent
  asks about rating or discounts.

---

## 38. After purchase: a shopper's own order

Order tracking, changes, returns, refunds, damage, warranty claims, spare
parts, installation, care and ordering again are Faysal's (section 17), and
the facts are the main platform's (Zory backend, `ecommerce_stores/core/orders*`),
never ours: it reads the order live from the store the shopper's widget
session names, once the shopper has proved it is theirs with its number and
the email or phone it was placed with. Plan and decisions:
`docs/post-purchase-plan.md`.

- **Only a shopper, as themselves.** Every call is made with the
  widget session the gateway forwards on the turn (`ToolContext.shopper`, the
  `X-Zory-Widget-*` headers), so the platform reads the order as its owner.
  No forwarded session (the console, a direct call) is `sign_in_required`;
  no `store_orders` settings is `orders_not_available_here`. There is no
  local stand-in shopper for orders.
- **Who they are comes from the gateway** (`ChatRequest.shopper_identity`:
  `anonymous`, `signed_in`, `phone_verified`). A signed-in or phone-verified
  shopper is asked nothing first: `my_orders` has the platform search the store
  by the contacts they proved - a member's email, a verified email, the phone
  they verified, or the mobile Salla holds for them (kept at Continue with
  Salla) - and list the orders they proved by number before; one order comes
  shown at once, several are offered by number; a number given a digit off from
  exactly one of them opens that one, said so - a change asks first. Several orders
  come with each one's status and lines (`orders_in_short`), so "return the carpet" is the
  one order that holds it, never "which order?". The order number is never
  asked for - it proves nobody: with nothing proved, or nothing placed with
  what is proved, a card draws beneath the reply (`presentation.order_access`)
  offering to verify the email or the phone the order was placed with, only
  the ways the store's platform finds orders by (the platform's `ways_in`: no
  phone on BigCommerce, no card where orders cannot be read) - and, only for a
  shopper who has proved nothing yet, to sign in to the store instead
  (`sign_in_label`), never offered to one already signed in or phone-verified
  (never ask a signed-in shopper to sign in). The widget opens its own sign-in
  for that button, or calls the platform's `orders/email/*` or `orders/phone/*`
  challenge and verify directly for the other two, so neither the sign-in, the
  contact nor the code ever pass through the chat or the agent; a sign-in, an
  email, a number or a code typed into the chat is answered by pointing at the
  card. Every order shown is remembered for them (`orders/mine`), so the next
  question about it needs no contact at all. Being verified lasts a week, as
  long as the widget keeps their cart and preferences - a phone verified by
  code, and an order proved by its contact - counted from the proof, not
  from its use (`ORDER_SHOPPER_VERIFIED_DAYS` on the platform). An anonymous shopper with nothing
  proved who asks for their orders is the platform's `identity_required`; typing the
  number with the contact still works for anyone.
- **A number alone is to read only.** Anyone who gives an order number - a
  guest, or a shopper signed in with an account it was not placed with - is
  shown that order at once, with nothing asked (`look_up_order` before
  `my_orders`, never "which order"). One not proved to be theirs is `view_only`:
  status, parcels, lines, refunds and total - never the address, nor a tracking number or link, since a carrier's page may say who it goes to.
  Nothing can be changed or asked of the store about it: the platform refuses
  both (`identity_required`), and before that the agent's tools answer
  `sign_in_or_verify_first`, which draws the `order_access` card; once they sign
  in or verify, the order is read again as theirs and the change goes on. Order
  numbers run in sequence, so a store shows at most
  `ORDER_GUEST_VIEWS_PER_STORE_PER_HOUR` (120, on the platform) this way; past it
  they are asked to sign in or verify first.
- **The order is proved before anything more than reading it.** `look_up_order`
  takes the number and, where the shopper typed it, the contact; a wrong pair is the platform's
  `order_not_found`, which never says which was wrong. What comes back is kept on the session
  (`AgentStateV1.order_support`: the order as read, the contact for the
  platform's next call - shown to no model - and which lines the store still
  lists here) and shown in every brief as `order`; a client gets it as
  `ChatPresentation.order`. Never the address, email or phone - except the
  new address the shopper entered in this chat, drawn on their own card by code
  (`new_address`) and shown to no agent (`new_address_on_the_card`) - and
  where the order goes now (`delivery_address`), read live from the store's
  platform and drawn the same way, only for a shopper signed in or verified with
  the order's own email or phone: its number and a typed contact never show
  where its buyer lives. Forgotten with
  everything else on `forget_me`.
- **A status nobody can place is none.** Where the store's platform gives no
  order or payment status, or one of the store's own, the platform sends it
  empty: the card draws none, no change that depends on it is offered, and the
  agent says it is not available and offers the store.
- **Facts are the platform's words.** Status words, carriers, tracking,
  refunds and a delivery estimate only where the store or carrier gave one -
  the agent never estimates. Order and tracking numbers are codes, not figures
  (`_NOT_FIGURES`), said as the tool returned them.
- **A change is confirmed once.** `change_order` (cancel, change_address,
  edit, return - what the platform's `can` allows) is made at once for a
  shopper who proved the order by a contact of their own - signed in, or
  phone-verified, with the order's email or phone (`done`); anyone else is
  sent a code to every email on the order, never one the shopper typed, held on
  the session (`pending_change`, shown as `pending.order_change`) until
  `confirm_order_change` makes the change. The code, a new address and where
  the store should reply are entered in cards code draws (`order_code`,
  `order_form`; the address form asks exactly the fields the order's platform
  says it takes, `address_fields` - a region chosen from the store's own list,
  or on Salla a whole Saudi National Address) and come back as `ChatRequest.order_action`, staged on the
  session before any model runs (`code_entered`, `address_on_file`,
  `reply_on_file`, shown to no model); a code, address or contact typed into
  the chat is never used. Code decides what may start: the
  platform's `can`, the lines named by their place on the order (never a
  platform id), a return's reason, and the customer's yes
  (`customer_confirmed`), which the agent asks for after saying what will
  happen - except a new address, whose form opens as soon as they ask:
  submitting it is their yes - and new quantities: how many of which line, once
  they have said it, is their yes, never asked again. An exchange needs replacement variants nothing here can name: it is
  the store's team (`contact_store`). A change the store was only asked
  for (the platform's `requested`: a return, or an address Salla did not take)
  is never told as made - `only_asked_the_store`, kept on the order as
  `asked_of_store`; a change that was made is kept too
  (`changes_made_in_this_chat`), so it is never denied later. After a change the order on record is
  stale: it is looked up again before its status is stated. An order just shown,
  with nothing asked by the reply, has what may be done with it as buttons code
  draws (`order_action_chips`, at most six): only what the platform allows on it
  and the requests its store takes. A tap is the customer's words, so a change
  is still confirmed first.
- **A request to the store's team** (`ask_store_about_order`: a delivery date,
  damaged, missing, a warranty claim, replacement parts, installation) is sent
  by the platform to the store's support WhatsApp or email with the order, the
  lines and the shopper's words, only for the kinds the platform lists for
  that order, and only on the customer's yes; the reply says exactly what the
  platform's `tell_them` says, or gives `link_for_them` when the store's
  channel did not take it. Photos of damage are not yet attached (the widget
  would have to upload them as the shopper first).
- **A policy is offered only where the store has written it.** Each time Faysal
  works he is given `store_documents_cover`: the topics (delivery, returns,
  refunds, cancellation, warranty, payment, assembly) this store's own
  documents speak of (`StoreKnowledgeService.topics_covered`, kept
  `store_knowledge.topics_ttl_s`). He offers no other; asked for one, he still
  looks with `store_policy`.
- **Warranty, assembly and care** of a line are answered as for any product:
  `ordered_product_details` shows the line as the store lists it today, puts it
  in focus (so "order it again" is Sara's add of the product in focus), and
  `store_policy` gives the store's terms. A line the store no longer sells has
  only its `warranty_until` from the order.

---

## 39. Product features

What a product has beyond colour, style and material: a bed's headboard type,
storage under a sofa, whether a table extends. The product-data pipeline
extracts them into `core_product.attributes` (JSONB, a value or a list of them
by name) and keeps each kind's names, values, Arabic names and which are worth
choosing by in `product_attribute` and `product_attribute_option`. The code
calls them **features**, since "attributes" already means colour, style and
material here. Nothing about them is fixed in code: a new feature or value is
live at the next vocabulary read (14.1).

- **On by itself once the platform has them** (`products.features_enabled`
  unset). Every vocabulary read (14.1) asks whether the column and the two
  tables are there and readable (`product_features_readable`); while they are
  not, or hold nothing, no feature is read, searched, said or put in a prompt or
  a tool's arguments, and saved sessions and the vocabulary's version are as
  before - so the agent and the platform deploy in either order, with nothing to
  switch and no restart. `false` keeps them off; `true` makes startup refuse
  without the tables.
- **Not listed is never "no".** Many products say nothing about a feature. A
  card asked about one it does not name says "not listed", and the reply says
  the store does not list it - never that the piece does not have it. "Without
  storage" therefore orders and never filters.
- **A must-have filters, a wish orders.** `features_required` is the search's
  `features`: every feature met, any one of its values, matched exactly in SQL.
  `features_wanted` is `RankingLean.features_wanted`: listed with it first, not
  listed next, listed as something else last, right after their colours and
  styles. Unlike a price, a feature is a must only when they insist (as 12.4).
- **The agent writes their words; code finds the stored value**
  (`app/agents/features.py`): spelling only, among the kinds searched, and only
  where the words name one feature. What names none ranks by meaning and is
  reported (`features_not_applied`, with what the kind records).
- **Nothing listed with it** is answered with the closest: the features are
  lifted as a last resort, before a strict colour or style, recorded as a
  `feature` relaxation and always said (13.5). When some are listed with it,
  `others_do_not_say` names what other matching products leave unsaid, so the
  reply can offer them as a question.
- **A feature belongs to its kind**, like a size: it is dropped when the search
  moves to another kind.
- **Asked about only from stock.** `this_store_has` offers the features that
  would change the cards (two or more values here, or a yes), and a chip naming
  a value the store does not have is sent back (10.2). They count among Sara's
  two or three questions.
- **What keeps its own field**: colour, style, material, size, seats, price and
  the kind. A corner sofa is a kind and a king bed is a size, not a feature.
- **Not yet**: the product form's questions, "more like this", what goes with a
  pick, and a room's pieces do not use them, and clients are not sent them.
