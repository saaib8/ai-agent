# Follow-up questions and "similar / different options"

Agreed with the user, 2026-12-15. Built the same day (`agents/v2.141`).

**Changed 2026-12-29** (behaviour simulator, scenario 01): a reply beside a
*new* list no longer asks; it closes on chips on the card it starts them with -
Compare, View details, Check if it fits, Add to cart, Go to my cart
(`card_actions`, written by the agent; `agents/v2.161`, cards named by place -
"Compare 1st and 2nd" - and Add to cart since `agents/v2.165`). A fit answer and
one product's details close on them too (`agents/v2.166`). The prompt gives
their wording in English only (`agents/v2.168`): Arabic examples there made
English replies carry Arabic chips. Since `agents/v2.169` the chips name only
cards showing first, in fixed words, Check if it fits always with a listed size
(a bed search had offered "Compare the 1st and 4th" with card 4 behind Show
more, and no fit chip); since `agents/v2.170` the reply's words never mention a
card behind Show more either, and (`agents/v2.171`) the chips act on the card the
reply recommends - it had been copying the prompt's "2nd" while recommending
the 3rd. The question below still closes every other
reply while cards are on screen. If the agent proves unreliable at writing them,
the fallback agreed is code drawing them from the card it recommends.

**Changed 2026-12-29**: the Show similar options and Show different options
buttons are removed - the screen no longer sends `similar_options` or
`different_options`, and the console draws neither (`agents/v2.172`). A
shopper who types "something different" still gets Sara's `what_could_change`
question below; an older screen's taps are still answered.

**Changed 2026-12-30** (behaviour simulator, scenario 08): cards turned down
with no reason ("I don't like these options") are asked first - more like these,
or something different? - with the chips "Show similar options" and "Show
different options", which code turns into the old buttons' taps (`more_options`,
the next page; `different_options`, Sara's `what_could_change`). What to change is
then the simulator's list, in its order: Type (a sofa's, where the store has two or
more of its types; renamed from Shape 2026-12-31), Colour, Style, Budget, Material, Any other detail - Colour, Style and
Material only where the store has others for the list. Budget replaces Cheaper: it
asks what budget, says what the list starts at and offers "Cheaper than these".
Seats, Size and the kinds that compare with it are no longer chips; they come
through Any other detail. Each
tap asks about that one thing alone, never the whole form (`agents/v2.183`).

**Changed 2026-12-29** (behaviour simulator, scenario 04): a comparison's reply
keeps saying what sets them apart but asks nothing; it closes on chips numbered by
the comparison's columns, never the list's - "Add 1st to cart", "Add 2nd to cart",
"Check if 1st fits" (`agents/v2.174`). Its words number them the same way.

**Changed 2026-12-29** (behaviour simulator, scenario 06): after an add, Salman's
reply is one short line that asks nothing ("These would go nicely with your
sofa."). The chips under the grid are code's - "Design my room around it",
"Visualize the sofa in my room", "Shop another product", "Go to my cart" - and
"Another sofa" is no longer one of them (`agents/v2.175`). A turn that built the
grid always shows it, even when the reply asks to keep the screen.

**Changed 2026-12-30**: no chip offers to add a product already in the cart. Every
product an agent reads says how many the cart holds (`in_cart`), and a card, fit
or comparison in the cart gets "Go to my cart" where its add chip would have been
(`agents/v2.177`). A picture of a piece in the cart has code's chips instead:
"Design my room around it", "Explore matching items", "Go to my cart"
(`agents/v2.176`).

## Why

After a list of cards, Sara's closing question is often empty ("Which would you
like to explore next?") with chips that answer nothing. Every list should end on
a question that **moves the sale** and **teaches us something about the
shopper** we do not know yet, and the cards themselves should offer a clear way
on once all of them have been seen.

## What the shopper sees

### 1. One real question after every list of cards

Each reply that shows cards closes on **one** question whose answer we do not
have yet. The question itself is the wording - never "Which would you like to
explore next?". There is no fixed list and no fixed order: Sara chooses, from
what is known, what is not, and what would help most now, among two kinds of
question.

**Help them choose** (moves the sale - narrows the cards toward one). Asked
only about what is **not yet known for this kind of product**: what they
decided of it (`kind_asked` and its decisions), their colours, styles and
materials, its saved sizes and its budget (per kind, 13.5). A shopper who said
"a grey 3-seater" for sofas is never asked the colour or the seats of a sofa -
but a rug after it starts open:

| About | Example | Chips |
|---|---|---|
| Colour | "Would you like to see only the beige ones?" | Beige · Grey · Olive (stocked) |
| Shape / kind | "A sectional or a straight one - which suits your space?" | Sectional sofa · Straight sofa (single seater, chaise lounge where stocked) |
| Size | "Would a 3-seater do, or do you need more room?" | 2 seats · 3 seats · 4+ seats |
| Budget | "Shall I keep it under 3,000, or is there room to go higher?" | figures from the cards' real prices |
| Style | "Do you lean modern or classic?" | Modern · Classic · Boho (stocked) |
| Material | "Fabric or leather?" | stocked main materials |

**Get to know them** (fills what we keep about the shopper):

| About | Example | Chips |
|---|---|---|
| Which room | "Which room is the sofa for?" | the rooms the store furnishes |
| Room size | "Do you know your room's size? I'll make sure it fits." | none - typed |
| Where it goes | "Where will it sit - against a wall, or facing the TV?" | Against a wall · Facing the TV · In the middle |

Rules:

- **What is needed now**: a first list with a wide spread asks what narrows it
  most (the colours or shapes differ a lot - ask that); a shopper comparing two
  cards is helped to decide (the difference between them); a big piece with no
  room on record gets a room question; a budget is asked only once they are
  engaged (comparing, choosing, talking price), as today.
- Never a question already answered (the brief holds the room, its size, walls,
  taste, budget, sizes per kind, what they decided of the kind).
- Never one that repeats a card button (no "see more", no "similar ones").
- Chips only from the store's data (colours, styles, materials, seats, kinds,
  sizes, real prices - memory: chips from trusted data) or from the shopper's
  own room; checked in code (`chips_not_in_stock`). Not kids, pets or anything
  the catalog does not hold.
- Every answer is saved where it already lives: `note_room` (room kind, size,
  walls, where it goes), `remember_taste` (colour, style, material), the search
  and its kind (shape, seats, size, budget per kind), so it shapes every later
  search and the next chat.

Sofa example: "sofas" shows 9, 3 visible, in many colours. Sara: "Would you
like to see only one colour?" [Beige] [Grey] [Olive]. They tap Grey. Next
list, corners and straights mixed: "Corner or straight - which suits your
space?" They tap Corner. Next: "Which room is the corner sofa for?" [Living
room] [Majlis]. Later, comparing two: "The first is 3,200 and the second
4,100 - shall I keep it under 3,500?"

### 2. The cards: Show more, then two buttons

- 9 found, 3 showing → **Show more** (unchanged).
- **Once Show more has revealed all of them** (and only then), two buttons
  take its place:
  - **Show similar options** → the next page of the same search, at once, no
    question (`more_results`, as "show me more" typed). Drawn only when the
    search has more after this page (`more_after_this_page`).
  - **Changed 2026-12-16:** the chips name what to change, never a value -
    Cheaper first, then only those the store has something else of (Colour,
    Style, Material, Seats, Size, a sofa's Shape, Type), ordered by the chat.
    Cheaper searches at once; any other asks which next, with the values the
    list lacks as chips. The point below as first built:
  - **Show different options** → Sara asks "What would you like to change?"
    and **chooses the chips herself**, from the chat's context: what they said,
    liked, turned down, their room and what is on screen. Cheaper, another
    colour, another style are the usual ones; she adds what fits the moment -
    for sofas Sectional sofa (`sectional-sofa`), Straight sofa (`sofa`, never
    `sofa-set`), Single seater sofa (`single-seater-sofa`) or Chaise lounge
    (`chaise-lounge`), those stocked; for a shopper who liked a grey
    card, "Lighter colours"; for one who said the room is small, "Smaller".
    Every value a chip names is one the store stocks for that kind, checked in
    code (`chips_not_in_stock`, `app/agents/chip_check.py`) as her chips are
    today.
  - **Asking first is the point**: the answer tells us what went wrong with
    these cards, so it is asked once per tap, never skipped for a guess. What
    they say is kept - "Cheaper" a price signal (`note_signal`), "Another
    colour" or a colour they name what they would rather avoid or like
    (`remember_taste`), "Smaller" a size worry - so later searches and the next
    chat start from it.
  - A chip tapped runs the changed search straight away (Sara, with the change
    applied; everything else about the search kept).
- A list of fewer than 4 (no Show more) shows the two buttons at once.

## How

- **Two taps** (CLAUDE.md 17.3): `search_action` `more_options` already
  exists and is "Show similar options" (`more_results`, routed as before, since
  any searcher may page); a new `search_action` `different_options` is a fixed
  command (`Tap.runs="what_could_change"`, Sara's alone), so it always starts
  with Sara.
- **The chips are Sara's** (agentic): the tap gives her what this kind varies
  on in the store, narrowed to what differs from the cards on screen (the
  cached shelf, as `ask_about` reads it), beside the session brief she already
  has. She picks 3-5 chips that fit the chat and words them; code checks each
  named value is stocked. A tapped chip is an answer to her question, so her
  next search keeps everything else about the search and changes that one
  thing.
- **The screen**: `ChatPresentation` gains `similar_options` (when more
  match) and `different_options` on a chat search; the client draws the two
  buttons once all `shown_first` pages are open. Labels `show_similar` and
  `show_different` in `labels` (English and Arabic).
- **Sara's instructions** (`app/prompts/agents/v2.py`): replace the generic
  closing-question line with the rules of part 1; version bump. Nora and
  Salman's searches follow the same rule.
- **Widget**: draw the two buttons in place of Show more when all cards show and
  send their taps; documented in `docs/widget-display-contract.md`.
- **Console**: the same, in `ProductGrid`.

## Open points (to decide one at a time)

1. ~~Cheaper~~ - decided 2026-12-15: below the cheapest of the 9 cards
   found (all of them, shown or not), everything else about the search kept.
2. ~~Nothing left to change~~ - decided 2026-12-15: the button stays. Sara
   says clearly that the store has nothing different of this kind ("every
   sofa here comes in grey or beige, and you've seen them all") and still
   shows products - the ones still unseen, else the closest of another kind
   that compares with it - never a question with nothing behind it.

## Tests

- The two buttons' taps route with no model choice; similar pages past all 9.
- The different-options tap reaches Sara with what the kind varies on; a chip
  naming an unstocked colour or style is sent back (`chips_not_in_stock`).
- Evals: after Show different options, her chips fit the chat (a shopper who
  said the room is small gets "Smaller"; corner/straight for sofas, never a
  sofa set) and a tapped chip changes only that thing.
- `similar_options` / `different_options` set only on a chat search; similar absent when nothing more.
- Evals: after cards, the closing question is never one already answered, never
  "explore next", and its chips name only stocked values (EN + AR).
