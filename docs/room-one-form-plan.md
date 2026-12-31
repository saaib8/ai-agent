# Room: one form, then the room

Status: built 2026-12-30 (prompt agents/v2.186, luna-layer.8); checked live at
v2.185, the review's fixes at v2.186. Follows the behaviour simulator's
scenarios 06 and 09. Changes docs/room-form-plan.md (built 2026-11-19): its
decision 2 - "the living room's follow-ups as two separate questions" - is
replaced; the seats and the purpose move onto the form.

## The problem

Live runs on store 21, 2026-12-30:

- **Around a sofa, four replies before the room.** "Design my room around it"
  -> "Which room?" -> the form (budget, size, colours, style) -> "How many
  people usually sit in the living room?" -> "What is it mostly for?" -> the
  room. The simulator asks one form.
- **From scratch,** the seats question came without chips, and "Just design
  it" got the same question again.
- **The room's reply** was a long paragraph: sizes, the total, "with 3 left".
  Its chips were "Add the room to my cart" and "Change a piece".
- **After adding the room,** Salman pitched a 199 SAR wall clock "above the
  3 SAR left", with 9 wall clock cards.

## Decided (with the user, 2026-12-30)

1. **Which room** stays its own question, asked only when it is not clear.
2. **Everything else is on one form**, and nothing is asked after it. No
   "furniture to keep" box.
3. **Finishing pieces stay in the first plan** (lamps, wall art, plants), so
   the room comes complete.
4. **The room's chips:** Swap a product · Add finishing pieces (always, even
   with the budget used up) · Add remaining products (or Add the room to my
   cart when nothing of it is in the cart). Its reply is one or two sentences,
   and a piece already in the cart is tagged "In your cart" on the room card.
5. **After adding the room:** one line, with Go to my cart · Design another
   room.

## What the shopper sees

**Around a sofa:** Add to cart -> grid -> "Design my room around it" ->
"Which room?" (Living room / Bedroom / ...) -> the form -> the room.
**"Design my living room":** the form -> the room. **A bedroom:** the form
(no seats, no purpose) -> the room.

### The form

Nora's one line above it, in her words ("I'll design it around your sofa.
Let's set a budget for the whole room.").

| Question | Asked when | Choices |
|---|---|---|
| Budget for the whole room (required) | no budget on record | 5,000 / 10,000 / 15,000 / 20,000, and a box to type |
| Room dimensions | no size on record | one field: length × width in metres (no Small / Medium / Large chips since 2026-12-30) |
| How many usually sit there | living room: 1-2 / 3-4 / 5-6 / 7+; dining room: 2 / 4 / 6 / 8 / 10+; no head count on record | one chip |
| What it's mostly for | living room only; no purpose on record | Family time and TV / Hosting guests / Reading and quiet / Children playing |
| Colours | no piece in the cart sets the room's look, and none said | the main piece's stocked colours, up to 3 |
| Style | the same | its stocked styles, up to 2, and You decide, with a box |
| Anything else? | always | an optional box |

One button: **Create room plan** (was "Design it"). Nothing is required but
the budget; a question left blank is Nora's to decide. Then the room is built
in that turn, with no question after it. Typing instead of using the form
still works ("8000, 4 by 5, for five of us, hosting").

**Around the grey sofa** the colours and style are gone: the sofa sets the
look. **From scratch** they stay.

### The room

- **The reply:** one or two sentences - what the room is built around and
  that it is within the budget - and anything they asked for and could not
  have. No sizes, no list of pieces: the card lists them with prices and the
  total.
- **The card:** the sofa already in the cart is tagged "In your cart".
- **The chips** (drawn by code, in place of Nora's, beside a room that is not
  in the cart yet):

| Chip | Tapped |
|---|---|
| Swap a product | Nora asks which piece, the room's pieces as chips; a piece's options show with "Use this" (as today) |
| Add finishing pieces | Nora offers the kinds the store stocks that the room has none of (Floor lamps, Wall art, Mirrors...) as chips; a kind shows its products, leaning to the room, with "Add to room"; over the budget she asks first (as today) |
| Add remaining products / Add the room to my cart | the room goes into the cart (Salman, a fixed command) |

### After adding the room

Salman, one line: "Your living room is in your cart." Chips, drawn by code:
**Go to my cart · Design another room**. Design another room closes this room
and asks which room is next, never one already finished (finish_room, as
today). No products are pitched.

## How it works (for the builder)

**The form**

- `app/schemas/room_form.py`: question kinds `seats`, `purpose`, `note`; the
  record keeps each seats chip's head count and each purpose chip's words;
  `RoomFormAction` gains `seats`, `purpose` and `note`.
- **Which rooms ask seats or a purpose is reviewed data**: a `form:` block in
  `room_pieces_v1.yaml`, keyed by room like `must_have` (living room: seats
  1-2 / 3-4 / 5-6 / 7+ and the purpose; dining room: seats 2 / 4 / 6 / 8 /
  10+). Validated at startup. No room is special-cased in code.
- `app/services/room_form.py`: builds the new questions, left off when the
  room already has a head count or purpose; the look left off when a piece in
  the cart for this room grows a room (`grows_a_room`: a sofa, a bed, a dining
  set).
- `ChatRuntime` (`_with_room_form`) saves the head count and purpose read from
  chip keys before Nora runs, as `note_room` would; the note goes to her as
  their own words.
- Labels in English and Arabic (`card_labels`): the new questions, the
  purpose chips, the note box, "Create room plan", "Budget for the whole
  room".
- Nora's prompt: the follow-ups paragraph goes; after the form's answers she
  builds the room in that turn. `ask_room_form`'s description and facts say
  the same.
- The console's `RoomFormCard` draws the new kinds;
  docs/widget-display-contract.md gets the new kinds and fields for the store
  widget. The agent ships before the widget sends them.

**The room**

- `RoomShown` carries the chips; `GridChip` gains `swap`, `finishing`,
  `add_room`, `add_remaining`, `another_room`; `screen.py` words them from the
  labels. Finishing, add-the-room and another-room carry the room buttons that
  already exist (`bundle_action` `finishing_touches`, `add_to_cart`,
  `room_done`), so a tap is a fixed command, not words to be read. Swap a
  product is words: Nora asks which piece.
- Each room piece says when the cart already holds it (`in_cart`); the
  console's room card tags it.
- Nora's prompt: the room's reply is one or two sentences; she writes no
  chips beside a room shown.

**After adding the room**

- `add_room_to_cart` stops handing Salman `room_could_add` and the "offer the
  room's styling" step; its facts say to reply in one line and ask nothing,
  and code draws Go to my cart · Design another room beside it.
- Salman's prompt matches.

**Docs:** CLAUDE.md 10.1 (form, reply, chips), 10.3 (after a room is in the
cart), 36 (a whole room in the cart); docs/room-form-plan.md points here.

## My calls (please check)

- **Budget first on the form,** as on the product form; the simulator puts it
  fifth.
- **A seats chip is its upper number** as the head count: 1-2 is 2, 7+ is 7.
- **A room over the budget** keeps Nora's question ("It comes to 9,800 -
  shall I keep it?") with her choices, in place of the three chips, until
  they answer.
- **The bedroom's bed-size chip** ("a king instead?") goes: Swap a product
  covers it.

## After review (2026-12-30, agents/v2.186)

The QA review's points, fixed:

- A look is that room's: the form record names its room (`RoomFormRecord.room`),
  `finish_room` clears the answered look, and a look set by a cart piece is
  never counted as answered (`look_from_pick`, `look_set_by_their_pick`).
- A head count belongs to its room: another room starts without one (the
  reducer resets it, as it does the purpose).
- Nora names which of the rooms we know it is (`ask_room_form` `room`), so the
  seats question does not depend on the words ("dining area", غرفة الطعام).
- Nora is told the purpose in words; a chip the form never offered is left out.
- A room the store takes only part of is said, with the closest match offered;
  the fixed chips stand down.
- The fixed chips stand down when the reply asks its own question beside the
  room.
- "Add finishing pieces" asks which kind first, in Salman's instructions too
  (the supervisor sends finishing touches to him), and in `room_could_add`.
- The shared rule "every reply closes on a question" excepts the room's reply
  and the line after it goes into the cart.
- The console's own "Add all to cart" button on the room card is gone: the
  chip adds the room.

## Tests

- Unit: the form per room (living: seats and purpose; dining: seats;
  bedroom: neither), each left off when known, the look left off around a
  sofa; seats, purpose and note read back; a key the form did not offer
  ignored.
- Screen: the three chips beside a room, worded in Arabic; Add remaining
  products when a piece is in the cart; no chips once the room is in the
  cart; Go to my cart · Design another room after the add; the In your cart
  tag.
- Tool rules: each chip's tap reaches its owner (Salman for the cart and
  another room); finishing pieces is routed by the supervisor, both agents
  told to ask which kind.
- Live on store 21: around a sofa, a living room and a bedroom from scratch,
  one in Arabic. Count the replies before the room (target: 2 around a sofa,
  1 when the room is known), check the chips and what follows each.
