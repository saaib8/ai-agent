# Showing products in the customer's language - contract for a widget

For: the store widget (front-end team) and the Zory backend gateway (`core/ai_agent/`, Ans).
Status: built in the ai-agent service (uncommitted on `multi-agent-response`, 2026-10-13;
room package and every remaining console word added 2026-10-14).

The ai-agent service now **words everything a client shows around products** in the
reply's language, so a widget shows it as it is - no translation, no language logic.
The language is decided by the service (`reply_language`): Arabic once the customer
writes Arabic (sticky), English otherwise, and always English while the service's
`customer_agent.arabic_replies` setting is off.

## 1. Every product carries `display`

On `POST /v1/chat` and the photo search's pick (`presentation.products[]`, `presentation.focus`,
`presentation.comparison.products[]`), the picks (`picks[]`, `liked[]` on chat and
`POST /v1/picks`) and Browse Catalogue (`GET /v1/catalog/products` → `items[]`):

```json
"display": {
  "name": "طقم أريكة زاوية قماش 4 مقاعد - رمادي فاتح",
  "kind": "طقم كنب",
  "color": "رمادي",
  "styles": ["عصري", "بسيط"],
  "seats": "4 مقاعد",
  "price": "6,950 ريال",
  "size": "الطول 139 · العرض 139 · الارتفاع 76 سم"
}
```

Show these instead of `name_english`, `main_color`, `styles`, the price and the
dimensions. `seats` and `size` are `null` when unknown - show nothing then. In
English the same block reads `"4-seat"`, `"6,950 SAR"`, `"L 139 · W 139 · H 76 cm"`.
The Arabic name is the store's `name_arabic` exactly as stored (a store that saved
English there shows English). Keep sending the **English values and ids** back in
actions, as today - `display` is for reading only.

### 1.1 What the store lists beyond the card (new)

Where the store lists them (today store 21; most stores none), `display` also
carries, each **absent** when the product has none - never `null`, so a store
without the data gets exactly the JSON it got before:

```json
"display": {
  "price": "254 ريال",
  "old_price": "289 ريال",
  "discount": "خصم 12%",
  "weight": "3.2 كجم",
  "sku": "DLC-750"
}
```

- `old_price` + `discount`: a **checked** reduction - show `price` as the price,
  `old_price` crossed out beside it, `discount` as a small badge. The server only
  sends them when the old price is really above the current one (and not an
  implausible "90%+ off"); the stored old price itself is never sent. Never add
  urgency ("ends soon") of your own - the store gives no end date.
- `rating`: the store's rating with its reviews - "4.5 from 12 reviews" / "4.5 من 12
  تقييمًا" - or "rated 4.5" / "التقييم 4.5" where the store gives no count; absent
  where it rates the product not. Draw it on the card as it comes.
- `weight`: worded with its unit. `sku`: the store's code as stored - draw it
  with `labels.card_sku` ("SKU {sku}" / "رمز المنتج {sku}").
- A product may also carry `listing` (`material`, `rating`, `review_count`,
  `weight_kg`, `sku`, `warranty_months`) - English values for reading, absent when
  empty; a `review_count` always comes with its `rating` (a rating may come without
  a count). Draw the card from
  `display`, not from `listing`.

The comparison table (`presentation.comparison.rows[]`) gains rows for **main
material, rating, weight, warranty and discount**. **Draw every row it sends,
filled or not**: a cell with `known: false` is a detail the store left empty -
show `labels.not_listed` ("Not listed" / "غير مذكور"), never drop the row. Only
details the compared kinds do not have are left out by the server (seats on a
coffee maker, a depth on a rug). A piece whose store recorded only one floor size
shows it in the width row with `one_side: true` and `display` worded as listed
("240 cm (one side listed)" / "240 سم (مذكور ضلع واحد)"). Every known cell but a seat
count carries `display` - the value worded for the reply's language: the price
("3,719 ريال"), each size ("250 سم"), the kind, colour, styles and main material in
the vocabulary's words ("كنبة", "بيج", "عصري، بسيط", "قماش بوليستر"), the rating,
weight, warranty and discount ("4.5 من تقييمين", "24 شهرًا", "خصم 20%، كان 1,250
ريال") - show it in place of `value`, which stays the English the agents read
(2026-12-30). Row names are `labels.field_main_material`, `field_rating`,
`field_weight`, `field_warranty`, `field_discount`.

## 2. Every reply carries `labels`

`ChatResponse.labels` - **every word a widget draws around the conversation**, in
the reply's language (about 120 strings; the full list with English and Arabic is
`app/services/card_labels.py`, or call `GET /v1/labels?language=ar`). Chat replies,
photo-search replies and room-picture replies all carry it. Grouped:

| Group | Labels |
|---|---|
| Product card | `select`, `selected`, `more_like_this`, `not_this_one`, `compare`, `view_product`, `like`, `liked`, `like_product`, `unlike_product`, `widened`, `your_pick`, `show_different_options` |
| Compare bar | `compare_same_kind`, `compare_limit`, `compare_title`, `compare_count`, `compare_need_two`, `compare_one_more`, `stop_comparing`, `clear` |
| Picks tray | `your_picks`, `goes_with`, `what_goes_with`, `what_goes_with_product`, `remove_pick`, `focused_pick` |
| Catalogue tile | `add`, `view`, `room_limit`, `show_more` (the button under a chat search's cards) |
| Room package (section 4) | `room_package`, `your_seating`, `seating_option`, `choose_this`, `not_this_option`, `more_options`, `status_*`, `locked`, `already_owned`, `swap`, `swap_piece`, `remove`, `remove_piece`, `add_to_room`, `use_this_piece`, `choose_replacement`, `room_in_cart`, `each`, `new_spend`, `budget_up_to`, `budget_under`, `within_budget`, `over_budget`, `total_mixed_units`, `total_nothing_priced`, `camera_view`, `view_corner`, `view_eye_level`, `view_isometric`, `view_top_down`, `visualize`, `upload_room_photo`, `place_in_my_room`, `change_photo` |
| Card of questions | `narrow_down`, `quick_taps`, `narrow_these_down`, `up_to`, `cancel`, `anything_else`, `remove_chip`, `choice_or` (between several chosen chips in the message it sends) |
| Comparison table | `comparison_heading`, `comparison_field`, `field_<row.field>` (one per comparison field: `field_price`, `field_main_color`, ...), `comparison_different`, `comparison_same`, `listed_dimensions`, `listed_caveat`, `not_listed`, `not_listed_title` |
| Reply chips | `quick_reply`, `goes_well_with_it`, `also_goes_well_with_it` |
| Room picture | `render_title`, `render_view`, `render_outdated`, `full_screen`, `open_full_screen`, `close`, `download`, `edit_selection`, `render_again`, `try_this_view`, `render_alt_furnished`, `render_alt_view`, `room_visualisation` - name the picture's camera with `view_<render.view>`, not the English `view_label` |
| The customer's own message after a tap | `say_like`, `say_not_this_one`, `say_what_goes_with`, `say_more_like`, `say_compare`, `show_different_options`, `say_without`, `say_take_option`, `say_not_option`, `say_more_seating`, `say_other_options`, `say_remove_piece`, `say_add_to_room`, `say_use_option`, `say_visualize_room`, `say_place_room`, `say_place_selection`, `say_visualize_selection`, `say_show_selection`, `say_show_selection_in_room`, `pieces_one`, `pieces_many` - send it as the `message` beside the structured action, as the console does |
| Lists | `list_separator`, `list_and` - "a, b and c" / "a، b وc" |
| Browse Catalogue | `catalog_title`, `close_catalogue`, `step_pick`, `step_room`, `try_again`, `loading_catalogue`, `back_to_products`, `nothing_picked`, `products_one`/`products_many`, `catalog_max_products`, `catalog_total`, `visualize_room`, `render_unavailable`, `waiting_for_reply`, `sort_*`, `search_*`, `clear_search`, `filter_*`, `all_categories`, `all_types`, `any_colour`, `any_style`, `min_price`, `max_price`, `min_short`, `max_short`, `clear_filters`, `no_matches`, `catalog_page`, `previous_page`, `next_page`, `size_error`, `room_*` (the room step's fields), `in_the_room`, `upload_room_photo_long`, `room_photo_note`, `fit_*` (the fit check), `quantity_of`, `one_fewer`, `one_more`, `at_most_per_product` |

Placeholders to fill: `{name}` (a product's `display.name`, a room piece's kind, a
chip's label), `{names}` (several names joined with `list_separator` and `list_and`),
`{count}`, `{max}`, `{price}` (a worded price from `display`), `{number}` (an option's
position), `{view}` (the camera's `view_*` name), `{pieces}` (`pieces_one` or
`pieces_many`), `{size}`, `{style}`, `{room}`, `{min}`, `{page}`, `{pages}`, and the fit check's `{covered}`,
`{floor}`, `{percent}`, `{aim}`, `{length}`. **An Arabic label may leave a
placeholder out** - the customer's Arabic message names no product, as the card beside
it already does - so fill whatever is there and ignore what is not. Use the **latest
reply's** labels for things outside a reply (tray, compare bar, catalogue).

Before the first reply: `GET /v1/labels?language=ar` (or `en`) returns the same object.

**Which assistant a reply is from:** `agent` is `sara` (shopping, and the greeting on
the first reply), `salman` (sales) or `nora` (interior design). `sara` was `sarah`
until 2026-10-16 - map `sara` to "Sara" / "سارة" and its photo, and treat `sarah` the
same while an old reply may still be on screen. The reply's own words introduce it
by that name. `faysal` (store support) is a fourth.

**Who worked on the turn (2026-10-21):** `workflow` is `{owner, handoffs}` -
every agent that worked on the turn, in order, ending with the one who replied
(`agent`). Two or more handoffs can be shown as "Sara → Salman".

**Live progress:** `POST /v1/chat/stream` takes the same body as `/v1/chat` and
answers with server-sent events: `event: progress` (`{"agent", "phase"}`, phase
one of `routing`, `working`, `searching`, `designing`, `updating_cart`,
`checking_store`, `writing`) while the agents work, then exactly one
`event: reply` whose data is the committed chat response, or one `event: error`
(`{"code", "message"}`). If the stream ends without a reply, re-read the session
(`GET /v1/cart`, or the next turn with its revision) - never resend the message.

## 3. Browse Catalogue takes `language`

`GET /v1/catalog/products?...&language=ar` → tiles' `display` in Arabic.
`GET /v1/catalog/facets?store_id=..&language=ar` → each category, sub-category,
colour and style option carries `label` (show it; send its `value` back as the
filter), and `studio.style_labels` maps each room style value to its name - the room styles are every style in the vocabulary, whatever the store tags, since a room's style describes the room.
Pass the conversation's latest `reply_language`. The facets' `studio.room_types` labels
and `price.currency_label` ("ريال", for a total the widget adds up) are in that
language too.

## 4. A room package reads in the reply's language too

`presentation.room`, `presentation.seating_bundles[]` and `presentation.chosen_seating`
(the whole-room package and the seating combinations) carry the same kind of text:

```json
"items": [{ "...": "...", "display": {
  "name": "مرآة زجاجية بخزانة ليلية ذات Drawer 2 - مرآة فضية",
  "kind": "كومودينة",
  "seats": null,
  "price": "1,360 ريال",
  "line_total": "2,720 ريال"
}}],
"totals": { "...": "...", "display": { "new_spend": "10,570 ريال", "budget": "12,000 ريال" } }
```

`line_total` is `null` for a piece the customer already owns (show "—"). Build the
card's words from `labels`: the heading `room_package` (or `seating_option` /
`your_seating`), the badge `status_complete|partial|infeasible` from `status`,
`each` with `{price}` = `display.price`, `budget_up_to` (or `budget_under` when
`budget_max_exclusive`) with `{price}` = `totals.display.budget`,
`within_budget`/`over_budget` from `within_budget`, `total_mixed_units` /
`total_nothing_priced` from `total_unavailable`, and the camera views and buttons
(`view_*`, `visualize`, `upload_room_photo`, `place_in_my_room`, `change_photo`).
Keep sending the view's **value** (`corner`, `eye_level`, ...) and the piece's
position back, as today.

The pieces card (`presentation.piece_picker`) sends `submit_message` when its
button is tapped: fill `{pieces}` with the ticked pieces' `label`s joined by
`piece_separator` ("أريد هذه القطع: سرير، كومودينات، سجادة") and send it as the
customer's message. `submit_label` and `choose_for_me` are already worded.

Arabic lines that start with a number ("950 ريال للقطعة") need right-to-left
direction to read in order - render text with `dir="auto"` (or `rtl` in an Arabic
layout).

### 4.1 A room piece's options: "Use this", never "Add to cart"

When the cards are the alternatives for one piece of the room, the
presentation says so: `product_source: "room_options"` and `options_for_piece`
(the piece, by its card's place in the room package). Above the cards, draw
`choose_replacement` ("Choose a replacement {name} - tap “Use this”…", `{name}`
the piece's kind). Draw each card with one action, `use_this_piece` ("Use this
{name}", `{name}` the card's `display.kind`; in Arabic "استخدم هذا", with no
placeholder - 2026-12-30): it sends `bundle_action`
`{"kind": "swap", "bundle_ordinal": options_for_piece, "alternative_ordinal": <the
card's place>}` with `say_use_option` as the message. Do not offer Select / Add to
cart or Like on these cards: the option replaces the piece in the room, and
`POST /v1/picks` refuses a tick on them (`pick_unavailable`, reason
`room_option`).

A room just designed is drawn only once the agent has checked it - a reply
may describe a room before its package appears on a later reply.

### 4.2 What goes with a pick: small kind cards

Right after a product is added (6, `follow_up`), Salman shows what goes with it:
a short line, then a grid of **one product per kind** (a nightstand, a lamp, a
rug), each standing for its kind. The presentation marks it:

```json
"presentation": {
  "kind_cards": true,
  "more_options": false,
  "kind_names": {"nightstand": "Nightstands", "carpet": "Rugs", "table-lamp": "Table lamps"},
  "products": [ {"commerce": {"category": "tables", "subcategory": "nightstand"}, "image_url": "..."} ],
  "choices": [
    {"label": "Design my room around it", "value": "Design the bedroom around my bed", "highlight": false},
    {"label": "Visualize the bed in my room", "value": "Visualize the bed I just added in my room", "highlight": false},
    {"label": "Shop another product", "value": "I'd like to shop for another product", "highlight": false},
    {"label": "Go to my cart", "value": "Show me my cart", "highlight": true}
  ]
}
```

- **Draw each product as a small card** - its `image_url` and its kind's name,
  `kind_names[commerce.subcategory]` (customer words in the reply's language:
  "Rugs", "سجاد" - never the catalog's "carpet"). No price, no product name, no
  buttons: a small card is not bought from the grid.
- **A tap on a card opens that kind's page.** Send the kind's name as the
  message and `product_action` `companion` with the card's own `commerce`:

  ```json
  {"message": "Show me nightstands",
   "product_action": {"kind": "companion", "category": "tables", "subcategory": "nightstand"}}
  ```

  The action is what routes it - straight to Salman, whose page of that kind
  follows the designer's plan for the pick, **the card's product first**. Sent as
  words only, it is read like a typed message and may reach another agent. The
  page that comes back is an ordinary list (`kind_cards: false`,
  `more_options: true`) with full cards and their buttons.
- **The chips under the cards** (`presentation.choices`) are only the server's,
  sent as words - the behaviour simulator's four, in this order (2026-12-29):
  "Design my room around it" (only when the piece can start a room; what it
  says names the room where it is known), "Visualize the bed in my room" (only
  where pictures are set up), "Shop another product" and "Go to my cart". Draw
  them **under the cards, on the same left edge**, with no "Quick reply" label;
  "Go to my cart" comes with `"highlight": true` - draw it filled (see "A filled
  chip" below). There are no kind chips beside
  the cards - the cards are the kinds. The labels `another_kind`,
  `design_named_room`, `design_room_around`, `design_a_room`,
  `visualize_named_room` and `visualize_cart` are still sent, for older widgets,
  but no chip uses them.
- **No "different options" button** under the grid (`more_options: false`):
  it is a mix of kinds, not one list to page. (Since 2026-12-14 no grid has one:
  `more_options` is always false, and "show me more" is asked in words.)

### A filled chip: `highlight` (new, 2026-12-31)

Every chip in `presentation.choices` carries `"highlight": true | false`. Draw a
chip with `highlight: true` **filled** (the brand colour as its background, white
words) and every other chip outlined, and draw the chips **in the order sent** -
never move or colour a chip by reading its words. At most one chip is
highlighted. It is the add to the cart, which the server sends first:

- beside a new list of products: "Add 2nd to cart", then Compare 1st and 2nd,
  View 2nd details, Check if 2nd fits, Go to my cart;
- beside one product's details, or a fit that fits: "Add 2nd to cart" / "Add
  this to cart", first;
- beside a comparison: the add for the product the reply leans to, first ("Add
  2nd to cart", then "Add 1st to cart" outlined, then Check if 2nd fits);
- beside a designed room: Add the room to my cart (or Add remaining products),
  then Swap a product, Add finishing pieces.

Where there is no add - beside the grid of what goes with a pick, a picture of a
piece already in the cart, or after a whole room goes into the cart - "Go to my
cart" is the highlighted chip, in the place it is sent. A reply may
have none highlighted (a question's answers never are). An older widget that
ignores the field still works: it draws the add chip first, outlined.

```json
"choices": [
  {"label": "Add 2nd to cart", "value": "Add the 2nd one to my cart", "highlight": true},
  {"label": "Compare 1st and 2nd", "value": "Compare the 1st and 2nd ones", "highlight": false}
]
```

### One card an agent recommends

When an agent singles out one product in words ("I'd choose the second
sofa") and nothing new was searched, the reply comes with that product's card:
`product_source: "detail"`, one product. When it is one of the cards of the
list on screen, the product carries its `presented_ordinal` and the
presentation that list's `list_revision`: draw the card with the same buttons
as on the list (Select / Add to cart, Like, More like this), acting on that
list and position exactly as a tap on the list's card would. Without
`list_revision` it is a product shown on its own, with no buttons. (Since
2026-12-16; `product_details` - "tell me about the second one" - comes the same
way.)

### Show more: a list shown a few at a time

A product list in the chat - a search by any agent and its pages, More like
this, a kind's page after a pick, and a room piece's options (`product_source`
`room_options`, whose cards say "Use this") - comes with up to 9 products and
`presentation.shown_first` (3) when there are more than that. Read
`shown_first` on every list, whatever its `product_source`:

- **Draw the first `shown_first` cards** and, under them, a button worded
  `labels.show_more` ("Show more" / "عرض المزيد").
- **Each tap reveals `shown_first` more**, on the page only - no request, no
  message. Once every card shows, the button is gone (9 cards: 3, 6, 9, none).
- **Every card is already the customer's**: Select, Like, Compare and "the
  seventh one" work on a card still hidden, by its `presented_ordinal`.
- **Absent `shown_first`** (any other list, or 3 or fewer cards): draw them all.
  A widget that ignores it draws all 9, which still works.
- **Once every card shows**, nothing is drawn in place of Show more. The
  Show similar options and Show different options buttons (2026-12-15) were
  removed on 2026-12-29: `presentation.similar_options` and
  `presentation.different_options` are no longer sent, so a widget that still
  reads them draws neither. A tap a widget still sends - `"search_action":
  {"kind": "more_options"}` (the next page) or `{"kind": "different_options"}`
  (Sara asks what they would like to change) - is still answered, and
  `labels.show_similar` / `labels.show_different` are still sent for such a
  widget; drop the buttons when convenient.
- **"Show similar options" and "Show different options" as chips**
  (2026-12-30): when the shopper turns the cards down with no reason, Sara asks
  whether they want more like these or something different, and those two
  chips carry `search_action` `{"kind": "more_options"}` and `{"kind":
  "different_options"}`. Send the structured action with the chip's `value` as
  the message, as for any chip with an action.
- A kind chip still sent beside an ordinary list (no `kind_cards`) carries the
  same `product_action` `companion` and is tapped the same way, with its
  `value` as the message.
- Each cart line names its room (`room`) once it is known.

## 5. Furniture Finder runs as the shopper

`POST /v1/furniture-finder/photos` and `POST /v1/furniture-finder/picks` keep their
bodies and answers, but are now answered by **Zory's own finder** (the photo is
uploaded and detected with `process_furniture_finder`, a picked piece matched with
`get-recommendations`), **run as the shopper**. The gateway must forward the widget
session it already verified, on both calls:

| Header | Value |
|---|---|
| `X-Zory-Widget-Token` | the shopper's widget access token (member, or anonymous visitor) |
| `X-Zory-Widget-Key` | the widget key the token was issued for (`ai-agent`) |
| `X-Zory-Widget-Store-Id` | the store's public id (uuid, or Salla id) |

- **Billing:** unchanged - the photo is a search in the ai-agent session, as the
  gateway bills it today. The ai-agent marks the detection as an inner step
  (`step_type`), so Zory does **not** charge the finder again.
- **Without the headers**, the ai-agent refuses with `403 finder_access_refused` -
  unless it runs as local (`ZORY_ENVIRONMENT=local`) with
  `ZORY_FURNITURE_FINDER__LOCAL_WIDGET_KEY` set, when it signs in an anonymous
  Product Discovery visitor of its own instead of the shopper. `docker-compose.yml`
  sets `ZORY_ENVIRONMENT=local`, so keep `LOCAL_WIDGET_KEY` out of any server real
  shoppers reach.
- **A refused token is never retried** as anyone else: a forwarded token Zory
  rejects (expired, most often) is answered `403 finder_access_refused`, and the
  widget refreshes its session and tries again.
- **Errors** (our wording, Arabic for an Arabic session): `finder_access_refused`
  (403 - token missing, expired or not for this store), `detection_unavailable`
  (503), `visual_search_unavailable` (503), plus the existing `image_rejected` and
  `finder_image_not_found`.
- A malformed header is refused with 422 before anything runs.


## 6. The cart - "Add to cart" and the store's own cart

**Select now means Add to cart.** The picks tray is the cart (CLAUDE.md 36): the
card button (`select` = "Add to cart", `selected` = "In cart"), a typed "add the
7th one", a seating combination's button and a designed room's "Add the room to my
cart" chip all put products in the same list, with how many of each. The ai-agent keeps the
cart in the conversation; the widget copies every change into the store's own cart.

**Where the cart comes from.** Every chat reply and every `POST /v1/picks` answer
carries `cart` (absent = unchanged, as for `picks`); `GET /v1/cart?session_id=&store_id=`
reads it without a turn (an unstarted session is an empty cart at revision 0).

```json
"cart": {
  "lines": [{"pick": 1, "quantity": 2, "name_english": "...", "image_url": "...",
             "unit_price": "3600.00", "price_unit": "SAR", "line_total": "7200.00",
             "kind": "armchair", "display": {"name": "...", "price": "3,600 SAR"},
             "line_total_display": "7,200 SAR",
             "product": {"uuid": "...", "salla_id": "1660240108", "url": "https://..."}}],
  "item_count": 3,
  "totals": [{"price_unit": "SAR", "amount": "11200.00", "display": "11,200 SAR"}],
  "unavailable": 0,
  "changes": [{"product": {"uuid": "...", "salla_id": "1660240108", "url": "..."},
               "name": "...", "quantity_before": 0, "quantity_after": 2}]
}
```

- Draw the tray from `cart.lines`: `display.name`, `display.price` (each),
  `line_total_display`, and a − / + stepper. Totals: `cart_total` ("Total {price}")
  with each `totals[].display` - one per currency, never added together. A line
  chosen for a designed room carries `room` ("Living room"): show it as a tag. A
  room package with `in_cart` is a record - tag it `room_in_cart` and draw no
  Swap, Remove or Add all.
- **The agent asks Salla first.** On a Salla store, before a product enters our cart
  (or its quantity rises) the agent checks Salla's storefront: a product that is not
  this store's, out of stock, or past one order's limit is never put in our cart -
  the reply says why, and a tap gets `409 pick_unavailable` with words to show
  ("That product can't be added to this store's cart.", "That product is out of
  stock.", "The store takes up to 3 of this product per order."). So Salla refusing
  at `addItem` is now rare (a colour or size skipped, stock that moved) - still undo it.
- **The cart holds 100 products** however they are added: a tap past it is refused
  (`pick_limit`); a typed add or an offer's yes gets the reply "Your cart is full -
  remove a product from it to add another." and changes nothing.
- **Changing it:** `POST /v1/picks` with `{"kind":"quantity","pick":N,"quantity":Q}`
  (1..`cart_max_quantity`, default 20 - else 422 `cart_quantity`), `{"kind":"deselect","pick":N}`
  to remove, `{"kind":"select","ordinal":N,"list_revision":R}` to add a card (cart
  full - default 100 products - is 422 `pick_limit`). After a new pick the answer
  carries `follow_up` - send it to `/v1/chat` **unchanged**, beside your
  `session_id` and `store_id`:

  ```json
  "follow_up": {"message": "I've added the Handmade Sarouk Rug to my cart",
                "product_action": {"kind": "added_to_cart", "pick": 5}}
  ```

  The message is already in the conversation's language; the action is what
  routes the turn (what goes with it, or the next piece of what they are still
  choosing). Build nothing and word nothing; with no `follow_up`, send nothing.
- **"I like the fifth one" asks first.** The reply offers it - its price and what the
  cart would then come to - with two chips in `presentation.choices`: Yes
  (`offer_add`, carrying `product_action: {"kind":"add_to_cart","card":{...}}`) and
  Not now (`offer_not_now`, words only). Send a chip's `product_action` with its
  `value` as the message, as for any chip; the yes adds it and answers like a tap
  (the pick and what goes with it). `card` may be null: the piece in focus.
- **A piece the store refused offers similar ones.** When the store's cart would not
  take the one piece they asked for and the turn did nothing else, the reply ends on
  "Would you like to see similar ones instead?" with two chips: Show similar ones
  (carrying `product_action: {"kind":"more_like_this","card":{...}}`, or none - then
  the piece in focus) and Keep browsing (words only). Like the offer's Yes / Not now,
  draw them together beside the question - never under "also goes well with it".
- **Favourites are `liked` only.** `picks` are the cart now: draw them as "in cart",
  never as favourites.
- **Adding a room:** a designed room has no button of its own since 2026-12-30: it is
  the reply's chip, Add the room to my cart or Add remaining products, carrying
  `bundle_action: {"kind": "add_to_cart"}` (6.1) - every piece being bought, with its
  quantity; pieces they already own stay out. A seating combination's button is
  `add_all_to_cart` ("Add all to cart · {price}", with its own total) and sends the
  existing `search_action` `combination` / `choose`.
- **Copying into the store's cart (Salla).** Only the storefront page can write the
  shopper's cart. Sync from the whole cart, not only from `changes`: a reply that
  never reached the page (Stop, a dropped connection, a closed tab) still changed our
  cart, and its `changes` are gone. Keep what you last put into Salla per product
  (`product.uuid` → quantity, in `sessionStorage`), and on every `cart` you receive
  make Salla match `cart.lines`; `changes` is then only a hint for messages. Each
  difference is handled like a change:
  1. quantity went up: `POST /api/widgets/cart/salla-item/` (Zory, widget session) with
     `{"product": change.product.uuid, "quantity": quantity_after - quantity_before}`
     (`"salla_product_id": change.product.salla_id` names it as well).
     It checks the product is this store's and in stock (409 `out_of_stock`), and
     returns `cart_item` plus any `options` the product needs.
     If `requires_options`, ask the shopper and fill `cart_item.options` as
     `{<option id>: <value id>}`. Then call `salla.cart.addItem(cart_item)`.
     Several changes at once ("Add all to cart") go in one call:
     `{"items": [{"product": ..., "quantity": ...}, ...]}` (up to 20). The answer has a
     result per item in the same order (`ok: true` with the fields above, or `ok: false`
     with `code`/`detail`/`detail_arabic`), `cart_items` - the ready ones, to hand
     `salla.cart.addItem` one by one - and `all_ready`. Take each `ok: false` item back
     out of our cart (step 3). The batch form is Zory commit `7c8f46a` ("mutiple-cart"),
     on `stage`; it reaches stageapi once that is on `release-branch`.
  2. quantity went down or to 0: update or remove that product's line in the Salla
     cart (Twilight's cart item calls, matched by `salla_id`).
  3. if Salla refuses (out of stock, a required option skipped), take it back out of
     our cart: `{"kind":"deselect","pick":N}` (or a `quantity` back down) - so the
     agent never believes in a line the store's cart does not have.
  A store that is not on Salla answers `cart_supported: false`: keep our cart as the
  shopper's list and link each line to `product.url`. `go_to_cart` labels a link to
  the store's own cart page (Salla: `/cart`), where checkout happens.
- **Tell us when Salla's cart changes: `__CART_UPDATE__` (Salla).** The shopper can
  remove a product, change a quantity or add one on Salla's own cart page, and only
  the page can see that. So **whenever Salla's cart changes** (Twilight's cart
  events), send the whole Salla cart as an ordinary chat message
  (`/api/widgets/ai-agent/chat/`):
  ```
  __CART_UPDATE__[{"salla_id":1660240108,"quantity":2},{"salla_id":1660240109,"quantity":1}]
  ```
  One entry per Salla cart item: `salla_id` = the item's `product_id`, `quantity` =
  its quantity (the same product twice with different options is fine - they add
  up). `__CART_UPDATE__[]` = the Salla cart is empty. It is **not a chat turn**:
  Zory sees the prefix and only syncs the cart - no AI, no session charged, nothing
  archived, nothing to draw in the chat. The answer is the cart:
  ```json
  {"cart_update": true, "session_id": "...", "session_revision": 7, "cart": {...}}
  ```
  Use `cart` for the cart icon / tray, and draw no message bubble. On the stream
  route the same answer comes as one `reply` event. A broken update is `400
  invalid_cart_update` (not a JSON list) or `400 invalid_request` (a line without
  a whole `salla_id` / `quantity` ≥ 1); nothing changes. Rules:
  1. **Don't send it for your own copies.** Your `salla.cart.addItem` / update calls
     also fire Salla's cart events; wait until all of them from one reply have
     settled, then send one update (or skip it - our cart already has them).
  2. **Never while a message is waiting for its reply.** Queue it and send it after:
     both save the same conversation, and the update is safe to repeat.
  3. Could not read Salla's cart → send nothing (never `[]` for "unknown").
  4. After the answer, refresh your record of what is in Salla (`product.uuid` →
     quantity) from `cart.lines`; it has no `changes`, so nothing is copied back.
  Optionally, a chat turn may also carry the Salla cart as its own field
  (`"store_cart": [{"salla_id": ..., "quantity": ...}]`): it is synced the same way
  just before the agent answers. Only on Salla stores; elsewhere don't send either.
- The cart lives as long as the conversation (`ZORY_SESSION__TTL_S`); the store's
  own cart outlives it.

## 6.1 The room form (new, 2026-11-19; one form since 2026-12-30)

Plans: `docs/room-form-plan.md`, `docs/room-one-form-plan.md`. When Nora starts a
room, her reply carries `presentation.room_form` beneath its one-line message.
It is the room's only set of questions: nothing is asked after it, and the room
comes back on the next reply.

```json
{"number": 1, "submit_label": "Create room plan",
 "budget_needed": "Choose or type a budget", "budget_missing": false,
 "note_label": "Anything else you'd like me to keep in mind? (Optional)",
 "note_placeholder": "e.g. keep the walkway clear, or a reading corner",
 "questions": [
   {"kind": "budget", "label": "Budget for the whole room", "required": true, "max_choices": 1,
    "placeholder": "or type your amount",
    "choices": [{"key": "5000", "label": "5,000 SAR"}, {"key": "10000", "label": "10,000 SAR"}]},
   {"kind": "size", "label": "Room dimensions", "max_choices": 1, "choices": [],
    "dimensions": {"length_label": "Length", "width_label": "Width", "unit": "m",
                   "step": "0.1", "minimum": "1", "maximum": "30"}},
   {"kind": "seats", "label": "How many people usually sit there?", "max_choices": 1,
    "choices": [{"key": "1-2", "label": "1–2"}, {"key": "3-4", "label": "3–4"}]},
   {"kind": "purpose", "label": "What is it mostly for?", "max_choices": 1,
    "choices": [{"key": "family", "label": "Family time and TV"},
                {"key": "hosting", "label": "Hosting guests"}]},
   {"kind": "colours", "label": "Colours", "max_choices": 3,
    "choices": [{"key": "Beige", "label": "Beige"}]},
   {"kind": "style", "label": "Style", "max_choices": 2, "placeholder": "or describe the look",
    "choices": [{"key": "Japandi", "label": "Japandi"}, {"key": "you_decide", "label": "You decide"}]}
 ]}
```

**Draw:** each question's `label`, its `choices` as chips (pick up to
`max_choices`), and - when `placeholder` is set - a text box beside them. The
size has `dimensions` and no chips (since 2026-12-30): one field, the room's
length × width - two number boxes on one line, with up and down, `step`,
`minimum` and `maximum`, the `unit` after them. Any
question may be missing (already known, or not asked for this room: `seats` and
`purpose` come for a living room, `seats` alone for a dining room; colours and
style are left off when a piece in their cart sets the room's look). Last, a
text box (`note_label` above it, `note_placeholder` inside it), optional. One
button, `submit_label`. The words are in the reply's language; never translate
them.

**The budget is required.** The button sends only with a budget chip or text;
otherwise show `budget_needed` under the budget and send nothing. When
`budget_missing` is true, mark the budget question the same way.

**Send** one chat request with the customer's words (`labels.room_form_sent`)
and:

```json
"room_form_action": {"form": 1, "budget": "10000", "budget_text": null,
  "length_m": 4, "width_m": 5, "colours": ["Beige"], "styles": ["Japandi"],
  "look_text": "a bit of green", "seats": "3-4", "purpose": "hosting",
  "note": "keep the walkway clear"}
```

Keys exactly as the form gave them; a text box's words as typed; the size boxes
as numbers in metres, both or neither (`length_m`, `width_m`); `size` (a chip
only older forms offered) is no longer sent. Nothing else
on the request changes. A form whose `number` is not the newest is stale: send
nothing from it.

**The room, once designed** (`presentation.room`): a piece the cart already
holds carries `"in_cart": true` - draw it tagged with `labels.room_in_cart`
("In your cart") in place of its lock. Beside a room not yet in the cart the
reply's `choices` are code's: Add remaining products - or Add the room to my
cart when none of it is in the cart (`bundle_action` `add_to_cart`), first and
`highlight: true` - then Swap a product (words only) and Add finishing pieces
(`bundle_action` `finishing_touches`).
A room over its budget, or a reply that asks its own question beside the room
("which piece would you like to swap?"), has the reply's choices instead. Once the
room is in the cart whole the choices are Go to my cart (`highlight: true`) and Design another room
(`bundle_action` `room_done`); when the store took only part of it, the reply's own
offer for what is missing. Draw them as any choices: a tap sends the choice's `value` with its
`bundle_action`.

## 6.1.1 The fit form (new, 2026-12-29)

Plan: `docs/fit-form-plan.md`. When a customer asks whether a product fits and
their room's size is not known, Nora's reply carries `presentation.fit_form`
beneath its one-line message:

```json
{"number": 1, "title": "Check if 4 Seater Boucle Sofa - Warm Taupe fits",
 "room_label": "Which room is it for?",
 "room_choices": [{"key": "living_room", "label": "Living room"},
                  {"key": "bedroom", "label": "Bedroom"}],
 "size_label": "Your room's size",
 "dimensions": {"length_label": "Length", "width_label": "Width", "unit": "m",
                "step": "0.1", "minimum": "1", "maximum": "30"},
 "note_label": "Anything about the room? (Optional)",
 "note_placeholder": "A door, a window, where it goes",
 "submit_label": "Check fit", "skip_label": "Skip for now",
 "size_needed": "Enter the room's length and width"}
```

**Draw:** the `title`; the room's `room_choices` as chips, one to pick, under
`room_label` (both absent when the room is known); the size as two number boxes
(as the room form's `dimensions`); the note as a text box; two buttons,
`submit_label` and `skip_label`. The words are in the reply's language; never
translate them.

**The size is required for Check fit**: both boxes, or show `size_needed` under
the size and send nothing. **Send** one chat request with the customer's words
(`labels.fit_form_sent`, or `labels.fit_form_skipped` for Skip for now) and:

```json
"fit_form_action": {"form": 1, "room": "living_room", "length_m": 4, "width_m": 5,
  "note": "a door on the long wall"}
```

or, for Skip for now, `{"form": 1, "skip": true}`. The room key exactly as the
form gave it, the sizes in metres, the note as typed. A form whose `number` is
not the newest is stale: send nothing from it.

## 6.2 An order after purchase (new, 2026-12-07)

A reply about an order the shopper placed carries `presentation.order`
(`OrderPresentation`): `number`, `placed_at`, `status`, `payment_status`,
`total`, `currency`, `items` (position, title, variant, quantity, image_url,
available, warranty_until), `shipments` (status, carrier, tracking_number,
tracking_url, shipped_at, estimated_delivery_at, delivered_at), `refunds`,
`changes_possible_here` and `requests_to_the_store`. Draw it as an order card
beneath the reply; the reply's words already say what matters, so a client that
does not draw it loses nothing. Status words are the store's own and are not
in `labels`. Nothing in it is an id of the store's, and no request ever names
one: a line is always its `position`.

**An order opened by its number alone** (2026-12-10). A guest who gives only an
order number, or a shopper signed in with an account it was not placed with, gets the same card to read: no address, no tracking number or
link, and `changes_possible_here` and `requests_to_the_store` empty. Asking to
change it brings `order_access` (sign in, or verify the email or phone).
Nothing new to draw.

**The delivery address** (2026-12-10). For a shopper signed in, or verified,
with the order's own email or phone, the card carries `delivery_address` (one
line, where the store has the order going now) and `delivery_address_label`,
in the reply's language. Absent for anyone else, and where the store gives
none. Draw it above the new address; no agent is shown it.

**The new address** (2026-12-10). After a shopper changed the delivery address
in this chat, the card also carries `new_address` (one line, as they entered
it) and `new_address_label` ("New delivery address", or "New address sent to
the store" where the store applies it itself), in the reply's language. Draw
both; no agent is shown the address.

The agent reads orders only as the shopper, so the widget must be signed in and
the gateway must forward the three `X-Zory-Widget-*` headers on every chat turn
(it already does for chat, section 5). The console cannot look orders up.

## 6.3 Who the shopper is, and proving the orders are theirs (2026-12-08)

The gateway tells the agent who the shopper is on every chat turn
(`shopper_identity`: `anonymous`, `signed_in` or `phone_verified`, read from
the widget token - the widget sends nothing for it). The agent first looks for
the orders placed with what the shopper has already proved. The order number
is never asked for: it proves nobody.

When nothing is proved yet, or nothing was placed with what is proved, a reply
carries `presentation.order_access` (`OrderAccessPresentation`, labels in the
reply's language):

```json
{"reason": "orders",
 "sign_in_label": "Sign in to the store",
 "email_label": "Verify the email used for my order",
 "phone_label": "Verify the phone number used for my order"}
```

Draw it as a card with a button for each label present. `sign_in_label` is
only for a shopper who has proved nothing yet (`shopper_identity: anonymous`):
one already signed in or phone-verified is never asked to sign in again, so a
reply about their own missing orders carries only `email_label` /
`phone_label`. Each of those appears only where the store's platform finds
orders by it (BigCommerce: no phone), and a store that cannot read orders at
all sends no card at all. All three are the widget's own work; the chat and
the agent are not involved, so the email, the phone number and the code never
appear in the conversation and cost no model call.

`sign_in_label` opens the widget's own store sign-in (Continue with Salla, or
that platform's equivalent) - the same flow "Logged in to the store but not to
the widget" describes - and resends the pending turn once it returns with the
new token; the agent sees the next turn as `shopper_identity: signed_in`. For
`email_label` / `phone_label`, show an input, then a code input, and call the
platform directly with the widget's bearer token and the usual `X-Zory-*`
headers (section 5):

```text
POST /ecommerce-stores/orders/email/challenge/   {"email": "ali@example.com"}
  -> {"challenge_id", "sent_to": "a**@example.com", "expires_at"}
POST /ecommerce-stores/orders/email/verify/      {"challenge_id", "code": "167166"}
  -> {"orders": [...summaries...], "email_verified": true, ...}
POST /ecommerce-stores/orders/phone/challenge/   {"phone": "+966 55 123 4567"}
  -> {"challenge_id", "sent_to": "+966*****4567", "expires_at"}
POST /ecommerce-stores/orders/phone/verify/      {"challenge_id", "code": "167166"}
  -> {"orders": [...summaries...], "phone_verified": true, ...}
```

The email code comes by email, the phone code on WhatsApp. Refusals are the
platform's `{code, detail, detail_arabic}`: `no_orders_for_contact`, `invalid_email`, `invalid_phone`,
`email_not_supported`, `phone_not_supported`, `code_recently_sent` (60 s
before a resend), `code_not_sent`, `code_incorrect` (let them retry),
`code_expired` and `too_many_code_attempts` (offer a new code),
`verification_not_found`, `too_many_order_lookups`. A verified email or phone
is a proved contact for a week. A code is sent only where the store has
orders placed with that email or phone; with none, the challenge answers
`no_orders_for_contact` (404) and no code is sent. Close the card and send a
chat turn in the shopper's words ("That phone number has no orders here")
with `{"order_action": {"kind": "contact_not_found"}}`: Faysal answers that no
orders were found, and his card offers "Try again" or "Contact the store".

**Nothing found again.** From the second search in a chat that finds no
orders, the card also carries `try_again_label` ("Try again") and
`contact_store_label` ("Contact the store"), and the reply carries
`presentation.support`. Show those two first: "Try again" opens the card's
usual buttons (email, phone), "Contact the store" opens the store's WhatsApp
and Email buttons from `support`, drawn as everywhere else. Don't draw
`support` separately under that reply.

Once verified, do not wait for the shopper to type again: send one chat
message on their behalf, worded by the widget ("Show my orders"), so the
agent lists or shows the orders at once. Draw the card only when a reply
carries `order_access`: the server sends it only where the store's orders can
be read, so it is never offered where it cannot help.

A number or a code typed into the chat is not handled: the agent points at
the card. There is no chat path for them.

**Where in the widget** (branch `ai-agent-widget`, `frontend/src/widget/`):
`types.ts` for `OrderAccessPresentation`; `components/AssistantTurn.tsx` to
draw the card beneath the reply, beside the support buttons; a small
`orderPhone.ts` for the two direct calls; `useAgent.ts` unchanged. Keep
drawing `presentation.order` (6.2) as the order card.

## 6.4 Order cards: the change code, a new address, where the store should reply (2026-12-08)

Three things an order flow needs from the shopper must never be typed into the
chat, where they would sit in the history and reach the model on every turn:
the code emailed to confirm a change, a new delivery address, and the WhatsApp
number or email the store's team should answer a request on. The server draws a
card for each, beneath the reply, with every word in the reply's language; the
widget sends what the shopper enters as `order_action` on the chat request,
with a `message` the widget writes itself that holds none of the values. The
agent is told only that it arrived.

**What the server sends**

- `presentation.order_code` - on every reply while a change waits on its code
  and the code can still be used (an expired one's card is gone):

```json
{"sent_to": "a***@example.com", "expires_at": "2026-12-08T10:10:00+00:00",
 "label": "Enter the code we emailed to a***@example.com",
 "submit_label": "Confirm", "cancel_label": "Cancel"}
```

- `presentation.order_form` - when a change needs a new address, or a request
  needs where the store should reply:

```json
{"kind": "address", "title": "New delivery address",
 "fields": [{"name": "address1", "label": "Street and number", "required": true, "format": "text", "choices": []},
            {"name": "city", "label": "City", "required": true, "format": "text", "choices": []},
            {"name": "country_code", "label": "Country", "required": true, "format": "country", "choices": []},
            "... first_name, last_name, address2, province_code, zip, phone (optional)"],
 "submit_label": "Use this address", "cancel_label": "Cancel"}

{"kind": "reply_contact", "title": "Where should the store reply?",
 "fields": [{"name": "channel", "label": "Reply on", "required": true, "format": "choice",
             "choices": [["whatsapp", "WhatsApp"], ["email", "Email"]]},
            {"name": "contact", "label": "Number or email", "required": true, "format": "text", "choices": []}],
 "submit_label": "Send", "cancel_label": "Cancel"}
```

**Each platform asks for its own address** (2026-12-10). The `address` form's
fields are the ones the store's platform takes, in the order to draw them; a
field the widget does not know is never sent. Two are lists:

- `country_code` (`format: "country"`) - a list of countries, named in the
  shopper's language by the widget; its value is the two-letter code.
- `region` (`format: "region"`) - the store's own regions of the country chosen,
  from `POST /ecommerce-stores/orders/address-places/` with `{"country": "US"}`.
  Sent back as `province_code` (the place's `id`). A country with none has no
  region: hide the field. With some, one must be chosen.

| Platform | Besides country, city, street, apartment, postal code, names, phone |
|---|---|
| WooCommerce, BigCommerce, Magento, Odoo | `region`, from the store |
| Shopify | `province_code`, typed |
| Salla | nothing - or a whole National Address, below |

**A Saudi National Address.** Where the store's platform takes a new address
only whole (Salla, once its app may read `metadata.read`, for an order going to
Saudi Arabia), the fields are these instead:

```json
[{"name": "short_address", "format": "code", "length": 8, "required": true},
 {"name": "listed_city", "format": "city"}, {"name": "listed_district", "format": "district"},
 {"name": "street", "format": "text"},
 {"name": "building_number", "format": "digits", "length": 4},
 {"name": "additional_number", "format": "digits", "length": 4},
 {"name": "postal_code", "format": "digits", "length": 5},
 {"name": "address2", "format": "text", "required": false},
 {"name": "location", "format": "location"}]
```

The city and district are pickers filled from
`POST /ecommerce-stores/orders/address-places/` (`{}` for the cities,
`{"city_id": 10}` for one city's districts; it answers
`{"places": [{"id": 10, "name": "Riyadh", "name_ar": "الرياض"}]}`), called by
the widget with its own session headers. `location` is a pin on a map. The
answer is

```json
{"kind": "address", "address": {
  "address1": "<street>", "city": "<city name>", "country_code": "SA", "zip": "12222", "address2": "...",
  "national": {"city_id": 10, "district_id": 20, "district": "<its Arabic name>", "short_address": "RHOA6045",
               "building_number": "6045", "additional_number": "2334", "latitude": 24.69, "longitude": 46.687}}}
```

A wrong value comes back as the same form again, so check before sending: the
short address is four letters and four digits and ends in the building number.

**A form that starts from the current address** (2026-12-15). For a shopper who
proved the order by their own email or phone, an `address` field may carry
`value`: what the order holds now, for the field to start with. For `city` and
`district` it is the place's `id`: choose that place once the list is read, and
leave the picker empty when it is not on it. `location` never has one - the new
address is always pinned. A field without `value` starts empty, as before.

Draw the fields in the order given; `format` is a hint (`country`: a two-letter
code picker; `phone`: with country code; `choice`: radio buttons from
`choices`). A card belongs to the latest reply only.

**What the widget sends back** on `POST /api/widgets/ai-agent/chat/` (the
gateway passes `order_action` through unchanged):

```json
{"session_id": "...", "message": "Code entered", "order_action": {"kind": "code", "code": "167166"}}
{"session_id": "...", "message": "Address submitted",
 "order_action": {"kind": "address", "address": {"address1": "...", "city": "...", "country_code": "SA"}}}
{"session_id": "...", "message": "Contact details submitted",
 "order_action": {"kind": "reply_contact", "reply": {"channel": "whatsapp", "contact": "+966551234567"}}}
{"session_id": "...", "message": "Cancel", "order_action": {"kind": "cancel", "card": "code"}}
```

The code is 4 to 8 digits, sent as 0-9 (convert an Arabic keyboard's ٠-٩).
`cancel` names its card: the code card's drops the change waiting on its code;
a form's (`"card": "address"` or `"reply_contact"`) closes only that form. A
refused value (a wrong code, an address or contact the store refuses) comes
back as an ordinary reply with the same card again.

**Where in the widget** (`frontend/src/widget/`): `types.ts` for
`OrderCodePresentation`, `OrderFormPresentation` and `OrderAction`;
`useAgent.ts` `send(...)` to put `order_action` on the body the way
`room_form_action` is; `components/AssistantTurn.tsx` to draw the code card and
the form beneath the reply, next to the room form.

**Order statuses** on the order card (6.2) now come worded: `status_label`,
`payment_status_label` and each shipment's `status_label`, in the reply's
language. Show the label; fall back to the raw value only when it is absent.
Both absent: the store gave no status we can read, so draw none.

## 6.5 The product form (new, 2026-12-14)

Plan: `docs/product-form-plan.md`. When Sara asks about a kind, her reply may
carry `presentation.product_form` beneath its one-line message - two or more
questions, with no fixed limit:

```json
{"number": 1, "submit_label": "Show me sofa options",
 "note_label": "Anything else you'd like me to keep in mind? (Optional)",
 "note_placeholder": "Tell me about your space or anything you love",
 "questions": [
   {"kind": "budget", "label": "Budget", "hint": "In this store: 400 to 4,725 SAR",
    "max_choices": 1, "choices": [],
    "range": {"minimum": "400", "maximum": "4800", "step": "100", "unit": "SAR",
              "from_label": null, "to_label": "Up to"}},
   {"kind": "seats", "label": "Seats", "max_choices": 4,
    "placeholder": "Or tell me the seats you want",
    "choices": [{"key": "2", "label": "2-seat"}, {"key": "3", "label": "3-seat"}]},
   {"kind": "size", "label": "Size", "hint": "In this store: 150 to 280 cm wide",
    "max_choices": 1, "choices": [],
    "range": {"minimum": "150", "maximum": "280", "step": "10", "unit": "cm",
              "from_label": "From", "to_label": "to"}}
 ]}
```

**Draw:** each question's `label`, its `hint` under it when set, then either its
`choices` as chips (several may be picked, up to `max_choices`) with a text box
under them showing `placeholder`, or - when `range` is set - number boxes with
up and down (`step`, `minimum`, `maximum`) and `unit` beside them: two (From,
To) when `from_label` is set, one ("Up to") when it is null. Start the From box
at `minimum` and the To box at `maximum`, the budget's box empty. Nothing is
required. One button, `submit_label`. The words are in the reply's language;
never translate them. Kinds may be `budget`, `shape`, `kind`, `colours`, `styles`,
`materials`, `seats` and `size` (`materials` and `size` are not asked today,
2026-12-16, but keep drawing them); draw any of them the same way (`shape`, on a
sofa's form, is up to four chips, one pick - Straight sofa, Sectional sofa, Single
seater sofa, Chaise lounge, those the store stocks - with no text box, titled Type). After the
questions and before the button, one last section (added 2026-12-15):
`note_label` above a text box showing `note_placeholder` - optional, up to 200
characters.

**Send** one chat request with the customer's words (`labels.product_form_sent`)
and:

```json
"product_form_action": {"form": 1, "answers": [
  {"question": "budget", "amount_to": "3000"},
  {"question": "seats", "picked": ["3", "4"], "text": null},
  {"question": "size", "amount_from": "180", "amount_to": "240"},
  {"question": "colours", "picked": [], "text": "something like olive"}
], "note": "it's for a small majlis"}
```

Keys exactly as the form gave them; a text box's words as typed; the boxes as
numbers. Send only the boxes they changed: a size box left at its starting value
is sent as `null` (or left out), never as the store's edge. Leave out a question
nobody touched (or send it with nothing in it); an empty `answers` means "show me
now". A question with `max_choices` 1 (the type) takes one chip, the newest. `note`
is the last box's words as typed, left out (or `null`) when empty. Nothing else on the request changes. A form
whose `number` is not the newest is stale: send nothing from it.

## 7. Gateway (Zory backend `core/ai_agent/`) - what to check

Read-only check on 2026-10-13 (branch `feat/agent-timed-sessions`):

| Path | Today | Needed |
|---|---|---|
| Chat (`ai_agent_views.py`) | returns `{**answer, ...}` - all new fields pass through | nothing |
| Picks (`picks_views.py`) | returns the answer as is | nothing |
| Photo search upload + pick (`finder_service`) | forwards only session, store and photo | forward the three `X-Zory-Widget-*` headers (section 5) - until then the ai-agent cannot act as the shopper: it answers `finder_access_refused` (which the gateway turns into `agent_unavailable`, refunded), or, on a server with `LOCAL_WIDGET_KEY`, runs as its own visitor instead |
| Room pictures (`render_service._render`) | returns `{**answer, ...}` | nothing |
| Catalogue products (`catalog_service.products`) | forwards only `CATALOG_FILTERS` | add `"language"` to `CATALOG_FILTERS` (`constants.py`) |
| Catalogue facets (`catalog_service.facets`) | forwards only `store_id` | forward `language` from the request |
| Labels | no route | optional: a proxy for `GET /v1/labels?language=` (or rely on chat replies' `labels`) |
| Cart read | no route | `GET /api/widgets/ai-agent/cart/?session_id=` → `GET /v1/cart` with the scoped session and the token's store (section 6). Cart changes need nothing: they go through picks and chat, which pass answers through as they are |

## 7.1 Room pictures through the chat (new, 2026-11-15)

Plan: `docs/visualization-in-chat-plan.md`. Every room picture can now be asked
for in the chat - "See it in a room" on a card, "show me my room", "show it
from above", "show it in my room" (the design - their own photo only after an
upload with the button) - and each checks who may draw first.

**What the gateway sends (needed).** On every chat request (`/v1/chat`,
`/v1/chat/stream`) and on `/v1/visualizations` and
`/v1/catalog/visualizations`, the field `visualization` - one of five values:
`allowed`, `sign_up_required`, `limit_reached`, `not_included`,
`store_unavailable`. The gateway maps its own refusal codes onto them (the table
in `docs/visualization-in-chat-plan.md` D1), works them out from the same checks
as the render endpoints, and **always overwrites** anything the widget sent. An
unknown value never fails the message - it is read as no picture. With no field,
production draws nothing; local and stage do, for the console
(`visualization.allowed_without_gateway`).

**What the gateway charges (needed).** A chat reply whose `presentation.render`
is set drew a picture: charge one design generation, as `render_views` does,
with the same duplicate window and refund.

**The chips beside a picture of a piece already in the cart** (2026-12-29)
are only the server's (`presentation.choices`, sent as words, beside
`presentation.render`): "Design my room around it" (only when the piece can
start a room, as beside the grid of kinds), "Explore matching items"
(`explore_matching_items`, saying `say_what_goes_with`) and "Go to my cart"
(`highlight: true`, drawn filled). A
picture of a piece not in the cart keeps the reply's own chips (add it, explore
more).

**What the widget reads (optional).** Every chat reply carries `can_visualize`.
The picture buttons may stay visible either way: tapped when not allowed, the
agent says why (sign in, allowance used, not included, not available) and no
image is drawn.

**The room package's picture buttons (to move).** Send them as a chat tap
instead of `POST /v1/visualizations`:

```json
{"message": "<say_visualize_room>", "session_id": "...", "store_id": 50,
 "bundle_action": {"kind": "visualize", "view": "top_down", "in_their_photo": false}}
```

`view` is `corner` (default), `eye_level`, `isometric` or `top_down`;
`in_their_photo: true` draws it in the room photo this chat keeps - upload it
first with `POST /v1/room-photos`, as today. The reply carries the picture in
`presentation.render`, as the endpoint's did. `/v1/visualizations` keeps
working until the widget has moved. Browse Catalogue keeps
`/v1/catalog/visualizations` for now.

## 8. Product links carry Zory's click id

Every `product_url` the service returns now carries `zory_click_id=<the product's public
uuid>` - the same id, in the same field, as every other Zory product link (the main
backend's `Product.tracking_product_url`). The storefront snippet reads it and reports
views, add-to-carts and purchases to Zory's analytics (`POST /salla/analytics/events/`),
so a sale that started in the assistant is counted like any other.

Where: `presentation.products[]`, `presentation.focus`, every room package and seating
combination piece (`presentation.room.items[]`, `seating_bundles[].items[]`,
`chosen_seating.items[]`), a render's `presentation.render.items[]`, Browse Catalogue
`items[]`, and the cart's `lines[].product.url` / `changes[].product.url`.

- **A widget changes nothing to open it:** link to `product_url` (or `product.url`) as
  today. A page the catalog no longer has, or a reply whose lookup failed, comes back
  without the id.
- **Matching by page must drop the id first.** Zory's widget cart and favourites
  (`core/widget/widget_cart.py`, `widget_favorites.py`) look products up by the exact
  page: they strip `zory_click_id` before comparing (backend team). A client comparing
  links itself does the same (the console's room-vs-picture check does).

The id is attached once the reply is finished (`app/services/click_tracking.py`): inside
the service `product_url` stays the page as stored, no model sees the id, and nothing
ranked or grounded carries it.
