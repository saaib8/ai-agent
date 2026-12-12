# After purchase: a shopper's own order (section 13 of the checklist)

Status (2026-12-08): agent PR [saaib8/ai-agent#85](https://github.com/saaib8/ai-agent/pull/85)
(`post-checkout` -> `stage`) and backend branch `feat/post-purchase-orders`
(-> `stage`), both pushed; the backend PR must be opened and both merged
together - stage's backend already sends `shopper_identity`, which only this
agent branch accepts. The agent's full unit suite, ruff and mypy pass. Left:
the widget's order card and order-access card (contract 6.2-6.3), a Salla
order adapter, the WhatsApp authentication template, an eval conversation.

CLAUDE.md section 38 is the rulebook; this file is the plan and the decisions.

## 1. What exists

### Zory backend (`~/mesaky/backend`, `ecommerce_stores/`)

Four endpoints, all called **as the shopper** (widget token forwarded by the
gateway, `guard(request)`; `shopper = "<kind>:<pk>"` of the widget principal,
member or visitor - an anonymous visitor passes too):

| Endpoint | Does | Module |
|---|---|---|
| `POST /ecommerce-stores/orders/lookup/` `{order_number, contact}` | proves the order (number + the email **or phone** it was placed with; a phone matches on its last 9 digits), answers `{order, can, support}` | `core/orders.py` |
| `POST /ecommerce-stores/orders/changes/` `{order_number, contact?, change, address?, items?, replacements?, reason?, reason_code?}` | checks the change against `can`; for a shopper proved by their own contact makes it at once (`{change, order_number, done, price?, status?}`), else emails a 6-digit code **to the order's email** and answers `{request_id, change, sent_to (masked), expires_at, price?}` | `core/order_actions.py` |
| `POST /ecommerce-stores/orders/changes/confirm/` `{request_id, code}` | makes the change; `{change, order_number, done, price?, status: "requested"?}` | same |
| `POST /ecommerce-stores/orders/tickets/` `{order_number, contact, kind, note, reply_channel, reply_contact, items?, photos?, preferred_date?, session_id?}` | sends a request to the store's support WhatsApp/email; `{sent, message, message_arabic, fallback_url?}` | `core/order_tickets.py` |

- Changes: `cancel`, `change_address`, `edit`, `return`, `exchange` - each
  allowed only when the merchant allows it, the platform would do it to the
  order as it stands, and - for a shopper who did not prove the order by a
  contact of their own - the order has an email to send the code to. `exchange` needs replacement variant ids, which the agent
  cannot name, so it goes to the store's team.
- Ticket kinds: `delivery_date`, `damaged`, `missing`, `warranty_claim`,
  `replacement_parts`, `installation` (the last four only once something
  shipped; no `delivery_date` once delivered).
- Errors are `{code, detail, detail_arabic}`; every miss is `order_not_found`.
- Rate limits: 10 lookups per shopper per 15 min, 5 misses per order per hour,
  5 codes per order per hour.
- **Platforms that read orders today: Shopify (behind `SHOPIFY_ORDERS`),
  WooCommerce, BigCommerce, Zid.** There is **no Salla adapter** in
  `ecommerce_stores/providers` - Salla stores are integrated through
  `core/salla_*` and have no order reading at all. A Salla store answers
  `orders_unavailable`. This decides whether the feature reaches most of our
  stores and must be settled with the backend team first.
- Nothing is saved per shopper: no table of "this shopper's orders"; the
  `Visitor` row has **no phone column** (`email`, `name`, `password`,
  `email_verified_at`, usage counters). Anonymous visitors are `anon:<id>`
  in the email column, Salla sign-ins `salla:<customer id>`
  (`core/widget/widget_salla_login.py`). OTP exists **by email only**
  (`widget_email_challenges.py`); there is no SMS or WhatsApp OTP sender.

### ai-agent (this repo, uncommitted on `post-checkout`)

Done: `StoreOrdersSettings` (`ZORY_STORE_ORDERS__*`), `OrdersUnavailableError`
/ `OrderRefusedError`, `AppResources.zory_orders`, `AgentServices.orders`,
`AgentStateV1.order_support` + reducers (`remember_order`, `hold_order_change`,
`settle_order_change`, wiped on `forget_me`), `OrderBrief` and
`PendingBrief.order_change` in the session brief, `OrderShown` payload and
`show: "order"`, `ChatPresentation.order`, order and tracking numbers as codes
(`_NOT_FIGURES`), Faysal's prompt section, `ProductRepository.ids_for_public_ids`,
`listed_extras` / `store_words` made public for `ordered_product_details`,
widget contract 6.2, console TS types and the `OrderCard` mount.

Missing (the branch does not import without them):

- `app/schemas/orders.py` - `OrderSupportState`, `PendingOrderChange`,
  `OrderPresentation`, `OrderChange`, `OrderRequest`, `EXCHANGE`, the read
  order's shape.
- `app/integrations/zory_orders.py` - `ZoryOrdersClient` over the four
  endpoints, shopper headers reused from `zory_finder.shopper_headers`,
  refusals as `OrderRefusedError`, outages as `OrdersUnavailableError`.
- `app/services/orders.py` - `OrderService`: lookup, start/confirm a change,
  send a ticket; maps order lines to our products by `core_product.uuid`
  (`ids_for_public_ids`) for `still_sold_here`; builds `OrderPresentation`.
- `app/agents/tools/orders.py` - `order_tools(schemas)`: `look_up_order`,
  `ordered_product_details`, `change_order`, `confirm_order_change`,
  `ask_store_about_order` (Faysal only; lines by `position`, never a
  variant id - the service maps position to the platform's `variant_id` kept
  in `order_support`, shown to no model).
- `frontend/src/components/presentation/OrderCard.tsx`.
- Tests: unit (service mapping, tool refusals, reducers, brief), the client
  against a fake transport, an eval conversation.

## 1a. A signed-in shopper (decided 2026-12-08; the card's shape settled twice more the same day)

A signed-in or phone-verified shopper is asked nothing first. `my_orders`
(`POST /ecommerce-stores/orders/mine/`) has the platform search the store by
every contact the shopper has proved - a member's email, a visitor's verified
email, the phone they verified with a code, or the mobile Salla holds for them
(kept on the visitor at Continue with Salla, as `Visitor.phone`) - and lists
the orders they proved by number before. One order comes read whole in the
same answer (`lookup`), several are offered by number, and only when none is
found does Faysal ask for the order number and the email or phone the order
was placed with.

**The card, as it stands (2026-12-09):** `presentation.order_access` offers
`sign_in_label`, `email_label` and `phone_label` - whichever `ways_in` applies.
`sign_in_label` is added only for a shopper who has proved nothing yet
(`shopper_identity: anonymous`), alongside email/phone verification, never
replacing it: an anonymous shopper can sign in to the store **or** prove the
order by email/phone without signing in. A signed-in/phone-verified shopper
with nothing on record gets email/phone only - never a sign-in prompt, since a
shopper already signed in is never asked to sign in again. This restores the
sign-in option commit `206b5a5` had dropped for every case that same day (an
over-correction - the point of that commit was only to add email as a second
way in, not to drop sign-in), while keeping that commit's win: `ways_in`
decides which of email/phone the store's platform actually supports. The
widget opens its own store sign-in for `sign_in_label` (Continue with Salla,
or that platform's equivalent), or calls the platform's `orders/email/*` /
`orders/phone/*` challenge and verify endpoints directly for the other two, so
nothing but the sign-in redirect and the verification inputs ever leaves the
widget - the contact and the code never pass through the chat or the agent
(widget contract 6.3; CLAUDE.md 38).

### Logged in to the store but not to the widget

Not the agent's: the widget signs the shopper in silently with the store's own
login, and the backend keeps what the store knows of them.

- **Widget** (`frontend/src/widget/`): on load, where the storefront says a
  customer is logged in (on Salla, `salla.customer` / the storefront SDK),
  call `POST /api/widgets/auth/salla/` with the customer id and name - the
  same call Continue with Salla makes - instead of the anonymous sign-in, and
  use the tokens it returns. No button, no password: one call at load.
- **Backend** (`core/widget/widget_salla_login.py`): reads the customer from
  Salla's merchant API and keeps their mobile (`Visitor.phone`, verified) and
  email (`Visitor.store_email`, migration `core/0123`) as proved contacts
  (`orders.known_contacts`). Other platforms have no store login on the widget
  yet; a Shopify or WooCommerce storefront login would need its own endpoint.
- **Agent**: nothing. The gateway says `signed_in`, `my_orders` runs first and
  the platform searches by both contacts; none found, Faysal asks for the
  order's number and the email or phone it was placed with.

## 2. The 19 actions, mapped

| Checklist action | How | Backend call |
|---|---|---|
| Show order status / delivery status / estimated delivery date | `look_up_order`; the agent says only the platform's words, a date only where the carrier gave one | lookup |
| Order tracking | same: `tracking_number`, `tracking_url` per shipment | lookup |
| Update shipping address | `change_order` `change_address` + code | changes, confirm |
| Modify order | `change_order` `edit` (quantities by line position; 0 removes) + code; the quote (`price`) is said before the yes | changes, confirm |
| Cancel order | `change_order` `cancel` + code | changes, confirm |
| Request return | `change_order` `return` (lines, reason, reason code) + code; answered as **requested**, the store approves | changes, confirm |
| Request exchange | the store's team: `contact_store` (replacement variants cannot be named here) | - |
| Check refund status | `look_up_order` `refunds`; "requested, not yet refunded" when a return exists and no refund | lookup |
| Change delivery date | `ask_store_about_order` `delivery_date` with `preferred_date` | tickets |
| Report damaged / missing product | `ask_store_about_order` `damaged` / `missing` (photos: not yet - the widget must upload them as the shopper first) | tickets |
| Access warranty information | `ordered_product_details` (`warranty_until`, listed warranty, description) + `store_policy` | lookup, local catalog |
| Submit warranty claim | `ask_store_about_order` `warranty_claim` | tickets |
| Request replacement parts | `ask_store_about_order` `replacement_parts` | tickets |
| Book installation | `ask_store_about_order` `installation` with `preferred_date` | tickets |
| Get assembly support / care instructions | `ordered_product_details` (store words) + `store_policy`; a person: `contact_store` | local |
| Reorder previously purchased product | `ordered_product_details` puts the line's product in focus; hand to Sara (`needs_shopping`) to add it; a line no longer sold is said so | local |

Every change and every ticket is sent only after the customer's yes
(`customer_confirmed`), after the agent has said exactly what will happen.

## 3. Who the shopper is, and the anonymous flow (new)

Today the backend proves an order by **number + contact on every call**, for
any widget principal, anonymous included. The product decision now is:

> An anonymous shopper is first asked to **sign in to the store** or to **give a
> phone number**. Signing in makes them a store user of the widget (the
> existing Continue-with-Salla visitor). A phone gets an OTP from the Zory
> backend; once verified, the backend returns their orders, saves the phone on
> the visitor, and saves each order id it showed them, for the signed-in and
> the guest shopper alike.

What this needs, and where:

### Zory backend - built (2026-12-07, uncommitted)

What section 3's list asked for, as it now stands in `~/mesaky/backend`:

| Piece | Where |
|---|---|
| `Visitor.phone`, `Visitor.phone_verified_at` | `core/models.py`, migration `core/0122_visitor_phone` |
| `OrderPhoneChallenge`, `ShopperOrder` | `ecommerce_stores/models.py`, migration `ecommerce_stores/0007_order_phone_and_shopper_orders` |
| `POST /ecommerce-stores/orders/phone/challenge/` `{phone}` -> `{challenge_id, sent_to (masked), expires_at}` | `ecommerce_stores/core/order_phone.py` `start` |
| `POST /ecommerce-stores/orders/phone/verify/` `{challenge_id, code}` -> `{orders: [summary...], phone_verified: true}` | `order_phone.verify`: writes the visitor's phone, lists the orders placed with it (`orders.orders_for_contact`), remembers each |
| `POST /ecommerce-stores/orders/mine/` `{}` -> `{orders: [{number, last_seen}]}` | `orders.mine` |
| `contact` optional on lookup, changes and tickets | `orders.verified_order(..., known_contacts)`: a member's email, a visitor's verified email or phone (`orders.known_contacts`), or an order proved before (`ShopperOrder`, matched by number however written) |
| `identity_required` (403) | an anonymous shopper with nothing proved and no contact typed - decided **before** the platform is asked, so a number alone never reveals an order |
| Orders by contact per platform | `Adapter.find_orders(credentials, contact)`: Shopify (email on orders; a phone through `customers(query: phone:)` then `customer_id:`), Zid and WooCommerce (their search, buyer checked after), BigCommerce (email only; a phone finds none) |
| `shopper_identity` on every chat payload | `core/ai_agent/gateway.shopper_identity`: `anonymous`, `signed_in` (member, Continue-with-Salla, verified email) or `phone_verified`; sent in `ai_agent_views` |

Codes go out on WhatsApp through Zory's number (`core/ai_agent/whatsapp_client`):
the approved authentication template named by `WHATSAPP_OTP_TEMPLATE`
(`WHATSAPP_OTP_TEMPLATE_LANG`, default `en`; one body parameter, the code), or
free text when none is set - Meta only delivers free text to a number that
wrote to Zory in the last day, so **a template must be approved before this
goes live**. An SMS provider was not added; `order_phone._send` is the one
place to add one. Limits: 5-minute code, 60 s resend, 5 wrong codes, 5 codes
per shopper and per phone an hour. Refusals reuse the order codes
(`invalid_phone`, `code_recently_sent`, `code_not_sent`, `code_incorrect`,
`code_expired`, `too_many_code_attempts`, `verification_not_found`).

**A change is confirmed once** (2026-12-08): a shopper signed in or
phone-verified with the order's own contact has it made at once, no code
(`done`); anyone else confirms by the code sent to the order's email.

Tests: `ecommerce_stores/tests/test_order_phone.py`, `test_orders_lookup.py`
(proved contacts, remembered orders, identity, mine, orders by contact),
`tests/providers/test_orders_by_contact.py`, `core/tests/test_ai_agent_shopper_identity.py`.
Run with `DJANGO_SETTINGS_MODULE=mesaky_backend.settings .venv1/bin/python -m pytest ecommerce_stores/tests`.
Four failures in that suite (`test_tokens` x2, `test_wix_pricing`,
`test_widget_ai_agent::test_a_member_is_charged_as_a_member`) fail on `main`
without these changes too.

### Zory backend - as it was planned

1. **Phone on the visitor.** `Visitor.phone` (E.164, normalised) and
   `phone_verified_at`; a migration. Unique per store together with the phone
   is **not** safe (two anonymous browsers may verify the same phone), so keep
   it as a verified contact, not an identity.
2. **Phone OTP.** A sender (SMS provider, or WhatsApp through the existing
   `whatsapp_client` with an approved template) and a challenge table like
   `WidgetEmailChallenge` with the same budgets (5-minute code, 60 s resend,
   5 attempts, per-store and per-IP limits). Endpoints, as the shopper:
   - `POST /ecommerce-stores/orders/phone/challenge/` `{phone}` →
     `{challenge_id, sent_to (masked), expires_at}`; refusals
     `invalid_phone`, `code_recently_sent`, `code_not_sent`,
     `too_many_order_lookups`.
   - `POST /ecommerce-stores/orders/phone/verify/` `{challenge_id, code}` →
     saves the phone on the visitor, then answers `{orders: [...]}` - the
     shopper's orders on this store placed with that phone (number, placed_at,
     status, total, currency, first lines), newest first - and records each in
     `ShopperOrder`. Refusals `code_incorrect`, `code_expired`,
     `too_many_code_attempts`, `orders_unavailable`.
3. **Orders by customer.** The adapters find one order by number today
   (`find_order`). Listing a customer's orders by phone (and, for a Salla
   sign-in, by Salla customer id) is a new adapter method per platform, and
   a **Salla order adapter does not exist**. Without it the whole feature is
   off for Salla stores.
4. **Saved orders.** `ShopperOrder(connection, shopper, order_external_id,
   order_number, first_seen, last_seen)`: written by lookup, by the phone
   verify and by a signed-in listing. `GET /ecommerce-stores/orders/mine/`
   lists them for the shopper so a returning shopper is not asked for the
   number again. Keep only ids and numbers - the order's data stays the
   platform's, as today.
5. **A verified shopper needs no contact.** `lookup`, `changes` and `tickets`
   accept a missing `contact` when the order is in the shopper's
   `ShopperOrder` list, or when the visitor's verified phone (or the Salla
   customer's phone/email) matches the order. Otherwise today's rule stands.
6. **A change is confirmed once.** Done: a shopper proved by a contact of
   their own has the change made at once; the emailed code stays for anyone
   else.
7. **Tell the agent who the shopper is.** The gateway adds to the chat
   payload it forwards (`core/ai_agent/conversation.py`):
   `shopper_identity: "anonymous" | "signed_in" | "phone_verified"`. Without
   it the agent cannot know whether to offer the two choices; it would learn
   only from a refusal.

### ai-agent (this repo)

- `ChatRequest.shopper_identity` (optional; absent = unknown, treated as
  anonymous when a store session is present) → `ToolContext`, and in every
  brief as `shopper.identity`, so Faysal asks sign-in-or-phone once and never
  of a signed-in shopper.
- Two more Faysal tools: `verify_phone_for_orders` `{phone}` (starts the OTP;
  holds `challenge_id` on `order_support`, shown to no model) and
  `confirm_phone_code` `{code}` (verifies; the orders come back and the
  newest, or the one they name, becomes the order on record). Both refusals
  worded from the platform's codes.
- `my_orders` (Faysal): the saved list, so "where's my order?" from a
  returning shopper needs no number; several orders → ask which, by place.
- **A fixed sign-in button, alongside email/phone (section 1a):** the agent
  cannot sign anyone in to the store. For an anonymous shopper only,
  `presentation.order_access` carries `sign_in_label` beside `email_label` /
  `phone_label`; the widget opens its own sign-in for the first and calls the
  platform's endpoints directly for the other two, then sends the next turn
  with the new token or proved contact (`shopper_identity: signed_in` or
  `phone_verified`).
- `look_up_order` keeps taking `contact` optionally: a verified shopper
  (phone or signed in) gives only the number; an anonymous one who declines
  both choices may still prove one order the old way (number + contact) - the
  backend allows it, and it costs nothing to keep.
- Everything on `order_support` - the challenge, the contact, the variant ids -
  is forgotten on `forget_me`.

## 4. Frontend changes

**Store widget** (`frontend/src/widget/` on branch `ai-agent-widget`, served
by the backend from `core/widget/widget_assets/`):

1. Draw `presentation.order` as an order card (status, parcels with tracking
   links, refunds, lines with image and warranty date). Optional - the reply
   says what matters - but the checklist's "Show order status / tracking"
   reads much better as a card.
2. Draw `order_access`'s `sign_in_label` button (anonymous shoppers only) -
   open the widget's own Continue-with-Salla flow, then resend the pending
   turn with the new token - beside `email_label` / `phone_label`, each
   starting that contact's verification directly against the platform
   (section 1a). Needs wording in `labels`.
3. Nothing for the phone OTP: the number and the code are typed into the chat.
   Mask nothing client-side; the agent never echoes the number back.
4. Keep forwarding the three `X-Zory-Widget-*` headers on every chat turn
   (already done), and send `shopper_identity` if the gateway does not derive
   it itself (better: the gateway derives it from the token - no widget work).
5. Photos of damage: a later step. The widget would upload them as the shopper
   (`/api/widgets/uploads/`) and the chat turn would name the upload keys.

**Console** (`frontend/src/` here): the `OrderCard` component is the only
missing piece; the mount and types are in. The console has no widget session,
so it can only exercise the card with a fake reply.

## 5. Order of work

1. ~~Backend~~ built (section 3a): review, migrate, approve the WhatsApp
   authentication template, commit.
2. Decide platform coverage with the backend team: Salla orders (adapter), and
   which stores run Shopify/Woo/BigCommerce/Zid with order scopes granted.
3. ~~ai-agent~~ built (see Status): run its tests, lint and type check, add
   an eval conversation, commit.
4. Widget: order card and the sign-in button.
5. Later: damage photos on tickets; exchanges once a platform returns
   replacement variants the shopper can choose from by name; an SMS sender.
